"""Unit tests for the ₹0 / $0 cloud-only Tamil/English/Tanglish video-editing pipeline."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import run_batch
from pipeline import audio_clean, bgm, broll, captions, director, faces, ingest, qc, render, silence_cut, styles, visual_generator

EXPECTED_UNIVERSAL_AF = audio_clean.LIGHT_POLISH_FILTER


class TestIngest(unittest.TestCase):
    def test_drive_url_detection_and_id_extraction(self) -> None:
        urls = [
            ("https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrSt/view?usp=sharing", "1AbCdEfGhIjKlMnOpQrSt"),
            ("https://drive.google.com/open?id=1ZyXwVuTsRqPoNmLkJiHg", "1ZyXwVuTsRqPoNmLkJiHg"),
            ("https://drive.google.com/uc?export=download&id=1234567890abcdef", "1234567890abcdef"),
            (
                "https://drive.usercontent.google.com/download?id=abcdefghij123456&export=download",
                "abcdefghij123456",
            ),
        ]
        for url, expected_id in urls:
            self.assertTrue(ingest.is_drive_url(url), f"Expected Drive URL: {url}")
            self.assertEqual(ingest.extract_drive_file_id(url), expected_id)

        non_drive = "https://example.com/videos/clip.mp4"
        self.assertFalse(ingest.is_drive_url(non_drive))
        self.assertIsNone(ingest.extract_drive_file_id(non_drive))

    def test_resolve_missing_local_file_returns_blocked(self) -> None:
        res = ingest.resolve_input(local_path="inbox/does_not_exist.mp4")
        self.assertFalse(res["ok"])
        self.assertEqual(res["source_type"], "local")
        self.assertTrue(len(res["blocked"]) == 1)
        self.assertEqual(res["blocked"][0]["stage"], "ingest")

    def test_gdown_omits_fuzzy_flag_and_blocks_html_response(self) -> None:
        drive_url = "https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrSt/view?usp=sharing"
        with tempfile.TemporaryDirectory() as td:
            out_path = Path(td) / "raw.mp4"
            captured_cmds: list[list[str]] = []

            def fake_run(cmd: list[str], capture_output: bool, text: bool, timeout: int):
                captured_cmds.append(cmd)
                out_path.write_bytes(b"<!DOCTYPE html><html><body>Sign in</body></html>")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch("pipeline.ingest.shutil.which", return_value="/usr/local/bin/gdown"), \
                 mock.patch("pipeline.ingest.subprocess.run", side_effect=fake_run):
                res = ingest.download_with_gdown(drive_url, out_path)

            self.assertEqual(len(captured_cmds), 1)
            self.assertNotIn("--fuzzy", captured_cmds[0])
            self.assertEqual(captured_cmds[0], ["/usr/local/bin/gdown", "1AbCdEfGhIjKlMnOpQrSt", "-O", str(out_path)])
            self.assertFalse(res["ok"])
            self.assertIn("Google Drive link is private", res["blocked"][0]["reason"])
            self.assertFalse(out_path.exists())

    def test_parse_ffprobe_json(self) -> None:
        payload = {
            "streams": [
                {
                    "codec_type": "video",
                    "codec_name": "h264",
                    "width": 1920,
                    "height": 1080,
                    "avg_frame_rate": "30000/1001",
                    "tags": {"rotate": "90"},
                },
                {
                    "codec_type": "audio",
                    "codec_name": "aac",
                },
            ],
            "format": {"duration": "12.3456"},
        }
        res = ingest.parse_ffprobe_json(payload)
        self.assertTrue(res["ok"])
        meta = res["metadata"]
        self.assertEqual(meta["width"], 1920)
        self.assertEqual(meta["height"], 1080)
        self.assertAlmostEqual(meta["fps"], 29.97, places=2)
        self.assertAlmostEqual(meta["duration"], 12.346, places=3)
        self.assertTrue(meta["has_audio"])
        self.assertEqual(meta["rotation"], 90)


class TestSilenceCut(unittest.TestCase):
    def test_profiles(self) -> None:
        sf = silence_cut.get_profile("short_form")
        self.assertEqual(sf["noise_db"], -32.0)
        self.assertEqual(sf["min_silence"], 0.35)
        self.assertEqual(sf["pad"], 0.08)

        yt = silence_cut.get_profile("yt_talk")
        self.assertEqual(yt["noise_db"], -35.0)
        self.assertEqual(yt["min_silence"], 0.70)
        self.assertEqual(yt["pad"], 0.15)

        pod = silence_cut.get_profile("podcast")
        self.assertEqual(pod["noise_db"], -36.0)
        self.assertEqual(pod["min_silence"], 1.2)
        self.assertEqual(pod["pad"], 0.20)

    def test_parse_silencedetect_log(self) -> None:
        log = """
        [silencedetect @ 0x1] silence_start: 2.0
        [silencedetect @ 0x1] silence_end: 3.0 | silence_duration: 1.0
        [silencedetect @ 0x1] silence_start: 8.5
        """
        silences = silence_cut.parse_silencedetect_log(log, total_duration=10.0)
        self.assertEqual(silences, [(2.0, 3.0), (8.5, 10.0)])

    def test_silences_to_keep_intervals_with_padding(self) -> None:
        keeps = silence_cut.silences_to_keep_intervals(
            silences=[(2.0, 3.0)],
            total_duration=4.0,
            pad=0.08,
        )
        self.assertEqual(keeps, [(0.0, 2.08), (2.92, 4.0)])

    def test_overlapping_keeps_after_padding_merge(self) -> None:
        keeps = silence_cut.silences_to_keep_intervals(
            silences=[(2.0, 2.1)],
            total_duration=4.0,
            pad=0.08,
        )
        self.assertEqual(keeps, [(0.0, 4.0)])

    def test_no_silences_returns_full_duration(self) -> None:
        keeps = silence_cut.silences_to_keep_intervals([], total_duration=5.5, pad=0.1)
        self.assertEqual(keeps, [(0.0, 5.5)])

    def test_save_edl(self) -> None:
        edl = silence_cut.build_edl_dict(
            episode_id="episode_test",
            source_path="tmp/raw.mp4",
            total_duration=4.0,
            profile_name="short_form",
            silences=[(2.0, 3.0)],
            keep_intervals=[(0.0, 2.08), (2.92, 4.0)],
        )
        with tempfile.TemporaryDirectory() as td:
            saved = silence_cut.save_edl(edl, out_dir=td)
            self.assertEqual(saved, Path(td) / "episode_test" / "episode_test_edl.json")
            loaded = json.loads(saved.read_text(encoding="utf-8"))
            self.assertEqual(loaded["episode_id"], "episode_test")
            self.assertAlmostEqual(loaded["kept_duration"], 3.16, places=2)


class TestRenderBuilders(unittest.TestCase):
    def test_9x16_blur_bg_pad_with_font(self) -> None:
        vfilter, warnings = render.build_video_filter(
            format_name="reel_9x16",
            chart_crop="blur_bg_pad",
            disclaimer="Educational commentary only. Not financial advice.",
            font_path="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        )
        self.assertIn("1080:1920", vfilter)
        self.assertIn("boxblur", vfilter)
        self.assertIn("drawtext=", vfilter)
        self.assertIn("y=150", vfilter)
        self.assertIn("setpts=PTS-STARTPTS", vfilter)
        self.assertNotIn("h-th-240", vfilter)
        self.assertEqual(warnings, [])

    def test_9x16_full_frame_without_font_warns_without_crashing(self) -> None:
        vfilter, warnings = render.build_video_filter(
            format_name="yt_short",
            chart_crop="full_frame",
            disclaimer="Educational commentary only. Not financial advice.",
            font_path=None,
        )
        self.assertIn("scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920", vfilter)
        self.assertIn("setpts=PTS-STARTPTS", vfilter)
        self.assertNotIn("drawtext=", vfilter)
        self.assertTrue(len(warnings) == 1)

    def test_16x9_yt_talk_segment_and_concat_cmds(self) -> None:
        cmd, warnings = render.build_segment_cmd(
            source_path="tmp/smoke_raw.mp4",
            start=0.0,
            end=2.08,
            out_segment_path="tmp/segments/yt_talk/seg_0000.mp4",
            format_name="yt_talk",
            chart_crop="blur_bg_pad",
            font_path="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            has_audio=True,
        )
        self.assertEqual(warnings, [])
        joined = " ".join(cmd)
        self.assertIn("1920:1080", joined)
        self.assertIn(EXPECTED_UNIVERSAL_AF, joined)
        self.assertIn("asetpts=PTS-STARTPTS", joined)
        self.assertIn("setpts=PTS-STARTPTS", joined)
        self.assertIn("-fps_mode cfr -r 30", joined)
        self.assertIn("-c:a aac -b:a 192k", joined)
        self.assertIn(
            f"-c:v libx264 -preset {render.get_x264_preset()} -crf 22 -pix_fmt yuv420p -movflags +faststart",
            joined,
        )

        concat_cmd = render.build_concat_cmd("tmp/segments/yt_talk/concat_list.txt", "out/ep/out.mp4")
        self.assertIn("-fflags", concat_cmd)
        self.assertIn("+genpts", concat_cmd)
        self.assertIn("-f", concat_cmd)
        self.assertIn("concat", concat_cmd)
        self.assertIn("+faststart", concat_cmd)

    def test_universal_afftdn_denoising_for_podcast_and_trading(self) -> None:
        for mode in ("trading", "podcast"):
            self.assertEqual(render.get_audio_filter(mode), EXPECTED_UNIVERSAL_AF)
        cmd, warnings = render.build_segment_cmd(
            source_path="tmp/pod.mp4",
            start=0.0,
            end=5.0,
            out_segment_path="tmp/seg.mp4",
            format_name="yt_talk",
            disclaimer="",
            font_path=None,
            has_audio=True,
            mode="podcast",
        )
        self.assertEqual(warnings, [])
        joined = " ".join(cmd)
        self.assertNotIn("drawtext=", joined)
        self.assertIn(EXPECTED_UNIVERSAL_AF, joined)
        self.assertIn("-fps_mode cfr -r 30", joined)

    def test_post_overlay_cmd_with_broll_and_ass(self) -> None:
        cmd = render.build_post_overlay_cmd(
            base_video_path="tmp/base.mp4",
            output_path="out/ep/final.mp4",
            format_name="reel_9x16",
            broll_overlays=[{"path": "tmp/broll.mp4", "start": 1.0, "duration": 2.0, "layout": "fullscreen"}],
            ass_path="out/ep/ep_short_form.ass",
            disclaimer="Educational commentary only. Not financial advice.",
            font_path="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            fonts_dir="/usr/share/fonts",
        )
        joined = " ".join(cmd)
        self.assertIn("-filter_complex", joined)
        self.assertIn("between(t,1.000,3.000)", joined)
        self.assertIn("ass='out/ep/ep_short_form.ass':fontsdir='/usr/share/fonts'", joined)
        self.assertIn("drawtext=", joined)
        self.assertIn("setpts=PTS-STARTPTS", joined)
        self.assertIn("asetpts=PTS-STARTPTS", joined)
        self.assertIn("-fps_mode cfr -r 30", joined)
        self.assertIn("-c:a aac -b:a 192k", joined)

    def test_stacked_layouts_zooms_callouts_and_ass_escaping(self) -> None:
        escaped = render.escape_filter_path("/tmp/a:b [c],d;e'f.ass")
        self.assertIn(r"\:", escaped)
        self.assertIn(r"\[", escaped)
        self.assertIn(r"\]", escaped)
        self.assertIn(r"\,", escaped)
        self.assertIn(r"\;", escaped)
        self.assertIn(r"'\''", escaped)

        cmd = render.build_post_overlay_cmd(
            base_video_path="tmp/base.mp4",
            output_path="out/ep/stacked.mp4",
            format_name="reel_9x16",
            broll_overlays=[
                {"path": "tmp/top.mp4", "start": 1.0, "duration": 3.0, "layout": "split_top"},
                {"path": "tmp/pip.mp4", "start": 5.0, "duration": 3.0, "layout": "pip"},
            ],
            zooms=[{"start": 2.0, "end": 4.0, "scale": 1.12}],
            callouts=[{"start": 1.0, "end": 3.0, "title": "Liquidity Sweep", "subtitle": "Wait for candle close"}],
            ass_path="out/ep/ep_short_form.ass",
            font_path="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        )
        joined = " ".join(cmd)
        self.assertNotIn("zoompan=", joined)  # fast segment-level static crop+scale replaces talking-head zoompan
        self.assertIn("scale=1080:806", joined)  # split_top 42% band
        self.assertIn("scale=388:388", joined)   # pip square card
        self.assertIn("overlay=x=W-w-50:y=220", joined)
        self.assertIn("LIQUIDITY SWEEP", joined)
        self.assertIn("Wait for candle close", joined)
        self.assertIn("y=250", joined)
        self.assertIn("-fps_mode cfr -r 30", joined)

    def test_sfx_mix_cmd_and_empty_folder_skip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            empty_dir = Path(td) / "sfx_empty"
            empty_dir.mkdir()
            skip_res = render.mix_sfx_cues("in.mp4", [{"time": 1.0, "type": "whoosh"}], "out.mp4", sfx_dir=empty_dir)
            self.assertTrue(skip_res["ok"])
            self.assertTrue(skip_res["skipped"])

            sfx_dir = Path(td) / "sfx"
            sfx_dir.mkdir()
            for name in ("whoosh.mp3", "pop.mp3", "riser.mp3"):
                (sfx_dir / name).write_bytes(b"ID3fake")
            sfx_map = render.find_sfx_map(sfx_dir)
            self.assertEqual(set(sfx_map.keys()), {"whoosh", "pop", "riser"})

            cmd = render.build_sfx_mix_cmd(
                "in.mp4",
                [
                    {"time": 1.5, "type": "whoosh"},
                    {"time": 3.25, "type": "pop"},
                    {"time": 5.0, "type": "riser"},
                ],
                sfx_map,
                "out.mp4",
            )
            joined = " ".join(cmd)
            self.assertIn("volume=-14dB,adelay=1500|1500", joined)
            self.assertIn("volume=-14dB,adelay=3250|3250", joined)
            self.assertIn("volume=-14dB,adelay=5000|5000", joined)
            self.assertIn("amix=inputs=4:duration=first", joined)
            self.assertIn("-c:v copy", joined)


class TestCaptions(unittest.TestCase):
    def test_default_model_small_and_tanglish_glossary(self) -> None:
        self.assertEqual(captions.DEFAULT_MODEL_SIZE, "small")
        prompt = captions.load_glossary_prompt("config/trading_glossary.txt")
        for term in (
            "XAUUSD", "ICT", "SMC", "FVG", "Order Block", "Liquidity Sweep",
            "SL", "TP", "R:R", "Breakeven", "Market open aagumbothu", "liquidity sweep paarunga",
        ):
            self.assertIn(term, prompt)

    def test_phrase_chunking_and_srt_ass_safe_zones_and_languages(self) -> None:
        segments = [
            {
                "start": 0.0,
                "end": 3.0,
                "text": "Market open aagumbothu liquidity sweep paarunga",
                "words": [
                    {"word": "Market", "start": 0.0, "end": 0.4},
                    {"word": "open", "start": 0.4, "end": 0.8},
                    {"word": "aagumbothu", "start": 0.8, "end": 1.4},
                    {"word": "liquidity", "start": 1.4, "end": 2.0},
                    {"word": "sweep", "start": 2.0, "end": 2.5},
                    {"word": "paarunga", "start": 2.5, "end": 3.0},
                ],
            }
        ]
        phrases = captions.group_segments_into_phrases(segments, max_words=4)
        self.assertGreaterEqual(len(phrases), 2)
        for p in phrases:
            self.assertLessEqual(len(p["text"].split()), 4)

        srt = captions.phrases_to_srt(phrases)
        self.assertIn("00:00:00,000 -->", srt)
        self.assertIn("aagumbothu", srt)

        # Force tiny margins and confirm safe-zone clamping enforces bottom>=300, top>=180, sides>=80
        ass_tanglish = captions.phrases_to_ass(
            phrases,
            margin_left=10,
            margin_right=20,
            margin_top=50,
            margin_bottom=100,
            caption_language="tanglish",
        )
        self.assertIn("PlayResX: 1080", ass_tanglish)
        self.assertIn("PlayResY: 1920", ass_tanglish)
        self.assertIn("WrapStyle: 0", ass_tanglish)
        self.assertIn("Style: MobileSafe,DejaVu Sans,", ass_tanglish)
        self.assertIn("SafeZone Top>=180 Bottom>=300 Left>=80 Right>=80", ass_tanglish)
        self.assertIn(",80,80,300,1", ass_tanglish)
        self.assertIn("Dialogue: 0,0:00:00.00,", ass_tanglish)
        self.assertIn(r"\t(\fscx112\fscy112)", ass_tanglish)
        self.assertIn(r"{\r}", ass_tanglish)

        # English uses DejaVu Sans
        ass_en = captions.phrases_to_ass(phrases, caption_language="english")
        self.assertIn("Style: MobileSafe,DejaVu Sans,", ass_en)

        # Tamil Unicode uses Noto Sans Tamil and skips uppercasing
        tamil_phrases = [{"start": 0.0, "end": 1.2, "text": "மார்க்கெட் ஓபன் பாருங்க"}]
        ass_ta = captions.phrases_to_ass(tamil_phrases, caption_language="tamil", uppercase=True)
        self.assertIn("Style: MobileSafe,Noto Sans Tamil,", ass_ta)
        self.assertIn(r"மார்க்கெட் ஓபன்\Nபாருங்க", ass_ta)

        # Denoised wav extraction command includes Phase 1 rumble/EQ/de-esser cleanup
        wav_cmd = " ".join(captions.build_extract_audio_cmd("in.mp4", "out.wav", denoise=True))
        self.assertIn("highpass=f=115:p=2", wav_cmd)
        self.assertIn("afftdn=nr=14:nf=-36:tn=1", wav_cmd)
        self.assertIn("deesser=i=0.3", wav_cmd)
        self.assertIn("16000", wav_cmd)

    def test_missing_faster_whisper_returns_blocked(self) -> None:
        with mock.patch.dict("sys.modules", {"faster_whisper": None}):
            res = captions.generate_captions("tmp/missing.mp4", "out/ep", "ep_short_form")
        self.assertFalse(res["ok"])
        self.assertEqual(res["blocked"][0]["stage"], "captions")
        self.assertEqual(res["caption_line_count"], 0)


class TestDirector(unittest.TestCase):
    def setUp(self) -> None:
        self.words_data = {
            "detected_language": "ta",
            "phrases": [
                {"start": 0.0, "end": 2.0, "text": "market open ago bothu", "words": []},
                {"start": 2.0, "end": 4.2, "text": "liquid sweep parunga", "words": []},
            ],
        }

    def test_local_fallback_when_api_key_missing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            res = director.create_edit_plan(
                words_data=self.words_data,
                episode_id="ep_local",
                style_name="motivational",
                caption_language="tanglish",
                duration=25.0,
                out_dir=td,
                env={},
            )
            self.assertTrue(res["ok"])
            plan = res["edit_plan"]
            self.assertEqual(plan["planner"], "local_fallback")
            self.assertEqual(plan["caption_language"], "tanglish")
            self.assertGreaterEqual(len(plan["zooms"]), 2)
            self.assertEqual(len(plan["cleaned_captions"]), 2)
            self.assertTrue(Path(res["edit_plan_path"]).is_file())
            self.assertTrue(res["warnings"])

    def test_http_429_falls_back_gracefully(self) -> None:
        err_429 = urllib.error.HTTPError("https://example.com", 429, "Too Many Requests", {}, None)
        with mock.patch.object(director, "call_gemini_director", side_effect=err_429):
            res = director.create_edit_plan(
                words_data=self.words_data,
                episode_id="ep_429",
                style_name="lesson",
                caption_language="tanglish",
                duration=120.0,
                env={"GEMINI_API_KEY": "fake-key"},
            )
        plan = res["edit_plan"]
        self.assertEqual(plan["planner"], "local_fallback")
        self.assertIn("429", plan["note"])
        self.assertGreaterEqual(len(plan["viral_clips"]), 1)

    def test_gemini_tanglish_cleanup_and_sanitization(self) -> None:
        mock_gemini = {
            "cleaned_captions": [
                {"start": 0.0, "end": 2.0, "text": "Market open aagumbothu"},
                {"start": 2.0, "end": 4.2, "text": "liquidity sweep paarunga"},
            ],
            "retake_cuts": [{"start": 5.0, "end": 6.0, "reason": "stutter"}],
            "zooms": [{"start": 1.0, "end": 3.5, "scale": 1.99, "reason": "hook"}],
            "visual_cues": [{"start": 2.0, "end": 5.0, "layout": "unknown_layout", "prompt": "Dark candlestick sweep"}],
            "callouts": [{"start": 2.0, "end": 5.0, "title": "Liquidity Sweep", "subtitle": "Check HTF"}],
            "sfx_cues": [{"time": 2.0, "type": "pop"}, {"time": 3.0, "type": "invalid_sfx"}],
            "viral_clips": [{"start": 0.0, "end": 40.0, "hook_reason": "short video should drop"}],
        }
        with mock.patch.object(director, "call_gemini_director", return_value=mock_gemini):
            res = director.create_edit_plan(
                words_data=self.words_data,
                episode_id="ep_gem",
                style_name="lesson",
                caption_language="tanglish",
                duration=20.0,
                env={"GEMINI_API_KEY": "fake-key"},
            )
        plan = res["edit_plan"]
        self.assertEqual(plan["planner"], "gemini")
        self.assertEqual(plan["cleaned_captions"][0]["text"], "Market open aagumbothu")
        self.assertEqual(plan["zooms"][0]["scale"], 1.15)  # clamped <= 1.15
        self.assertEqual(plan["visual_cues"][0]["layout"], "split_top")  # invalid sanitized
        self.assertEqual(len(plan["sfx_cues"]), 1)
        self.assertEqual(plan["viral_clips"], [])  # <=90s returns empty


class TestVisualGenerator(unittest.TestCase):
    def test_layout_dimensions_and_motion_cmds(self) -> None:
        self.assertEqual(visual_generator.get_layout_dimensions("split_top", 1080, 1920), (1080, 806))
        self.assertEqual(visual_generator.get_layout_dimensions("pip", 1080, 1920), (388, 388))
        self.assertEqual(visual_generator.get_layout_dimensions("fullscreen", 1080, 1920), (1080, 1920))

        cmd = " ".join(
            visual_generator.build_motion_clip_cmd(
                "still.png", "out.mp4", duration=3.0, width=1080, height=1920, motion="pan_right", layout="split_top"
            )
        )
        self.assertIn("zoompan=", cmd)
        self.assertIn("1080x806", cmd)
        self.assertIn("-fps_mode cfr -r 30", cmd)
        self.assertIn("setpts=PTS-STARTPTS", cmd)

    def test_visual_generator_skips_cleanly_without_keys(self) -> None:
        plan = {"visual_cues": [{"start": 1.0, "end": 4.0, "layout": "split_top", "prompt": "SMC order block"}]}
        with tempfile.TemporaryDirectory() as td:
            assets, blocked = visual_generator.generate_visuals_from_edit_plan(
                plan, style_name="lesson", work_dir=td, env={}
            )
        self.assertEqual(blocked, [])
        self.assertEqual(len(assets), 1)
        self.assertEqual(assets[0]["source_type"], "skipped")
        self.assertEqual(assets[0]["status"], "skipped")


class TestBroll(unittest.TestCase):
    def test_24h_disk_cache(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cpath = Path(td) / "item.json"
            broll.save_cached_json(cpath, {"hits": [1, 2]})
            self.assertEqual(broll.get_cached_json(cpath, ttl_seconds=60), {"hits": [1, 2]})
            self.assertIsNone(broll.get_cached_json(cpath, ttl_seconds=60, now=time.time() + 120))

    def test_pixabay_prefers_vertical_for_shorts(self) -> None:
        payload = {
            "hits": [
                {
                    "id": 1,
                    "user": "alice",
                    "pageURL": "https://pixabay.com/videos/1",
                    "videos": {"medium": {"url": "https://cdn/land.mp4", "width": 1280, "height": 720}},
                },
                {
                    "id": 2,
                    "user": "bob",
                    "pageURL": "https://pixabay.com/videos/2",
                    "videos": {"medium": {"url": "https://cdn/vert.mp4", "width": 720, "height": 1280}},
                },
            ]
        }
        chosen_vert = broll.select_pixabay_video(payload, prefer_vertical=True)
        self.assertEqual(chosen_vert["url"], "https://cdn/vert.mp4")
        chosen_land = broll.select_pixabay_video(payload, prefer_vertical=False)
        self.assertEqual(chosen_land["url"], "https://cdn/land.mp4")

    def test_broll_no_blue_slate_card_fallback(self) -> None:
        self.assertFalse(hasattr(broll, "build_slate_card_cmd"))
        cue = {"start": 1.0, "duration": 3.0, "query": "gold chart"}
        with tempfile.TemporaryDirectory() as td:
            inbox_dir = Path(td) / "inbox"
            inbox_dir.mkdir()
            local_clip = inbox_dir / "broll_gold_chart.mp4"
            local_clip.write_bytes(b"fake-video")

            res_local = broll.resolve_cue(cue, inbox_dir=inbox_dir, work_dir=Path(td) / "w", env={})
            self.assertEqual(res_local["source_type"], "local")
            self.assertEqual(res_local["status"], "resolved")

            empty_inbox = Path(td) / "empty_inbox"
            empty_inbox.mkdir()
            with mock.patch.object(broll, "fetch_pixabay_broll", return_value=None) as m_pix, \
                 mock.patch.object(broll, "fetch_coverr_broll", return_value=None) as m_cov, \
                 mock.patch.object(broll, "fetch_cloudflare_flux_still", return_value=None) as m_cf, \
                 mock.patch.object(broll, "_run_ffmpeg_cmd") as m_ff:
                res_skip = broll.resolve_cue(
                    cue,
                    inbox_dir=empty_inbox,
                    cache_dir=Path(td) / "cache",
                    work_dir=Path(td) / "work",
                    env={
                        "PIXABAY_API_KEY": "p",
                        "COVERR_API_KEY": "c",
                        "CF_ACCOUNT_ID": "a",
                        "CF_API_TOKEN": "t",
                    },
                )
            m_pix.assert_called_once()
            m_cov.assert_called_once()
            m_cf.assert_called_once()
            m_ff.assert_not_called()  # No FFmpeg blue slate card rendered!
            self.assertEqual(res_skip["source_type"], "skipped")
            self.assertEqual(res_skip["status"], "skipped")
            self.assertEqual(res_skip["path"], "")

    def test_ken_burns_cmd_cfr_30fps(self) -> None:
        kb = " ".join(broll.build_ken_burns_cmd("still.png", "out.mp4", duration=3.0, width=1080, height=1920))
        self.assertIn("zoompan=", kb)
        self.assertIn("1080x1920", kb)
        self.assertIn("-fps_mode cfr -r 30", kb)
        self.assertIn("setpts=PTS-STARTPTS", kb)


class TestQCAndPodcastChapters(unittest.TestCase):
    def test_qc_command_builders_and_parsers(self) -> None:
        self.assertIn("blackdetect=", " ".join(qc.build_blackdetect_cmd("a.mp4")))
        self.assertIn("freezedetect=n=0.003:d=3", " ".join(qc.build_freezedetect_cmd("a.mp4")))
        self.assertIn("volumedetect", " ".join(qc.build_audio_check_cmd("a.mp4")))
        preview_cmd = " ".join(qc.build_preview_sheet_cmd("a.mp4", "p.png", duration=4.0))
        self.assertIn("tile=4x2", preview_cmd)

        blacks = qc.parse_blackdetect_log("[blackdetect] black_start: 1.0 black_end: 1.6 black_duration: 0.6")
        self.assertEqual(len(blacks), 1)
        freezes = qc.parse_freezedetect_log("freeze_start: 0.5\nfreeze_duration: 2.5")
        self.assertEqual(len(freezes), 1)
        vol = qc.parse_volumedetect_log("mean_volume: -18.2 dB\nmax_volume: -1.5 dB")
        self.assertEqual(vol["max_volume"], -1.5)

    def test_qc_evaluation_pass_and_table(self) -> None:
        meta = {"video_codec": "h264", "audio_codec": "aac", "width": 1080, "height": 1920, "duration": 3.2, "has_audio": True}
        overall, checks = qc.evaluate_qc_checks("reel_9x16", meta, [], [], {"max_volume": -1.5}, expected_audio=True)
        self.assertEqual(overall, "PASS")
        self.assertTrue(all(c["status"] == "PASS" for c in checks))

        table = "\n".join(
            qc.format_qc_markdown_table(
                [{"format": "reel_9x16", "overall": overall, "checks": checks, "probe": meta, "blacks": [], "freezes": [], "vol_stats": {"max_volume": -1.5}, "preview_path": "out/ep/p.png"}]
            )
        )
        self.assertIn("| `reel_9x16` | **PASS** |", table)
        self.assertIn("out/ep/p.png", table)

    def test_format_youtube_chapters(self) -> None:
        lines = run_batch.format_youtube_chapters(
            [{"start": 0, "label": "Intro"}, {"start": 125, "label": "Topic"}, {"start": 3661, "label": "Wrap"}]
        )
        self.assertEqual(lines, ["00:00 Intro", "02:05 Topic", "1:01:01 Wrap"])


class TestStylesMusicAndCLI(unittest.TestCase):
    def test_all_five_style_presets_configured(self) -> None:
        expected = ("lesson", "motivational", "emotional", "update", "conversation")
        self.assertEqual(styles.STYLE_NAMES, expected)
        for name in expected:
            cfg = styles.get_style(name)
            self.assertEqual(cfg["name"], name)
            self.assertIn("noise_db", cfg["silence"])
            self.assertIn("min_silence", cfg["silence"])
            self.assertIn("pad", cfg["silence"])
            self.assertIn("uppercase", cfg["captions"])
            self.assertIn("max_words_per_line", cfg["captions"])
            self.assertIn("highlight_color", cfg["captions"])
            self.assertIn("font_size", cfg["captions"])
            self.assertEqual(cfg["music_dir"], f"assets/music/{name}")
            self.assertTrue(cfg["broll_mood_suffix"])

        self.assertTrue(styles.get_style("lesson")["show_disclaimer"])
        for other in ("motivational", "emotional", "update", "conversation"):
            self.assertFalse(styles.get_style(other)["show_disclaimer"])

        self.assertEqual(styles.get_style("lesson")["video_grade"], "")
        self.assertEqual(styles.get_style("update")["video_grade"], "")
        self.assertEqual(styles.get_style("conversation")["video_grade"], "")
        self.assertEqual(styles.get_style("motivational")["video_grade"], "eq=contrast=1.06:saturation=1.12")
        self.assertEqual(styles.get_style("emotional")["video_grade"], "eq=contrast=1.05:saturation=0.78,vignette=PI/5")

    def test_broll_mood_suffix_and_uppercase_ass(self) -> None:
        self.assertIn("cinematic", styles.apply_broll_mood("desk setup", "motivational"))
        phrases = [{"start": 0.0, "end": 1.0, "text": "stay disciplined", "words": [{"word": "stay", "start": 0.0, "end": 0.5}, {"word": "disciplined", "start": 0.5, "end": 1.0}]}]
        ass = captions.phrases_to_ass(phrases, uppercase=True, font_size=66, active_color="&H0000D7FF&")
        self.assertIn("STAY", ass)
        self.assertIn("DISCIPLINED", ass)
        self.assertIn(",66,", ass)

    def test_video_grade_in_filter_and_yt_talk_disclaimer_bottom(self) -> None:
        vf_mot, warnings = render.build_video_filter(
            format_name="reel_9x16",
            chart_crop="blur_bg_pad",
            disclaimer="",
            font_path=None,
            video_grade=styles.get_style("motivational")["video_grade"],
        )
        self.assertEqual(warnings, [])
        self.assertIn("eq=contrast=1.06:saturation=1.12", vf_mot)
        self.assertNotIn("drawtext=", vf_mot)

        vf_talk, _ = render.build_video_filter(
            format_name="yt_talk",
            disclaimer="Educational commentary only. Not financial advice.",
            font_path="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        )
        self.assertIn("h-th-60", vf_talk)

    def test_music_mix_cmd_and_folder_discovery(self) -> None:
        cmd = render.build_music_mix_cmd("in.mp4", "assets/music/motivational/bg.mp3", "out.mp4")
        joined = " ".join(cmd)
        self.assertIn("-stream_loop -1", joined)
        self.assertIn("volume=-22dB", joined)
        self.assertIn("sidechaincompress=", joined)
        self.assertIn("amix=inputs=2:duration=first", joined)
        self.assertIn("-c:v copy", joined)
        self.assertIn("-c:a aac -b:a 192k", joined)

        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "assets" / "music" / "motivational"
            mdir.mkdir(parents=True)
            self.assertIsNone(styles.find_music_track("motivational", root_dir=td))
            track = mdir / "focus.mp3"
            track.write_bytes(b"ID3fake")
            self.assertEqual(styles.find_music_track("motivational", root_dir=td), track)

    def test_formats_filtering_and_cli_flags(self) -> None:
        self.assertEqual(run_batch.resolve_target_formats("reel_9x16", ["reel_9x16", "yt_short", "yt_talk"]), ["reel_9x16"])
        self.assertEqual(run_batch.resolve_target_formats("yt_talk", ["reel_9x16", "yt_short", "yt_talk"]), ["yt_talk"])
        self.assertEqual(run_batch.resolve_target_formats("all", ["reel_9x16", "yt_short", "yt_talk"]), ["reel_9x16", "yt_short", "yt_talk"])

        args = run_batch.build_parser().parse_args(
            ["--spec", "specs/episode_01.json", "--style", "motivational", "--formats", "reel_9x16", "--caption-language", "tamil", "--dry-run"]
        )
        self.assertEqual(args.style, "motivational")
        self.assertEqual(args.formats, "reel_9x16")
        self.assertEqual(args.caption_language, "tamil")
        self.assertTrue(args.dry_run)

    def test_workflow_contains_caching_dropdowns_and_secrets(self) -> None:
        wf_text = Path(".github/workflows/edit_batch.yml").read_text(encoding="utf-8")
        self.assertNotIn("\t", wf_text)
        self.assertIn("hashFiles('requirements.txt')", wf_text)
        self.assertIn("hf-whisper-small-", wf_text)
        self.assertIn("fonts-noto-core", wf_text)
        self.assertIn("caption_language:", wf_text)
        self.assertIn("formats:", wf_text)
        for secret in ("GEMINI_API_KEY", "GEMINI_MODEL", "CF_ACCOUNT_ID", "CF_API_TOKEN", "PIXABAY_API_KEY", "COVERR_API_KEY"):
            self.assertIn(f"secrets.{secret}", wf_text)


class TestRootCauseRegressions(unittest.TestCase):
    def test_whisper_loads_wav_to_float32_array_never_passes_path(self) -> None:
        import io
        import struct
        import sys
        import types
        import wave

        class FakeArray(list):
            def __init__(self, data, dtype=None):
                super().__init__(data)
                self.dtype = dtype

            @property
            def size(self) -> int:
                return len(self)

            def astype(self, dtype):
                return FakeArray([float(x) for x in self], dtype=dtype)

            def __truediv__(self, val):
                return FakeArray([x / val for x in self], dtype=self.dtype)

        fake_np = types.ModuleType("numpy")
        fake_np.float32 = "float32"
        fake_np.int16 = "int16"
        fake_np.zeros = lambda n, dtype=None: FakeArray([0.0] * n, dtype=dtype)
        fake_np.frombuffer = lambda buf, dtype=None: FakeArray(
            list(struct.unpack(f"<{len(buf) // 2}h", buf)), dtype=dtype
        )
        fake_np.clip = lambda arr, lo, hi: FakeArray([max(lo, min(hi, x)) for x in arr], dtype=arr.dtype)
        fake_np.ascontiguousarray = lambda arr, dtype=None: FakeArray(list(arr), dtype=dtype)

        captured: dict[str, object] = {}

        class FakeModel:
            def __init__(self, model_size, device=None, compute_type=None):
                captured["model_size"] = model_size

            def transcribe(self, audio, **kwargs):
                captured["audio_arg"] = audio
                captured["kwargs"] = kwargs
                info = mock.Mock(language="ta", language_probability=0.92)
                seg = mock.Mock(
                    start=0.0,
                    end=1.0,
                    text="Market open",
                    words=[mock.Mock(word="Market", start=0.0, end=0.5), mock.Mock(word="open", start=0.5, end=1.0)],
                )
                return [seg], info

        fake_fw = types.ModuleType("faster_whisper")
        fake_fw.WhisperModel = FakeModel

        with tempfile.TemporaryDirectory() as td:
            wav_path = Path(td) / "sample.wav"
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(struct.pack("<4h", 0, 16384, -16384, 32767))

            with mock.patch.dict(sys.modules, {"numpy": fake_np, "faster_whisper": fake_fw}), \
                 mock.patch.object(captions, "get_installed_versions", return_value={"faster-whisper": "1.2.1", "av": "18.1.0"}):
                res = captions.generate_captions(
                    trimmed_media_path="unused.mp4",
                    out_dir=td,
                    stem="ep_test",
                    episode_id="ep_test",
                    wav_input_path=wav_path,
                )

        self.assertTrue(res["ok"])
        self.assertNotIsInstance(captured["audio_arg"], (str, Path))
        self.assertEqual(getattr(captured["audio_arg"], "dtype", None), "float32")
        self.assertAlmostEqual(captured["audio_arg"][1], 0.5, places=3)
        self.assertAlmostEqual(captured["audio_arg"][2], -0.5, places=3)
        self.assertEqual(res["detected_language"], "ta")
        self.assertGreaterEqual(res["caption_line_count"], 1)

        # Verify version diagnostics appear when transcribe raises PyAV-like error
        class FailingModel(FakeModel):
            def transcribe(self, audio, **kwargs):
                raise TypeError("open() got an unexpected keyword argument 'metadata_errors'")

        fake_fw_fail = types.ModuleType("faster_whisper")
        fake_fw_fail.WhisperModel = FailingModel
        with tempfile.TemporaryDirectory() as td:
            wav_path = Path(td) / "sample.wav"
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(struct.pack("<2h", 0, 1000))
            with mock.patch.dict(sys.modules, {"numpy": fake_np, "faster_whisper": fake_fw_fail}), \
                 mock.patch.object(captions, "get_installed_versions", return_value={"faster-whisper": "1.2.1", "av": "19.0.1"}):
                fail_res = captions.generate_captions(
                    trimmed_media_path="unused.mp4", out_dir=td, stem="ep_fail", wav_input_path=wav_path
                )
        self.assertFalse(fail_res["ok"])
        self.assertIn("faster-whisper=1.2.1", fail_res["blocked"][0]["detail"])
        self.assertIn("av=19.0.1", fail_res["blocked"][0]["detail"])
        self.assertTrue(fail_res["warnings"])

    def test_director_empty_model_404_redaction_and_list_models_fallback(self) -> None:
        import io

        secret = "SUPER_SECRET_GEMINI_KEY_XYZ"
        called_models: list[str] = []

        def fake_call(words_data, api_key, model=None, **kwargs):
            called_models.append(model)
            if model == "gemini-2.5-flash":
                body = io.BytesIO(f'{{"error":{{"message":"model not found for key {secret}"}}}}'.encode("utf-8"))
                raise urllib.error.HTTPError("https://generativelanguage.googleapis.com", 404, "Not Found", {}, body)
            return {
                "hook_text": "Wait for liquidity sweep",
                "cleaned_captions": [{"start": 0.0, "end": 2.0, "text": "Liquidity sweep paarunga"}],
                "visual_cues": [{"start": 0.5, "end": 2.8, "layout": "fullscreen", "prompt": "Dark-slate editorial desk"}],
                "zooms": [{"start": 1.0, "end": 3.0, "scale": 1.12}],
                "callouts": [],
                "sfx_cues": [{"time": 1.0, "type": "whoosh"}],
                "viral_clips": [],
            }

        fake_models = [
            {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-embedding-001", "supportedGenerationMethods": ["embedContent"]},
            {"name": "models/gemini-3.5-flash-tts", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-3.8-flash-image-preview", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-3.5-flash-lite", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-4.0-flash-thinking", "supportedGenerationMethods": ["generateContent"]},
        ]

        with mock.patch.object(director, "call_gemini_director", side_effect=fake_call), \
             mock.patch.object(director, "list_gemini_models", return_value=fake_models) as m_list:
            res = director.create_edit_plan(
                words_data={"detected_language": "ta", "phrases": [{"start": 0.0, "end": 2.0, "text": "raw"}]},
                episode_id="ep_404_ok",
                duration=20.0,
                env={"GEMINI_API_KEY": f"  {secret}  ", "GEMINI_MODEL": ""},
            )

        m_list.assert_called_once()
        self.assertEqual(called_models, ["gemini-2.5-flash", "gemini-3.8-flash"])
        plan = res["edit_plan"]
        self.assertEqual(plan["planner"], "gemini")
        self.assertEqual(plan["model"], "gemini-3.8-flash")
        self.assertEqual(plan["hook_text"], "Wait for liquidity sweep")
        # Opening 3.0s hook rule enforced: fullscreen -> split_top
        self.assertEqual(plan["visual_cues"][0]["layout"], "split_top")
        self.assertNotIn(secret, plan["note"])

        # Also verify key redaction when ListModels fails after HTTP 404
        def always_404(words_data, api_key, model=None, **kwargs):
            body = io.BytesIO(f"Not found using {secret}".encode("utf-8"))
            raise urllib.error.HTTPError("https://generativelanguage.googleapis.com", 404, "Not Found", {}, body)

        with mock.patch.object(director, "call_gemini_director", side_effect=always_404), \
             mock.patch.object(director, "list_gemini_models", return_value=[]):
            fail_res = director.create_edit_plan(
                words_data={"detected_language": "ta", "phrases": []},
                episode_id="ep_404_fail",
                duration=20.0,
                env={"GEMINI_API_KEY": secret, "GEMINI_MODEL": ""},
            )
        self.assertEqual(fail_res["edit_plan"]["planner"], "local_fallback")
        self.assertIn("gemini-2.5-flash", fail_res["edit_plan"]["note"])
        self.assertIn("Not found using [REDACTED]", fail_res["edit_plan"]["note"])
        self.assertNotIn(secret, fail_res["edit_plan"]["note"])

    def test_run_batch_skips_template_broll_on_custom_video_url(self) -> None:
        sample = [{"start": 1.0, "duration": 2.0, "query": "stock chart candlestick"}]
        kept_default, skipped_default = run_batch.resolve_spec_broll_cues(sample, video_url="", use_spec_broll=False)
        self.assertEqual(len(kept_default), 1)
        self.assertFalse(skipped_default)

        dropped, skipped_url = run_batch.resolve_spec_broll_cues(
            sample, video_url="https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrSt/view", use_spec_broll=False
        )
        self.assertEqual(dropped, [])
        self.assertTrue(skipped_url)

        kept_explicit, skipped_explicit = run_batch.resolve_spec_broll_cues(
            sample, video_url="https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrSt/view", use_spec_broll=True
        )
        self.assertEqual(len(kept_explicit), 1)
        self.assertFalse(skipped_explicit)

    def test_visual_generator_rejects_near_black_png(self) -> None:
        import struct
        import zlib

        def write_solid_png(path: Path, r: int, g: int, b: int, size: int = 16) -> None:
            raw = b"".join(b"\x00" + bytes([r, g, b]) * size for _ in range(size))

            def chunk(ctype: bytes, data: bytes) -> bytes:
                return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)

            ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
            path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))

        with tempfile.TemporaryDirectory() as td:
            black_png = Path(td) / "black.png"
            slate_png = Path(td) / "slate.png"
            write_solid_png(black_png, 2, 2, 2)
            write_solid_png(slate_png, 38, 52, 72)

            ok_black, stats_black = visual_generator.check_image_brightness(black_png)
            self.assertFalse(ok_black)
            self.assertLess(stats_black["mean_luma"], 15.0)

            ok_slate, stats_slate = visual_generator.check_image_brightness(slate_png)
            self.assertTrue(ok_slate)
            self.assertGreaterEqual(stats_slate["mean_luma"], 15.0)

            # End-to-end rejection unlinks poisoned near-black image and skips cleanly
            plan = {"visual_cues": [{"start": 1.0, "end": 4.0, "layout": "fullscreen", "prompt": "dark candle"}]}
            with mock.patch.object(visual_generator, "generate_cloudflare_image", return_value=black_png):
                assets, blocked = visual_generator.generate_visuals_from_edit_plan(
                    plan, work_dir=td, env={"CF_ACCOUNT_ID": "a", "CF_API_TOKEN": "t"}
                )
            self.assertEqual(blocked, [])
            self.assertEqual(assets[0]["source_type"], "rejected_near_black")
            self.assertEqual(assets[0]["status"], "skipped")
            self.assertEqual(assets[0]["layout"], "split_top")  # hook guard also enforced
            self.assertFalse(black_png.exists())

    def test_silence_cut_adaptive_threshold_and_removed_duration(self) -> None:
        denoise_cmd = " ".join(silence_cut.build_denoise_wav_cmd("raw.mp4", "clean.wav"))
        self.assertIn("highpass=f=115:p=2", denoise_cmd)
        self.assertIn("afftdn=nr=14:nf=-36:tn=1", denoise_cmd)
        self.assertIn("deesser=i=0.3", denoise_cmd)
        self.assertEqual(silence_cut.compute_adaptive_noise_db(-32.0, -16.0), -28.0)
        self.assertEqual(silence_cut.compute_adaptive_noise_db(-32.0, -5.0), -22.0)   # clamped max
        self.assertEqual(silence_cut.compute_adaptive_noise_db(-42.0, None), -38.0)   # clamped min

        responses = [
            mock.Mock(returncode=0, stdout="", stderr="mean_volume: -18.0 dB"),  # volumedetect
            mock.Mock(returncode=0, stdout="", stderr=""),                       # silencedetect pass 1 -> 0 silences
            mock.Mock(
                returncode=0,
                stdout="",
                stderr="silence_start: 2.0\nsilence_end: 3.5 | silence_duration: 1.5\n",
            ),  # adaptive retry finds pause
        ]
        with mock.patch("pipeline.silence_cut.shutil.which", return_value="/usr/bin/ffmpeg"), \
             mock.patch("pipeline.silence_cut.subprocess.run", side_effect=responses):
            res = silence_cut.detect_silences("clean.wav", total_duration=10.0, profile_name="short_form")

        self.assertTrue(res["ok"])
        self.assertTrue(res["adaptive_retry"])
        self.assertEqual(len(res["silences"]), 1)
        self.assertGreater(res["removed_duration"], 1.0)
        self.assertEqual(res["mean_volume_db"], -18.0)

    def test_committed_sfx_wavs_valid_and_loaded(self) -> None:
        import wave

        expected_sfx = {"whoosh", "pop", "riser", "click", "stamp", "tick"}
        sfx_map = render.find_sfx_map("assets/sfx")
        self.assertEqual(set(sfx_map.keys()), expected_sfx)
        self.assertTrue((Path("assets/sfx") / "CREDITS.md").is_file())
        for name in expected_sfx:
            path = sfx_map[name]
            self.assertEqual(path.suffix.lower(), ".wav")
            self.assertGreater(path.stat().st_size, 1000)
            with wave.open(str(path), "rb") as wf:
                self.assertEqual(wf.getnchannels(), 1)
                self.assertEqual(wf.getsampwidth(), 2)
                self.assertEqual(wf.getframerate(), 44100)
                self.assertGreater(wf.getnframes(), 1000)

    def test_hook_badge_progress_bar_and_requirements_pin(self) -> None:
        cmd = " ".join(
            render.build_post_overlay_cmd(
                base_video_path="tmp/base.mp4",
                output_path="out/ep/final.mp4",
                format_name="reel_9x16",
                font_path="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                duration_seconds=42.0,
                hook_text="Wait for liquidity sweep",
            )
        )
        self.assertIn("0xF5B700", cmd)
        self.assertIn("overlay=x='-w+w*min(t/42.000,1)':y=H-20", cmd)
        self.assertIn("WAIT FOR LIQUIDITY SWEEP", cmd)
        self.assertIn("enable='between(t,0.000,2.500)'", cmd)

        reqs = Path("requirements.txt").read_text(encoding="utf-8")
        self.assertIn("numpy", reqs)
        self.assertIn("av>=11,<19", reqs)


class TestCoreFourFixes(unittest.TestCase):
    def test_whisper_transcribes_silence_cut_timeline_with_anti_loop_kwargs(self) -> None:
        import struct
        import sys
        import types
        import wave

        class FakeArray(list):
            def __init__(self, data, dtype=None):
                super().__init__(data)
                self.dtype = dtype

            @property
            def size(self) -> int:
                return len(self)

            def astype(self, dtype):
                return FakeArray([float(x) for x in self], dtype=dtype)

            def __truediv__(self, val):
                return FakeArray([x / val for x in self], dtype=self.dtype)

        fake_np = types.ModuleType("numpy")
        fake_np.float32 = "float32"
        fake_np.int16 = "int16"
        fake_np.zeros = lambda n, dtype=None: FakeArray([0.0] * n, dtype=dtype)
        fake_np.frombuffer = lambda buf, dtype=None: FakeArray(
            list(struct.unpack(f"<{len(buf) // 2}h", buf)), dtype=dtype
        )
        fake_np.clip = lambda arr, lo, hi: FakeArray([max(lo, min(hi, x)) for x in arr], dtype=arr.dtype)
        fake_np.ascontiguousarray = lambda arr, dtype=None: FakeArray(list(arr), dtype=dtype)

        seen_init: dict[str, object] = {}
        seen_transcribe: dict[str, object] = {}

        class StrictModel:
            def __init__(self, model_size, device="cpu", compute_type="int8", cpu_threads=1):
                seen_init.update({"device": device, "compute_type": compute_type, "cpu_threads": cpu_threads})

            def transcribe(
                self,
                audio,
                language=None,
                beam_size=5,
                vad_filter=False,
                word_timestamps=False,
                condition_on_previous_text=True,
                no_speech_threshold=0.6,
                log_prob_threshold=-1.0,
                compression_ratio_threshold=2.4,
                initial_prompt=None,
            ):
                seen_transcribe.update({
                    "beam_size": beam_size,
                    "condition_on_previous_text": condition_on_previous_text,
                    "no_speech_threshold": no_speech_threshold,
                    "log_prob_threshold": log_prob_threshold,
                    "compression_ratio_threshold": compression_ratio_threshold,
                })
                return [], mock.Mock(language="ta", language_probability=0.8)

        fake_fw = types.ModuleType("faster_whisper")
        fake_fw.WhisperModel = StrictModel

        with tempfile.TemporaryDirectory() as td:
            wav_path = Path(td) / "cut.wav"
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(struct.pack("<4h", 0, 5000, -5000, 0))
            with mock.patch.dict(sys.modules, {"numpy": fake_np, "faster_whisper": fake_fw}):
                res = captions.generate_captions("base_concat.mp4", td, "ep", wav_input_path=wav_path)

        self.assertTrue(res["ok"])
        self.assertEqual(seen_transcribe["beam_size"], 2)
        self.assertFalse(seen_transcribe["condition_on_previous_text"])
        self.assertEqual(seen_transcribe["no_speech_threshold"], 0.6)
        self.assertEqual(seen_transcribe["log_prob_threshold"], -1.0)
        self.assertEqual(seen_transcribe["compression_ratio_threshold"], 2.2)
        self.assertGreaterEqual(int(seen_init["cpu_threads"]), 1)

        # Verify run_batch passes silence-cut base_concat.mp4 (never raw uncut source) to generate_captions
        captured_paths: list[str] = []
        with tempfile.TemporaryDirectory() as td:
            raw_mp4 = Path(td) / "raw.mp4"
            raw_mp4.write_bytes(b"fake")
            spec_file = Path(td) / "spec.json"
            spec_file.write_text(json.dumps({"episode_id": "ep_sync", "mode": "trading", "title": "Sync Test"}), encoding="utf-8")

            def fake_render(source_path, keep_intervals, output_path, **kwargs):
                Path(output_path).parent.mkdir(parents=True, exist_ok=True)
                Path(output_path).write_bytes(b"cut")
                return {"ok": True, "output_path": str(output_path), "warnings": [], "blocked": [], "commands": []}

            def fake_caps(trimmed_media_path, **kwargs):
                captured_paths.append(str(trimmed_media_path))
                return {
                    "ok": True, "srt_path": "", "ass_path": "", "words_path": "",
                    "words_data": {"detected_language": "en", "phrases": []}, "phrases": [],
                    "suspect_repeats": [], "detected_language": "en", "language_probability": 0.9,
                    "caption_language": "tanglish", "font_name": "DejaVu Sans",
                    "caption_line_count": 0, "dialogue_count": 0, "versions": {}, "warnings": [], "blocked": [],
                }

            with mock.patch("run_batch.ingest.resolve_input", return_value={"ok": True, "path": str(raw_mp4), "blocked": []}), \
                 mock.patch("run_batch.ingest.probe_media", return_value={"ok": True, "metadata": {"width": 1080, "height": 1920, "fps": 30, "duration": 10.0, "has_audio": True, "rotation": 0}, "blocked": []}), \
                 mock.patch("run_batch.silence_cut.extract_denoised_wav", return_value={"ok": True, "wav_path": str(Path(td) / "raw_denoised.wav"), "blocked": []}), \
                 mock.patch("run_batch.silence_cut.detect_silences", return_value={"ok": True, "silences": [(3.0, 5.0)], "keep_intervals": [(0.0, 3.18), (4.82, 10.0)], "edl": {"episode_id": "ep_sync", "kept_duration": 8.36, "removed_duration": 1.64, "keep_intervals": []}, "removed_duration": 1.64, "effective_noise_db": -32.0, "mean_volume_db": -20.0, "adaptive_retry": False, "blocked": []}), \
                 mock.patch("run_batch.render.render_format", side_effect=fake_render), \
                 mock.patch("run_batch.captions.generate_captions", side_effect=fake_caps), \
                 mock.patch("run_batch.director.create_edit_plan", return_value={"ok": True, "edit_plan": {"planner": "local_fallback", "model": "deterministic-local", "note": "test", "cleaned_captions": [], "zooms": [], "visual_cues": [], "callouts": [], "sfx_cues": [], "viral_clips": []}, "edit_plan_path": "", "warnings": [], "blocked": []}), \
                 mock.patch("run_batch.render.apply_post_overlays", return_value={"ok": True, "output_path": str(Path(td) / "final.mp4"), "blocked": []}), \
                 mock.patch("run_batch.render.mix_sfx_cues", return_value={"ok": True, "skipped": True, "mixed_count": 0, "blocked": []}), \
                 mock.patch("run_batch.qc.run_qc_and_preview", return_value={"format": "reel_9x16", "overall": "PASS", "checks": [], "probe": None, "blacks": [], "freezes": [], "vol_stats": {}, "preview_path": "", "blocked": []}):
                run_batch.run_batch(
                    spec_path=spec_file,
                    local_path=str(raw_mp4),
                    formats="reel_9x16",
                    out_dir=Path(td) / "out",
                    tmp_dir=Path(td) / "tmp",
                    status_path=Path(td) / "STATUS.md",
                )
            report_text = (Path(td) / "out" / "ep_sync_REPORT.md").read_text(encoding="utf-8")

        self.assertEqual(len(captured_paths), 1)
        self.assertTrue(captured_paths[0].endswith("base_concat.mp4"))
        self.assertNotIn("raw_denoised.wav", captured_paths[0])
        self.assertNotIn("raw.mp4", captured_paths[0])
        self.assertIn("[timing] silence=", report_text)
        self.assertIn("## Timing", report_text)
        self.assertIn("Cleaned Captions Count", report_text)

    def test_stuck_word_phrase_clamping_non_overlap_and_repeat_detection(self) -> None:
        raw_phrases = [
            {
                "start": 0.0,
                "end": 9.5,  # stuck phrase!
                "text": "compared to",
                "words": [
                    {"word": "compared", "start": 0.0, "end": 4.2},  # stuck word!
                    {"word": "to", "start": 0.5, "end": 5.0},
                ],
            },
            {
                "start": 0.8,  # overlaps previous phrase!
                "end": 4.0,
                "text": "market open now",
                "words": [
                    {"word": "market", "start": 0.8, "end": 1.1},
                    {"word": "open", "start": 1.1, "end": 1.4},
                    {"word": "now", "start": 1.4, "end": 1.6},
                ],
            },
            {
                "start": 4.2,
                "end": 4.8,
                "text": "market open now",
                "words": [],
            },
        ]
        clamped = captions.clamp_and_sanitize_phrases(raw_phrases, caption_language="tanglish")
        self.assertLessEqual(clamped[0]["end"] - clamped[0]["start"], 2.6 + 1e-6)
        self.assertLessEqual(clamped[0]["words"][0]["end"] - clamped[0]["words"][0]["start"], 0.9 + 1e-6)
        self.assertLessEqual(clamped[0]["end"], clamped[1]["start"] + 1e-6)
        self.assertLessEqual(clamped[1]["end"], clamped[1]["words"][-1]["end"] + 0.15 + 1e-6)

        repeats = captions.detect_suspect_repeats([
            {"start": 0.0, "end": 0.5, "text": "compared to"},
            {"start": 3.0, "end": 3.5, "text": "compared to"},
        ])
        self.assertEqual(len(repeats), 1)
        self.assertEqual(repeats[0]["text"], "compared to")

    def test_tamil_to_tanglish_transliteration_and_wrapping(self) -> None:
        tamil_sample = "மார்க்கெட் ஓபன் ஆகும்போது liquidity sweep பாருங்க"
        translit = captions.transliterate_tamil_to_tanglish(tamil_sample)
        self.assertFalse(captions.has_tamil_unicode(translit))
        self.assertIn("liquidity sweep", translit)

        wrapped = captions.wrap_caption_lines("Market open aagumbothu liquidity sweep paarunga", max_chars=22)
        for line in wrapped.split(r"\N"):
            self.assertLessEqual(len(line), 22)

        ass = captions.phrases_to_ass(
            [{"start": 0.0, "end": 1.8, "text": tamil_sample}],
            caption_language="tanglish",
        )
        self.assertFalse(captions.has_tamil_unicode(ass))
        self.assertIn("WrapStyle: 0", ass)
        self.assertIn(",80,80,", ass)

    def test_relaxed_style_pauses_breath_cushion_and_micro_fades(self) -> None:
        expected = {
            "lesson": (0.80, 0.18),
            "conversation": (0.90, 0.20),
            "emotional": (1.00, 0.22),
            "update": (0.65, 0.16),
            "motivational": (0.55, 0.15),
        }
        for name, (min_sil, pad) in expected.items():
            cfg = styles.get_style(name)["silence"]
            self.assertEqual(cfg["min_silence"], min_sil)
            self.assertEqual(cfg["pad"], pad)

        # Pause >1.0s keeps >=0.18s breath cushion even when motivational pad=0.15
        keeps = silence_cut.silences_to_keep_intervals([(2.0, 3.8)], total_duration=6.0, pad=0.15)
        self.assertEqual(keeps, [(0.0, 2.18), (3.62, 6.0)])

        cmd, _ = render.build_segment_cmd("in.mp4", 1.0, 3.5, "seg.mp4", "reel_9x16", font_path=None, disclaimer="")
        joined = " ".join(cmd)
        self.assertIn("afade=t=in:st=0:d=0.0250", joined)
        self.assertIn("afade=t=out:st=2.4750:d=0.0250", joined)
        self.assertIn("-ar 48000", joined)
        self.assertIn("highpass=f=115:p=2", joined)
        self.assertIn("afftdn=nr=14:nf=-36:tn=1", joined)
        self.assertIn("deesser=i=0.3", joined)
        self.assertIn("acompressor=threshold=-20dB:ratio=2.5:attack=5:release=120:makeup=2", joined)
        self.assertIn("alimiter=limit=0.89", joined)

    def test_fast_non_zoompan_punch_in_and_ci_preset(self) -> None:
        slices = render.split_timeline_for_zooms(10.0, [{"start": 3.0, "end": 5.0, "scale": 1.12}, {"start": 7.0, "end": 8.0, "scale": 1.01}])
        self.assertEqual(slices, [(0.0, 3.0, 1.0), (3.0, 5.0, 1.12), (5.0, 10.0, 1.0)])

        zcmd = " ".join(render.build_zoom_segment_cmd("base.mp4", 3.0, 5.0, "z.mp4", 1080, 1920, scale=1.12))
        self.assertNotIn("zoompan", zcmd)
        self.assertIn("crop=w=trunc(iw/1.120/2)*2", zcmd)
        self.assertIn("scale=1080:1920:flags=fast_bilinear", zcmd)
        self.assertIn("-fps_mode cfr -r 30", zcmd)
        self.assertIn("-ar 48000", zcmd)
        self.assertIn("afade=t=in:st=0:d=0.0250", zcmd)

        with mock.patch.dict("os.environ", {"CI": "true"}):
            self.assertEqual(render.get_x264_preset(), "superfast")
        with mock.patch.dict("os.environ", {k: v for k, v in __import__("os").environ.items() if k != "CI"}, clear=True):
            self.assertEqual(render.get_x264_preset(), "veryfast")
        with mock.patch("pipeline.render._get_ffmpeg_supported_filters", return_value={"highpass", "lowpass", "loudnorm"}):
            fallback_af = render.resolve_compatible_audio_filter(render.UNIVERSAL_AUDIO_FILTER, ffmpeg_bin="fake_ff")
        self.assertNotIn("afftdn", fallback_af)
        self.assertNotIn("deesser", fallback_af)
        self.assertNotIn("equalizer", fallback_af)
        self.assertNotIn("alimiter", fallback_af)
        self.assertIn("highpass=f=115:p=2", fallback_af)

        tline = run_batch.format_timing_line({"silence": 1.2, "captions": 20.5, "director": 2.3, "render": 18.0, "qc": 3.1, "total": 45.1})
        self.assertEqual(tline, "[timing] silence=1.2s captions=20.5s director=2.3s render=18.0s qc=3.1s total=45.1s")


class TestPhase1ReelKit(unittest.TestCase):
    def test_bundled_ofl_fonts_and_dejavu_fallback(self) -> None:
        fonts_dir = Path("assets/fonts")
        for fname in (
            "InterVariable.ttf",
            "InterVariable-Italic.ttf",
            "JetBrainsMono-Variable.ttf",
            "Inter-LICENSE.txt",
            "JetBrainsMono-OFL.txt",
        ):
            p = fonts_dir / fname
            self.assertTrue(p.is_file(), f"Missing bundled font/license: {p}")
            self.assertGreater(p.stat().st_size, 1000)

        fam, fdir = captions.resolve_caption_font("tanglish", prefer_bundled=True, fonts_dir=fonts_dir)
        self.assertEqual(fam, "Inter")
        self.assertEqual(Path(fdir or ""), fonts_dir)

        ta_fam, ta_dir = captions.resolve_caption_font("tamil", prefer_bundled=True, fonts_dir=fonts_dir)
        self.assertEqual(ta_fam, "Noto Sans Tamil")
        self.assertIsNone(ta_dir)

        with tempfile.TemporaryDirectory() as empty_dir:
            fb_fam, fb_dir = captions.resolve_caption_font("english", prefer_bundled=True, fonts_dir=empty_dir)
            self.assertEqual(fb_fam, "DejaVu Sans")
            self.assertIsNone(fb_dir)

    def test_audio_clean_light_strong_and_ab_wav(self) -> None:
        import struct
        import wave

        light = audio_clean.LIGHT_POLISH_FILTER
        for token in (
            "highpass=f=115:p=2",
            "afftdn=nr=14:nf=-36:tn=1",
            "equalizer=f=300:t=q:w=1.0:g=-2.5",
            "equalizer=f=3000:t=q:w=1.2:g=2",
            "highshelf=f=7500:g=1",
            "deesser=i=0.3",
            "acompressor=threshold=-20dB:ratio=2.5:attack=5:release=120:makeup=2",
            "alimiter=limit=0.89",
            "loudnorm=I=-14:TP=-1.5:LRA=11",
        ):
            self.assertIn(token, light)

        # Fallback cleanly when scipy/numpy missing in sandbox VM
        with mock.patch.dict("sys.modules", {"scipy": None, "scipy.signal": None}):
            res = audio_clean.clean_wav_strong("in.wav", "out.wav")
        self.assertFalse(res["ok"])
        self.assertEqual(res["mode_used"], "light")

        # Verify A/B snippet WAV helper using real stdlib 48kHz mono PCM WAVs
        with tempfile.TemporaryDirectory() as td:
            orig = Path(td) / "orig.wav"
            clean = Path(td) / "clean.wav"
            ab = Path(td) / "ab.wav"
            sr = 48000
            frames = struct.pack("<h", 1200) * (sr * 1)
            for p in (orig, clean):
                with wave.open(str(p), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(sr)
                    wf.writeframes(frames)
            audio_clean.create_ab_comparison_wav(orig, clean, ab, snippet_seconds=0.5, gap_seconds=0.2)
            with wave.open(str(ab), "rb") as wf:
                self.assertEqual(wf.getframerate(), sr)
                self.assertEqual(wf.getnchannels(), 1)
                self.assertAlmostEqual(wf.getnframes() / sr, 1.2, places=2)

    def test_audio_clean_spectral_gate_with_mocked_numpy_scipy(self) -> None:
        # Exercise compute_spectral_gate_mask floor & smoothing contract with real numpy if installed, else skip check safely
        try:
            import numpy as np  # type: ignore[import-not-found]
        except ImportError:
            # Verify strong filter mux command and graceful fallback instead
            mux = " ".join(audio_clean.build_replace_audio_polish_cmd("v.mp4", "g.wav", "out.mp4"))
            self.assertIn("-ar 48000", mux)
            self.assertIn("deesser=i=0.3", mux)
            return
        mag = np.vstack([np.concatenate([np.full(10, 0.01), np.full(10, 0.5)]) for _ in range(8)]).astype(np.float32)
        mask = audio_clean.compute_spectral_gate_mask(mag, room_tone_floor=0.06, smooth_decay=0.72)
        self.assertGreaterEqual(float(mask.min()), 0.06 - 1e-5)
        self.assertLessEqual(float(mask.max()), 1.0 + 1e-5)

    def test_silence_cut_rms_verification_and_retake_flagger(self) -> None:
        # Word-interval protection prevents clipping soft spoken words
        verified = silence_cut.verify_silences_with_rms_and_words(
            silences=[(1.0, 3.5), (5.0, 7.0)],
            rms_silences=[(1.1, 3.4), (5.0, 7.0)],
            words=[{"word": "sweep", "start": 2.1, "end": 2.5}],
            min_silence=0.80,
        )
        # (1.1, 3.4) minus [2.05, 2.55] yields (1.1, 2.05)=0.95s and (2.55, 3.4)=0.85s
        self.assertEqual(verified, [(1.1, 2.05), (2.55, 3.4), (5.0, 7.0)])

        # Relaxed lesson 0.80/0.18 still preserved
        keeps = silence_cut.silences_to_keep_intervals([(2.0, 3.5)], total_duration=6.0, pad=0.18)
        self.assertEqual(keeps, [(0.0, 2.18), (3.32, 6.0)])

        # Report-only retake diagnostic flags repeated 3-word phrases within 8.0s
        words = [
            {"word": "wait", "start": 0.5, "end": 0.7},
            {"word": "for", "start": 0.7, "end": 0.9},
            {"word": "sweep", "start": 0.9, "end": 1.2},
            {"word": "wait", "start": 3.0, "end": 3.2},
            {"word": "for", "start": 3.2, "end": 3.4},
            {"word": "sweep", "start": 3.4, "end": 3.7},
            {"word": "wait", "start": 15.0, "end": 15.2},
            {"word": "for", "start": 15.2, "end": 15.4},
            {"word": "sweep", "start": 15.4, "end": 15.7},
        ]
        retakes = silence_cut.detect_retakes(words, window_seconds=8.0, ngram_size=3)
        self.assertEqual(len(retakes), 1)
        self.assertEqual(retakes[0]["phrase"], "wait for sweep")

    def test_whisper_chunks_tanglish_never_locks_language_and_stuck_word_warn(self) -> None:
        from types import SimpleNamespace

        calls: list[dict[str, object]] = []

        class FakeModel:
            def transcribe(self, arr, **kwargs):
                calls.append({"len": len(arr), "language": kwargs.get("language")})
                if len(calls) == 1:
                    words = [
                        SimpleNamespace(word="market", start=0.2, end=0.5),
                        SimpleNamespace(word="open", start=3.4, end=3.8),
                    ]
                    return [SimpleNamespace(start=0.2, end=3.8, text="market open", words=words)], SimpleNamespace(language="en", language_probability=0.8)
                words = [
                    SimpleNamespace(word="open", start=0.1, end=0.4),   # before +0.25s keep edge -> dropped
                    SimpleNamespace(word="paarunga", start=0.35, end=3.6),  # > 3.0s raw word -> flagged
                ]
                return [SimpleNamespace(start=0.1, end=3.6, text="open paarunga", words=words)], SimpleNamespace(language="ta", language_probability=0.7)

        fake_audio = [0.0] * (16000 * 7)  # 7.0s audio -> chunks [0..4] and [3.5..7]
        _, flat_words, raw_timings, det_lang, _ = captions.transcribe_audio_chunks(
            FakeModel(),
            fake_audio,
            {"beam_size": 2, "word_timestamps": True},
            caption_language="tanglish",
            sample_rate=16000,
        )
        self.assertEqual(len(calls), 2)
        self.assertIsNone(calls[0]["language"])
        self.assertIsNone(calls[1]["language"])  # NEVER lock after chunk 0 in tanglish mode!
        self.assertEqual([w["word"] for w in flat_words], ["market", "open", "paarunga"])
        self.assertEqual(det_lang, "en")

        stuck = captions.detect_stuck_word_warnings(raw_timings, max_duration=3.0)
        self.assertEqual(len(stuck), 1)
        self.assertEqual(stuck[0]["word"], "paarunga")
        self.assertGreater(stuck[0]["duration"], 3.0)

    def test_faces_outlier_rejection_hair_safe_crop_and_missing_cv2(self) -> None:
        raw = [
            faces.pad_face_box(200, 260, 140, 140, 540, 960),
            faces.pad_face_box(205, 255, 142, 142, 540, 960),
            faces.pad_face_box(198, 262, 138, 138, 540, 960),
            faces.pad_face_box(10, 800, 80, 80, 540, 960),  # outlier far from median
        ]
        agg = faces.aggregate_face_boxes(raw, tolerance=0.2)
        self.assertTrue(agg["ok"])
        self.assertEqual(agg["hits"], 4)
        self.assertEqual(agg["kept_hits"], 3)

        # Hair-safe crop protects headroom above top of face box
        cw, ch, cx, cy = faces.compute_hair_safe_crop_pixels(1080, 1920, scale=1.15, face_box=agg["face_box"])
        self.assertEqual(cw % 2, 0)
        self.assertEqual(ch % 2, 0)
        self.assertGreaterEqual(cx, 0)
        self.assertGreaterEqual(cy, 0)
        face_top_px = agg["face_box"]["y"] * 1920
        self.assertGreaterEqual(face_top_px - cy, ch * faces.HAIR_MIN - 2.0)

        zoom_vf = render.build_static_crop_scale_filter(1.12, 1080, 1920, face_box=agg["face_box"])
        self.assertIn("x=(iw-ow)*", zoom_vf)
        self.assertIn("y=(ih-oh)*", zoom_vf)

        with mock.patch.dict("sys.modules", {"cv2": None}):
            miss = faces.detect_speaker_face("missing.mp4")
        self.assertFalse(miss["ok"])
        self.assertEqual(miss["center"], faces.DEFAULT_FACE_CENTER)

    def test_bgm_sidechain_and_normalize_zero(self) -> None:
        cmd_sc = " ".join(render.build_music_mix_cmd("v.mp4", "b.wav", "out.mp4", music_volume_db=-18.0, use_sidechain=True))
        self.assertIn("sidechaincompress", cmd_sc)
        self.assertIn("amix=inputs=2", cmd_sc)
        self.assertIn("normalize=0", cmd_sc)
        self.assertIn("-ar 48000", cmd_sc)

        cmd_fb = " ".join(render.build_music_mix_cmd("v.mp4", "b.wav", "out.mp4", music_volume_db=-18.0, use_sidechain=False))
        self.assertNotIn("sidechaincompress", cmd_fb)
        self.assertIn("normalize=0", cmd_fb)

        with mock.patch.dict("sys.modules", {"numpy": None}):
            bgm_miss = bgm.generate_bgm_wav("tmp/bgm.wav", duration=4.0, bpm=92.0)
        self.assertFalse(bgm_miss["ok"])

        try:
            import numpy as np  # type: ignore[import-not-found]
        except ImportError:
            return
        a = bgm.synthesize_bgm_samples(duration=4.0, bpm=92.0, seed=7)
        b = bgm.synthesize_bgm_samples(duration=4.0, bpm=92.0, seed=7)
        self.assertEqual(a.shape, (48000 * 4,))
        self.assertTrue(np.allclose(a, b))

    def test_qc_loudnorm_48k_ig_safe_zones_and_check_summary(self) -> None:
        sample_stderr = '''[Parsed_loudnorm_0 @ 0x1]
{
    "input_i" : "-14.12",
    "input_tp" : "-1.85",
    "input_lra" : "8.40",
    "input_thresh" : "-24.50"
}'''
        ln = qc.parse_loudnorm_json(sample_stderr)
        self.assertIsNotNone(ln)
        assert ln is not None
        self.assertAlmostEqual(ln["input_i"], -14.12, places=2)
        self.assertAlmostEqual(ln["input_tp"], -1.85, places=2)

        preflight = qc.evaluate_caption_and_sfx_preflight(
            phrases=[
                {"start": 0.0, "end": 1.2, "text": "Market open"},
                {"start": 1.3, "end": 2.1, "text": "Liquidity sweep"},
            ],
            caption_language="tanglish",
            edit_plan={"zooms": [{"start": 1.2, "end": 3.0}], "sfx_cues": [{"time": 1.25, "type": "whoosh"}]},
        )
        meta = {
            "video_codec": "h264", "audio_codec": "aac", "audio_sample_rate": 48000,
            "width": 1080, "height": 1920, "fps": 30.0, "duration": 10.0, "has_audio": True,
        }
        overall, checks = qc.evaluate_qc_checks(
            "reel_9x16", meta, [], [], {"max_volume": -1.8},
            expected_audio=True, loudnorm_stats=ln, expected_duration=10.1, preflight_checks=preflight,
        )
        self.assertEqual(overall, "PASS")
        self.assertEqual(qc.SAFE_TOP, 270)
        self.assertEqual(qc.GUIDE_Y, 1480)
        self.assertEqual(qc.ICONS_X, 920)
        self.assertEqual(qc.ICONS_Y, 1220)
        summary = qc.format_check_summary([{"checks": checks}])
        self.assertRegex(summary, r"^CHECK \d+ pass, 0 warn, 0 fail$")

        # Fail on 44100 Hz audio & Tamil leak in tanglish mode
        bad_meta = {**meta, "audio_sample_rate": 44100}
        bad_pf = qc.evaluate_caption_and_sfx_preflight(
            phrases=[{"start": 0.0, "end": 0.3, "text": "தமிழ்"}],
            caption_language="tanglish",
        )
        bad_overall, bad_checks = qc.evaluate_qc_checks(
            "reel_9x16", bad_meta, [], [], {"max_volume": -1.5}, preflight_checks=bad_pf
        )
        self.assertEqual(bad_overall, "FAIL")
        self.assertIn("warn", qc.format_check_summary([{"checks": bad_checks}]))

    def test_workflow_phase1_inputs(self) -> None:
        wf = Path(".github/workflows/edit_batch.yml").read_text(encoding="utf-8")
        for flag in ("audio_clean_mode:", "music_bed:", "whisper_chunks:", "--audio-clean-mode", "--music-bed", "--whisper-chunks"):
            self.assertIn(flag, wf)

    def test_music_bed_and_style_normalization(self) -> None:
        import io
        from contextlib import redirect_stderr

        parser = run_batch.build_parser()
        for raw, expected in (
            ("off", "off"),
            ("OFF", "off"),
            ("on", "on"),
            ("ON", "on"),
            ("false", "off"),
            ("FALSE", "off"),
            ("0", "off"),
            ("no", "off"),
            ("", "off"),
            ("true", "on"),
            ("True", "on"),
            ("1", "on"),
            ("yes", "on"),
        ):
            args = parser.parse_args(["--music-bed", raw])
            self.assertEqual(args.music_bed, expected, f"--music-bed {raw!r} -> {args.music_bed!r}")
            self.assertEqual(run_batch.normalize_music_bed(raw), expected)

        for bad in ("maybe", "loud", "2", "disabled"):
            with self.assertRaises(ValueError):
                run_batch.normalize_music_bed(bad)
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
                parser.parse_args(["--music-bed", bad])
            self.assertEqual(ctx.exception.code, 2)

        # --style omits empty choice from usage/help, normalizes "" -> "lesson", keeps omitted as None
        usage = parser.format_usage()
        self.assertIn("{lesson,motivational,emotional,update,conversation}", usage)
        self.assertNotIn("{,lesson", usage)
        self.assertIsNone(parser.parse_args([]).style)
        self.assertEqual(parser.parse_args(["--style", ""]).style, "lesson")
        self.assertEqual(parser.parse_args(["--style", " Motivational "]).style, "motivational")
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
            parser.parse_args(["--style", "bogus"])
        self.assertEqual(ctx.exception.code, 2)

    def test_workflow_inputs_aligned_with_run_batch_parser(self) -> None:
        wf_text = Path(".github/workflows/edit_batch.yml").read_text(encoding="utf-8")
        lines = wf_text.splitlines()
        inputs: dict[str, dict[str, object]] = {}
        in_inputs = False
        current_key: str | None = None
        in_options = False
        yaml11_bools = {"on", "off", "yes", "no", "true", "false", "y", "n"}

        for line in lines:
            if not in_inputs:
                if line.strip() == "inputs:":
                    in_inputs = True
                continue
            if line and not line.startswith(" "):
                break
            if line.startswith("jobs:"):
                break
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            indent = len(line) - len(line.lstrip(" "))
            if indent == 6 and stripped.endswith(":"):
                current_key = stripped[:-1]
                inputs[current_key] = {"options": [], "raw_options": []}
                in_options = False
            elif current_key and indent == 8:
                in_options = False
                if stripped == "options:":
                    in_options = True
                elif ":" in stripped:
                    k, v = stripped.split(":", 1)
                    raw_v = v.strip()
                    clean_v = raw_v[1:-1] if len(raw_v) >= 2 and raw_v[0] == raw_v[-1] and raw_v[0] in {'"', "'"} else raw_v
                    inputs[current_key][k.strip()] = clean_v
            elif current_key and in_options and indent == 10 and stripped.startswith("- "):
                raw_opt = stripped[2:].strip()
                is_quoted = len(raw_opt) >= 2 and raw_opt[0] == raw_opt[-1] and raw_opt[0] in {'"', "'"}
                clean_opt = raw_opt[1:-1] if is_quoted else raw_opt
                inputs[current_key]["options"].append(clean_opt)  # type: ignore[union-attr]
                inputs[current_key]["raw_options"].append((raw_opt, is_quoted, clean_opt))  # type: ignore[union-attr]

        flag_map = {
            "music_bed": "--music-bed",
            "audio_clean_mode": "--audio-clean-mode",
            "style": "--style",
            "formats": "--formats",
            "caption_language": "--caption-language",
        }
        parser = run_batch.build_parser()
        for wf_key, cli_flag in flag_map.items():
            self.assertIn(wf_key, inputs, f"Missing workflow input '{wf_key}'")
            entry = inputs[wf_key]
            default_val = str(entry.get("default", ""))
            options = list(entry.get("options", []))  # type: ignore[arg-type]
            raw_options = list(entry.get("raw_options", []))  # type: ignore[arg-type]
            self.assertTrue(options, f"Expected choice options for '{wf_key}'")
            self.assertIn(default_val, options, f"Default {default_val!r} not in options {options!r} for '{wf_key}'")
            for raw_opt, is_quoted, clean_opt in raw_options:
                if clean_opt.lower() in yaml11_bools:
                    self.assertTrue(
                        is_quoted,
                        f"Workflow option {raw_opt!r} for '{wf_key}' must be quoted to avoid YAML 1.1 bool coercion",
                    )
            parsed_default = parser.parse_args([cli_flag, default_val])
            self.assertEqual(getattr(parsed_default, wf_key), default_val)
            for opt in options:
                parsed_opt = parser.parse_args([cli_flag, str(opt)])
                self.assertEqual(getattr(parsed_opt, wf_key), str(opt))

        self.assertIn("${MUSIC_BED:-off}", wf_text)
        self.assertNotIn("${MUSIC_BED:-false}", wf_text)


if __name__ == "__main__":
    unittest.main()
