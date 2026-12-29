"""Unit tests for the ₹0 / $0 cloud-only trading video-editing pipeline."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from pipeline import ingest, render, silence_cut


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
        self.assertIn("h-th-240", vfilter)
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


if __name__ == "__main__":
    unittest.main()
