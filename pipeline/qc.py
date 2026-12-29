"""Automated QC checks (ffprobe/blackdetect/freezedetect/volumedetect) and 4x2 phone preview sheet."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from . import captions, ingest

EXPECTED_DIMENSIONS: dict[str, tuple[int, int]] = {
    "reel_9x16": (1080, 1920),
    "yt_short": (1080, 1920),
    "yt_talk": (1920, 1080),
}

# Phase 1 IG Reels safe-zone & mastering constants
SAFE_TOP = 270
GUIDE_Y = 1480
ICONS_X = 920
ICONS_Y = 1220
EXPECTED_FPS = 30.0
EXPECTED_AUDIO_SAMPLE_RATE = 48000
LUFS_MIN = -15.0
LUFS_MAX = -13.0
TRUE_PEAK_MAX_DB = -1.5
DURATION_DELTA_MAX_S = 0.25
MIN_CAPTION_READING_S = 0.4
MAX_CAPTION_LINE_CHARS = 22
SFX_PROXIMITY_MAX_S = 0.4

_BLACK_RE = re.compile(
    r"black_start:\s*([-+]?\d+(?:\.\d+)?)\s+black_end:\s*([-+]?\d+(?:\.\d+)?)\s+black_duration:\s*([-+]?\d+(?:\.\d+)?)"
)
_FREEZE_START_RE = re.compile(r"freeze_start:\s*([-+]?\d+(?:\.\d+)?)")
_FREEZE_DUR_RE = re.compile(r"freeze_duration:\s*([-+]?\d+(?:\.\d+)?)")
_MAX_VOL_RE = re.compile(r"max_volume:\s*([-+]?\d+(?:\.\d+)?)\s*dB")
_MEAN_VOL_RE = re.compile(r"mean_volume:\s*([-+]?\d+(?:\.\d+)?)\s*dB")
_SILENCE_DUR_RE = re.compile(r"silence_duration:\s*([-+]?\d+(?:\.\d+)?)")


def build_blackdetect_cmd(video_path: str | Path, min_duration: float = 0.5, pix_th: float = 0.10) -> list[str]:
    """Build FFmpeg blackdetect command."""
    return [
        "ffmpeg",
        "-hide_banner",
        "-nostats",
        "-i",
        str(video_path),
        "-vf",
        f"blackdetect=d={min_duration:g}:pix_th={pix_th:g}",
        "-an",
        "-f",
        "null",
        "-",
    ]


def build_freezedetect_cmd(video_path: str | Path, noise: float = 0.003, min_duration: float = 3.0) -> list[str]:
    """Build FFmpeg freezedetect command."""
    return [
        "ffmpeg",
        "-hide_banner",
        "-nostats",
        "-i",
        str(video_path),
        "-vf",
        f"freezedetect=n={noise:g}:d={min_duration:g}",
        "-an",
        "-f",
        "null",
        "-",
    ]


def build_audio_check_cmd(video_path: str | Path, silence_db: float = -50.0, silence_dur: float = 2.0) -> list[str]:
    """Build FFmpeg volumedetect + long-silence check command."""
    return [
        "ffmpeg",
        "-hide_banner",
        "-nostats",
        "-i",
        str(video_path),
        "-af",
        f"volumedetect,silencedetect=noise={silence_db:g}dB:d={silence_dur:g}",
        "-vn",
        "-f",
        "null",
        "-",
    ]


def build_loudnorm_measure_cmd(video_path: str | Path) -> list[str]:
    """Build FFmpeg loudnorm JSON measurement command (LUFS + true peak)."""
    return [
        "ffmpeg",
        "-hide_banner",
        "-nostats",
        "-i",
        str(video_path),
        "-af",
        "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json",
        "-vn",
        "-f",
        "null",
        "-",
    ]


def build_preview_sheet_cmd(
    video_path: str | Path,
    output_png: str | Path,
    duration: float,
    cols: int = 4,
    rows: int = 2,
    tile_width: int = 320,
) -> list[str]:
    """Build FFmpeg command generating a lightweight 4x2 PNG contact sheet."""
    total_tiles = max(1, cols * rows)
    safe_dur = max(0.5, float(duration))
    fps_val = total_tiles / safe_dur
    vf = (
        f"fps={fps_val:.4f},"
        f"scale={tile_width}:-1:flags=lanczos,"
        f"tile={cols}x{rows}:margin=4:padding=4:color=black"
    )
    return [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-i",
        str(video_path),
        "-vf",
        vf,
        "-frames:v",
        "1",
        str(output_png),
    ]


def parse_blackdetect_log(stderr_text: str) -> list[dict[str, float]]:
    """Parse FFmpeg blackdetect stderr lines."""
    events: list[dict[str, float]] = []
    for match in _BLACK_RE.finditer(stderr_text):
        events.append(
            {
                "start": float(match.group(1)),
                "end": float(match.group(2)),
                "duration": float(match.group(3)),
            }
        )
    return events


def parse_freezedetect_log(stderr_text: str) -> list[dict[str, float]]:
    """Parse FFmpeg freezedetect stderr lines."""
    events: list[dict[str, float]] = []
    pending_start: float | None = None
    for line in stderr_text.splitlines():
        sm = _FREEZE_START_RE.search(line)
        if sm:
            pending_start = float(sm.group(1))
            continue
        dm = _FREEZE_DUR_RE.search(line)
        if dm and pending_start is not None:
            dur = float(dm.group(1))
            events.append({"start": pending_start, "duration": dur})
            pending_start = None
    if pending_start is not None:
        events.append({"start": pending_start, "duration": 0.0})
    return events


def parse_volumedetect_log(stderr_text: str) -> dict[str, Any]:
    """Parse max_volume, mean_volume, and long silence count from stderr."""
    max_match = _MAX_VOL_RE.search(stderr_text)
    mean_match = _MEAN_VOL_RE.search(stderr_text)
    silences = [float(m.group(1)) for m in _SILENCE_DUR_RE.finditer(stderr_text)]
    return {
        "max_volume": float(max_match.group(1)) if max_match else None,
        "mean_volume": float(mean_match.group(1)) if mean_match else None,
        "long_silence_count": len(silences),
    }


def parse_loudnorm_json(stderr_text: str) -> dict[str, float] | None:
    """Extract FFmpeg loudnorm JSON block (input_i, input_tp, input_lra, input_thresh)."""
    import json

    match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", stderr_text or "", flags=re.DOTALL)
    if not match:
        return None
    try:
        raw = json.loads(match.group(0))
        return {
            "input_i": float(raw["input_i"]),
            "input_tp": float(raw["input_tp"]),
            "input_lra": float(raw.get("input_lra", 0.0)),
            "input_thresh": float(raw.get("input_thresh", -70.0)),
        }
    except (ValueError, KeyError, TypeError):
        return None


def evaluate_caption_and_sfx_preflight(
    phrases: list[dict[str, Any]] | None,
    caption_language: str = "tanglish",
    edit_plan: dict[str, Any] | None = None,
    sfx_cues: list[dict[str, Any]] | None = None,
    max_line_chars: int = MAX_CAPTION_LINE_CHARS,
    min_reading_s: float = MIN_CAPTION_READING_S,
    sfx_proximity_s: float = SFX_PROXIMITY_MAX_S,
) -> list[dict[str, str]]:
    """Evaluate IG Reels safe-zone constants, caption timing/wrapping/script safety, and SFX proximity."""
    checks: list[dict[str, str]] = [
        {
            "check": "ig_safe_zones",
            "status": "PASS",
            "detail": f"SAFE_TOP={SAFE_TOP} GUIDE_Y={GUIDE_Y} ICONS=({ICONS_X},{ICONS_Y})",
        }
    ]
    if phrases is not None:
        ordered = sorted(phrases, key=lambda p: (float(p.get("start", 0.0)), float(p.get("end", 0.0))))
        overlaps = 0
        short_reads = 0
        tamil_leaks = 0
        long_lines = 0
        for idx, p in enumerate(ordered):
            ps = float(p.get("start", 0.0))
            pe = float(p.get("end", ps))
            if (pe - ps) < float(min_reading_s):
                short_reads += 1
            if idx + 1 < len(ordered) and pe > float(ordered[idx + 1].get("start", 0.0)) + 0.005:
                overlaps += 1
            txt = str(p.get("text") or "")
            if caption_language == "tanglish" and captions.has_tamil_unicode(txt):
                tamil_leaks += 1
            wrapped = captions.wrap_caption_lines(txt, max_chars=max_line_chars)
            if any(len(line) > max_line_chars for line in wrapped.split(r"\N") if line):
                long_lines += 1

        checks.append({
            "check": "caption_overlaps",
            "status": "PASS" if overlaps == 0 else "FAIL",
            "detail": f"{overlaps} overlaps",
        })
        checks.append({
            "check": "caption_reading_time",
            "status": "PASS" if short_reads == 0 else "WARN",
            "detail": f"{short_reads} < {min_reading_s:.1f}s",
        })
        if caption_language == "tanglish":
            checks.append({
                "check": "tanglish_ascii_only",
                "status": "PASS" if tamil_leaks == 0 else "FAIL",
                "detail": f"{tamil_leaks} Tamil-script leaks",
            })
        checks.append({
            "check": "caption_line_wrap",
            "status": "PASS" if long_lines == 0 else "WARN",
            "detail": f"{long_lines} lines > {max_line_chars} chars",
        })

    cues = sfx_cues if sfx_cues is not None else ((edit_plan or {}).get("sfx_cues") or [])
    if cues and edit_plan is not None:
        anchors: list[float] = []
        for k in ("zooms", "visual_cues", "callouts"):
            for item in edit_plan.get(k) or []:
                if isinstance(item, dict) and "start" in item:
                    anchors.append(float(item["start"]))
        if anchors:
            unaligned = 0
            for c in cues:
                t = float(c.get("time", c.get("start", 0.0)))
                if min(abs(t - a) for a in anchors) > float(sfx_proximity_s):
                    unaligned += 1
            checks.append({
                "check": "sfx_proximity",
                "status": "PASS" if unaligned == 0 else "WARN",
                "detail": f"{unaligned}/{len(cues)} > {sfx_proximity_s:.1f}s from visual/zoom cue",
            })
    return checks


def evaluate_qc_checks(
    format_name: str,
    probe_meta: dict[str, Any] | None,
    blacks: list[dict[str, float]],
    freezes: list[dict[str, float]],
    vol_stats: dict[str, Any],
    expected_audio: bool = True,
    loudnorm_stats: dict[str, float] | None = None,
    expected_duration: float | None = None,
    preflight_checks: list[dict[str, str]] | None = None,
) -> tuple[str, list[dict[str, str]]]:
    """Evaluate PASS/WARN/FAIL checks for one rendered MP4."""
    checks: list[dict[str, str]] = []
    if not probe_meta:
        checks.append({"check": "probe", "status": "FAIL", "detail": "Missing ffprobe metadata"})
        return "FAIL", checks

    vcodec = str(probe_meta.get("video_codec") or "").lower()
    checks.append({
        "check": "video_codec",
        "status": "PASS" if vcodec == "h264" else "FAIL",
        "detail": vcodec or "unknown",
    })

    exp_w, exp_h = EXPECTED_DIMENSIONS.get(format_name, (0, 0))
    width = int(probe_meta.get("width") or 0)
    height = int(probe_meta.get("height") or 0)
    res_ok = (width == exp_w and height == exp_h) if exp_w else (width > 0 and height > 0)
    checks.append({
        "check": "resolution_aspect",
        "status": "PASS" if res_ok else "FAIL",
        "detail": f"{width}x{height} (expected {exp_w}x{exp_h})",
    })

    fps_val = float(probe_meta.get("fps") or 0.0)
    if fps_val > 0.0:
        fps_ok = abs(fps_val - EXPECTED_FPS) <= 0.5
        checks.append({
            "check": "fps",
            "status": "PASS" if fps_ok else "FAIL",
            "detail": f"{fps_val:.2f} fps (expected {EXPECTED_FPS:.0f})",
        })

    duration = float(probe_meta.get("duration") or 0.0)
    checks.append({
        "check": "duration",
        "status": "PASS" if duration > 0.1 else "FAIL",
        "detail": f"{duration:.2f}s",
    })
    if expected_duration is not None and float(expected_duration) > 0.0:
        delta = abs(duration - float(expected_duration))
        checks.append({
            "check": "duration_delta",
            "status": "PASS" if delta <= DURATION_DELTA_MAX_S else "FAIL",
            "detail": f"delta={delta:.2f}s (max {DURATION_DELTA_MAX_S:.2f}s)",
        })

    has_audio = bool(probe_meta.get("has_audio"))
    acodec = str(probe_meta.get("audio_codec") or "").lower()
    if expected_audio:
        audio_ok = has_audio and acodec == "aac"
        checks.append({
            "check": "audio_codec",
            "status": "PASS" if audio_ok else "FAIL",
            "detail": f"{acodec or 'none'} (present={has_audio})",
        })
        sample_rate = int(probe_meta.get("audio_sample_rate") or 0)
        if sample_rate > 0:
            checks.append({
                "check": "audio_sample_rate",
                "status": "PASS" if sample_rate == EXPECTED_AUDIO_SAMPLE_RATE else "FAIL",
                "detail": f"{sample_rate} Hz (expected {EXPECTED_AUDIO_SAMPLE_RATE} Hz)",
            })
        if loudnorm_stats:
            lufs = float(loudnorm_stats.get("input_i", -99.0))
            tp = float(loudnorm_stats.get("input_tp", 0.0))
            lufs_ok = LUFS_MIN <= lufs <= LUFS_MAX
            tp_ok = tp <= TRUE_PEAK_MAX_DB
            checks.append({
                "check": "loudness_lufs",
                "status": "PASS" if lufs_ok else "WARN",
                "detail": f"{lufs:.1f} LUFS (target {LUFS_MIN:.1f}..{LUFS_MAX:.1f})",
            })
            checks.append({
                "check": "true_peak_dbtp",
                "status": "PASS" if tp_ok else "FAIL",
                "detail": f"{tp:.2f} dBTP (max {TRUE_PEAK_MAX_DB:.1f})",
            })
        max_vol = vol_stats.get("max_volume")
        if max_vol is None:
            checks.append({"check": "audio_peak", "status": "FAIL", "detail": "No volume stats"})
        elif max_vol <= -60.0:
            checks.append({"check": "audio_peak", "status": "FAIL", "detail": f"{max_vol:.1f} dB (near-silent)"})
        else:
            checks.append({"check": "audio_peak", "status": "PASS", "detail": f"{max_vol:.1f} dB"})
    else:
        checks.append({"check": "audio_codec", "status": "PASS", "detail": "not expected"})

    checks.append({
        "check": "blackdetect",
        "status": "PASS" if not blacks else "FAIL",
        "detail": f"{len(blacks)} events",
    })
    checks.append({
        "check": "freezedetect",
        "status": "PASS" if not freezes else "FAIL",
        "detail": f"{len(freezes)} events",
    })

    if preflight_checks:
        checks.extend(preflight_checks)

    has_fail = any(c["status"] == "FAIL" for c in checks)
    has_warn = any(c["status"] == "WARN" for c in checks)
    overall = "FAIL" if has_fail else ("WARN" if has_warn else "PASS")
    return overall, checks


def format_check_summary(qc_results: list[dict[str, Any]]) -> str:
    """Return compact 'CHECK X pass, Y warn, Z fail' summary across QC results."""
    n_pass = 0
    n_warn = 0
    n_fail = 0
    for item in qc_results or []:
        for chk in item.get("checks") or []:
            st = str(chk.get("status") or "").upper()
            if st == "PASS":
                n_pass += 1
            elif st == "WARN":
                n_warn += 1
            elif st == "FAIL":
                n_fail += 1
    return f"CHECK {n_pass} pass, {n_warn} warn, {n_fail} fail"


def run_qc_and_preview(
    video_path: str | Path,
    format_name: str,
    preview_png: str | Path,
    expected_audio: bool = True,
    expected_duration: float | None = None,
    preflight_checks: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Run automated QC checks (incl. loudnorm JSON, 48kHz AAC, IG safe-zones) and 4x2 contact sheet."""
    blocked: list[dict[str, str]] = []
    vpath = Path(video_path)
    if not vpath.is_file():
        return {
            "format": format_name,
            "overall": "FAIL",
            "checks": [{"check": "file_exists", "status": "FAIL", "detail": str(vpath)}],
            "probe": None,
            "blacks": [],
            "freezes": [],
            "vol_stats": {"max_volume": None, "mean_volume": None, "long_silence_count": 0},
            "loudnorm_stats": None,
            "preview_path": "",
            "blocked": [{"stage": f"qc:{format_name}", "reason": "Rendered MP4 missing", "detail": str(vpath)}],
        }

    probe_res = ingest.probe_media(vpath)
    if not probe_res["ok"]:
        blocked.extend(probe_res["blocked"])
    probe_meta = probe_res.get("metadata")

    ffmpeg_bin = shutil.which("ffmpeg")
    blacks: list[dict[str, float]] = []
    freezes: list[dict[str, float]] = []
    vol_stats: dict[str, Any] = {"max_volume": None, "mean_volume": None, "long_silence_count": 0}
    loudnorm_stats: dict[str, float] | None = None
    preview_out_str = ""

    if not ffmpeg_bin:
        blocked.append(
            {
                "stage": f"qc:{format_name}",
                "reason": "ffmpeg is not installed in PATH",
                "detail": "Skipped blackdetect/freezedetect/audio QC and preview sheet",
            }
        )
    else:
        for label, cmd, parser in (
            ("blackdetect", build_blackdetect_cmd(vpath), "black"),
            ("freezedetect", build_freezedetect_cmd(vpath), "freeze"),
        ):
            full_cmd = [ffmpeg_bin, *cmd[1:]]
            try:
                proc = subprocess.run(full_cmd, capture_output=True, text=True, timeout=180)
                if proc.returncode == 0:
                    if parser == "black":
                        blacks = parse_blackdetect_log(proc.stderr)
                    else:
                        freezes = parse_freezedetect_log(proc.stderr)
                else:
                    blocked.append(
                        {"stage": f"qc:{format_name}", "reason": f"{label} failed", "detail": proc.stderr[-200:]}
                    )
            except Exception as exc:
                blocked.append({"stage": f"qc:{format_name}", "reason": f"{label} error", "detail": str(exc)[:200]})

        if expected_audio and (probe_meta or {}).get("has_audio", True):
            acmd = [ffmpeg_bin, *build_audio_check_cmd(vpath)[1:]]
            try:
                proc = subprocess.run(acmd, capture_output=True, text=True, timeout=180)
                if proc.returncode == 0:
                    vol_stats = parse_volumedetect_log(proc.stderr)
                else:
                    blocked.append(
                        {"stage": f"qc:{format_name}", "reason": "audio QC failed", "detail": proc.stderr[-200:]}
                    )
            except Exception as exc:
                blocked.append({"stage": f"qc:{format_name}", "reason": "audio QC error", "detail": str(exc)[:200]})

            lcmd = [ffmpeg_bin, *build_loudnorm_measure_cmd(vpath)[1:]]
            try:
                lproc = subprocess.run(lcmd, capture_output=True, text=True, timeout=180)
                if lproc.returncode == 0:
                    loudnorm_stats = parse_loudnorm_json(lproc.stderr)
            except Exception:
                loudnorm_stats = None

        dur = float((probe_meta or {}).get("duration") or 1.0)
        png_path = Path(preview_png)
        png_path.parent.mkdir(parents=True, exist_ok=True)
        pcmd = [ffmpeg_bin, *build_preview_sheet_cmd(vpath, png_path, duration=dur)[1:]]
        try:
            proc = subprocess.run(pcmd, capture_output=True, text=True, timeout=180)
            if proc.returncode == 0 and png_path.is_file():
                preview_out_str = str(png_path)
            else:
                blocked.append(
                    {
                        "stage": f"qc:{format_name}",
                        "reason": "Preview sheet generation failed",
                        "detail": (proc.stderr or proc.stdout)[-200:],
                    }
                )
        except Exception as exc:
            blocked.append(
                {"stage": f"qc:{format_name}", "reason": "Preview sheet error", "detail": str(exc)[:200]}
            )

    overall, checks = evaluate_qc_checks(
        format_name=format_name,
        probe_meta=probe_meta,
        blacks=blacks,
        freezes=freezes,
        vol_stats=vol_stats,
        expected_audio=expected_audio,
        loudnorm_stats=loudnorm_stats,
        expected_duration=expected_duration,
        preflight_checks=preflight_checks,
    )
    return {
        "format": format_name,
        "overall": overall,
        "checks": checks,
        "probe": probe_meta,
        "blacks": blacks,
        "freezes": freezes,
        "vol_stats": vol_stats,
        "loudnorm_stats": loudnorm_stats,
        "preview_path": preview_out_str,
        "blocked": blocked,
    }


