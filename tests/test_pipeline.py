"""Unit tests for the ₹0 / $0 cloud-only trading & podcast video-editing pipeline."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import run_batch
from pipeline import broll, captions, ingest, qc, render, silence_cut, styles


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
        self.assertIn("highpass=f=80,loudnorm=I=-14:TP=-1.5:LRA=11", joined)
        self.assertIn("-c:a aac -b:a 192k", joined)
        self.assertIn("-c:v libx264 -preset veryfast -crf 22 -pix_fmt yuv420p -movflags +faststart", joined)

        concat_cmd = render.build_concat_cmd("tmp/segments/yt_talk/concat_list.txt", "out/ep/out.mp4")
        self.assertIn("-f", concat_cmd)
        self.assertIn("concat", concat_cmd)
        self.assertIn("+faststart", concat_cmd)

    def test_podcast_mode_audio_and_blank_disclaimer(self) -> None:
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
        self.assertIn(
            "highpass=f=80,afftdn=nf=-25,acompressor=threshold=-18dB:ratio=3:attack=10:release=120,loudnorm=I=-16:TP=-1.5:LRA=11",
            joined,
        )

    def test_post_overlay_cmd_with_broll_and_ass(self) -> None:
        cmd = render.build_post_overlay_cmd(
            base_video_path="tmp/base.mp4",
            output_path="out/ep/final.mp4",
            format_name="reel_9x16",
            broll_overlays=[{"path": "tmp/broll.mp4", "start": 1.0, "duration": 2.0}],
            ass_path="out/ep/ep_short_form.ass",
            disclaimer="Educational commentary only. Not financial advice.",
            font_path="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        )
        joined = " ".join(cmd)
        self.assertIn("-filter_complex", joined)
        self.assertIn("between(t,1.000,3.000)", joined)
        self.assertIn("ass='out/ep/ep_short_form.ass'", joined)
        self.assertIn("drawtext=", joined)
        self.assertIn("-c:a copy", joined)


class TestCaptions(unittest.TestCase):
    def test_glossary_prompt_loads_trading_terms(self) -> None:
        prompt = captions.load_glossary_prompt("config/trading_glossary.txt")
        for term in ("XAUUSD", "ICT", "SMC", "FVG", "Order Block", "Liquidity Sweep", "SL", "TP", "R:R", "Breakeven"):
            self.assertIn(term, prompt)

    def test_phrase_chunking_and_srt_ass_safe_zones(self) -> None:
        segments = [
            {
                "start": 0.0,
                "end": 3.0,
                "text": "Watch the XAUUSD FVG liquidity sweep before SL",
                "words": [
                    {"word": "Watch", "start": 0.0, "end": 0.3},
                    {"word": "the", "start": 0.3, "end": 0.5},
                    {"word": "XAUUSD", "start": 0.5, "end": 0.9},
                    {"word": "FVG", "start": 0.9, "end": 1.3},
                    {"word": "liquidity", "start": 1.3, "end": 1.8},
                    {"word": "sweep", "start": 1.8, "end": 2.2},
                    {"word": "before", "start": 2.2, "end": 2.6},
                    {"word": "SL", "start": 2.6, "end": 3.0},
                ],
            }
        ]
        phrases = captions.group_segments_into_phrases(segments, max_words=4)
        self.assertGreaterEqual(len(phrases), 2)
        for p in phrases:
            self.assertLessEqual(len(p["text"].split()), 5)

        srt = captions.phrases_to_srt(phrases)
        self.assertIn("00:00:00,000 -->", srt)
        self.assertIn("XAUUSD", srt)

        # Force tiny margins and confirm safe-zone clamping enforces bottom>=280, top>=180, sides>=70
        ass = captions.phrases_to_ass(
            phrases,
            margin_left=10,
            margin_right=20,
            margin_top=50,
            margin_bottom=100,
        )
        self.assertIn("PlayResX: 1080", ass)
        self.assertIn("PlayResY: 1920", ass)
        self.assertIn("SafeZone Top>=180 Bottom>=280 Left>=70 Right>=70", ass)
        self.assertIn(",70,70,280,1", ass)
        self.assertIn("Dialogue: 0,0:00:00.00,", ass)
        self.assertIn(r"\c&H0000E5FF&", ass)

    def test_missing_faster_whisper_returns_blocked(self) -> None:
        with mock.patch.dict("sys.modules", {"faster_whisper": None}):
            res = captions.generate_captions("tmp/missing.mp4", "out/ep", "ep_short_form")
        self.assertFalse(res["ok"])
        self.assertEqual(res["blocked"][0]["stage"], "captions")


class TestBroll(unittest.TestCase):
    def test_24h_disk_cache(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cpath = Path(td) / "item.json"
            broll.save_cached_json(cpath, {"hits": [1, 2]})
            self.assertEqual(broll.get_cached_json(cpath, ttl_seconds=60), {"hits": [1, 2]})
            # Expire via synthetic future timestamp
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

    def test_broll_fallback_chain_local_to_slate(self) -> None:
        cue = {"start": 1.0, "duration": 3.0, "query": "gold chart"}
        with tempfile.TemporaryDirectory() as td:
            inbox_dir = Path(td) / "inbox"
            inbox_dir.mkdir()
            local_clip = inbox_dir / "broll_gold_chart.mp4"
            local_clip.write_bytes(b"fake-video")

            # (a) local file wins
            res_local = broll.resolve_cue(cue, inbox_dir=inbox_dir, work_dir=Path(td) / "w", env={})
            self.assertEqual(res_local["source_type"], "local")
            self.assertEqual(res_local["status"], "resolved")

            # (b)->(c)->(d)->(e) fallback order when no local file exists
            empty_inbox = Path(td) / "empty_inbox"
            empty_inbox.mkdir()
            with mock.patch.object(broll, "fetch_pixabay_broll", return_value=None) as m_pix, \
                 mock.patch.object(broll, "fetch_coverr_broll", return_value=None) as m_cov, \
                 mock.patch.object(broll, "fetch_cloudflare_flux_still", return_value=None) as m_cf, \
                 mock.patch.object(broll, "_run_ffmpeg_cmd", return_value=(True, "")) as m_ff:
                res_slate = broll.resolve_cue(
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
            m_ff.assert_called_once()
            self.assertEqual(res_slate["source_type"], "slate_card")
            self.assertEqual(res_slate["status"], "resolved")

    def test_ken_burns_and_slate_card_cmds(self) -> None:
        kb = " ".join(broll.build_ken_burns_cmd("still.png", "out.mp4", duration=3.0, width=1080, height=1920))
        self.assertIn("zoompan=", kb)
        self.assertIn("1080x1920", kb)

        slate = " ".join(
            broll.build_slate_card_cmd("slate.mp4", "Chart Setup", duration=3.0, width=1080, height=1920, font_path="/tmp/f.ttf")
        )
        self.assertIn("color=c=0x0f172a:s=1080x1920", slate)
        self.assertIn("drawtext=", slate)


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


class TestStylesAndMusic(unittest.TestCase):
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

        # Disclaimer rule: only lesson defaults to True
        self.assertTrue(styles.get_style("lesson")["show_disclaimer"])
        for other in ("motivational", "emotional", "update", "conversation"):
            self.assertFalse(styles.get_style(other)["show_disclaimer"])

        # Color grades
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


if __name__ == "__main__":
    unittest.main()