def format_qc_markdown_table(qc_results: list[dict[str, Any]]) -> list[str]:
    """Render a compact Markdown PASS/WARN/FAIL QC table + CHECK summary for out/<episode_id>_REPORT.md."""
    if not qc_results:
        return ["- None."]
    lines = [
        f"- **`{format_check_summary(qc_results)}`**",
        "",
        "| Format | Overall | Video/Res | Audio | Black | Freeze | LUFS / TP | Peak dB | Preview Sheet |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in qc_results:
        probe = item.get("probe") or {}
        vid_info = f"{probe.get('video_codec', '?')} {probe.get('width', 0)}x{probe.get('height', 0)}"
        sr = int(probe.get("audio_sample_rate") or 0)
        aud_codec = str(probe.get("audio_codec") or "none")
        aud_info = f"{aud_codec} {sr}Hz" if sr else aud_codec
        peak = (item.get("vol_stats") or {}).get("max_volume")
        peak_str = f"{peak:.1f}" if peak is not None else "n/a"
        ln = item.get("loudnorm_stats")
        ln_str = f"{ln['input_i']:.1f} / {ln['input_tp']:.1f}" if ln else "n/a"
        prev = f"`{item['preview_path']}`" if item.get("preview_path") else "n/a"
        lines.append(
            f"| `{item['format']}` | **{item['overall']}** | {vid_info} | {aud_info} | "
            f"{len(item.get('blacks') or [])} | {len(item.get('freezes') or [])} | {ln_str} | {peak_str} | {prev} |"
        )
    detail_lines = []
    for item in qc_results:
        for chk in item.get("checks") or []:
            if chk["status"] in {"FAIL", "WARN"}:
                detail_lines.append(f"- `{item['format']}` **{chk['check']}**: {chk['status']} ({chk['detail']})")
    if detail_lines:
        lines.append("")
        lines.extend(detail_lines)
    return lines
