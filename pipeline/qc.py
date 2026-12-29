"""Automated QC checks (ffprobe/blackdetect/freezedetect/volumedetect) and 4x2 phone preview sheet."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from . import ingest

EXPECTED_DIMENSIONS: dict[str, tuple[int, int]] = {
    "reel_9x16": (1080, 1920),
    "yt_short": (1080, 1920),
    "yt_talk": (1920, 1080),
}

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


def build_freezedetect_cmd(video_path: str | Path, noise: float = 0.003, min_duration: float = 2.0) -> list[str]:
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


def evaluate_qc_checks(
    format_name: str,
    probe_meta: dict[str, Any] | None,
    blacks: list[dict[str, float]],
    freezes: list[dict[str, float]],
    vol_stats: dict[str, Any],
    expected_audio: bool = True,
) -> tuple[str, list[dict[str, str]]]:
    """Evaluate PASS/FAIL checks for one rendered MP4."""
    checks: list[dict[str, str]] = []
    if not probe_meta:
        checks.append({"check": "probe", "status": "FAIL", "detail": "Missing ffprobe metadata"})
        return "FAIL", checks

    vcodec = str(probe_meta.get("video_codec") or "").lower()
    checks.append(
        {
            "check": "video_codec",
            "status": "PASS" if vcodec == "h264" else "FAIL",
            "detail": vcodec or "unknown",
        }
    )

    exp_w, exp_h = EXPECTED_DIMENSIONS.get(format_name, (0, 0))
    width = int(probe_meta.get("width") or 0)
    height = int(probe_meta.get("height") or 0)
    res_ok = (width == exp_w and height == exp_h) if exp_w else (width > 0 and height > 0)
    checks.append(
        {
            "check": "resolution_aspect",
            "status": "PASS" if res_ok else "FAIL",
            "detail": f"{width}x{height} (expected {exp_w}x{exp_h})",
        }
    )

    duration = float(probe_meta.get("duration") or 0.0)
    checks.append(
        {
            "check": "duration",
            "status": "PASS" if duration > 0.1 else "FAIL",
            "detail": f"{duration:.2f}s",
        }
    )

    has_audio = bool(probe_meta.get("has_audio"))
    acodec = str(probe_meta.get("audio_codec") or "").lower()
    if expected_audio:
        audio_ok = has_audio and acodec == "aac"
        checks.append(
            {
                "check": "audio_codec",
                "status": "PASS" if audio_ok else "FAIL",
                "detail": f"{acodec or 'none'} (present={has_audio})",
            }
        )
        max_vol = vol_stats.get("max_volume")
        if max_vol is None:
            checks.append({"check": "audio_peak", "status": "FAIL", "detail": "No volume stats"})
        elif max_vol <= -60.0:
            checks.append({"check": "audio_peak", "status": "FAIL", "detail": f"{max_vol:.1f} dB (near-silent)"})
        else:
            checks.append({"check": "audio_peak", "status": "PASS", "detail": f"{max_vol:.1f} dB"})
    else:
        checks.append({"check": "audio_codec", "status": "PASS", "detail": "not expected"})

    checks.append(
        {
            "check": "blackdetect",
            "status": "PASS" if not blacks else "FAIL",
            "detail": f"{len(blacks)} events",
        }
    )
    checks.append(
        {
            "check": "freezedetect",
            "status": "PASS" if not freezes else "FAIL",
            "detail": f"{len(freezes)} events",
        }
    )

    overall = "PASS" if all(c["status"] == "PASS" for c in checks) else "FAIL"
    return overall, checks


def run_qc_and_preview(
    video_path: str | Path,
    format_name: str,
    preview_png: str | Path,
    expected_audio: bool = True,
) -> dict[str, Any]:
    """Run automated QC checks and generate a 4x2 PNG contact sheet for a rendered MP4."""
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
    )
    return {
        "format": format_name,
        "overall": overall,
        "checks": checks,
        "probe": probe_meta,
        "blacks": blacks,
        "freezes": freezes,
        "vol_stats": vol_stats,
        "preview_path": preview_out_str,
        "blocked": blocked,
    }


def format_qc_markdown_table(qc_results: list[dict[str, Any]]) -> list[str]:
    """Render a compact Markdown PASS/FAIL QC table for out/<episode_id>_REPORT.md."""
    if not qc_results:
        return ["- None."]
    lines = [
        "| Format | Overall | Video/Res | Audio | Black | Freeze | Peak dB | Preview Sheet |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in qc_results:
        probe = item.get("probe") or {}
        vid_info = f"{probe.get('video_codec', '?')} {probe.get('width', 0)}x{probe.get('height', 0)}"
        aud_info = str(probe.get("audio_codec") or "none")
        peak = (item.get("vol_stats") or {}).get("max_volume")
        peak_str = f"{peak:.1f}" if peak is not None else "n/a"
        prev = f"`{item['preview_path']}`" if item.get("preview_path") else "n/a"
        lines.append(
            f"| `{item['format']}` | **{item['overall']}** | {vid_info} | {aud_info} | "
            f"{len(item.get('blacks') or [])} | {len(item.get('freezes') or [])} | {peak_str} | {prev} |"
        )
    failed_details = []
    for item in qc_results:
        for chk in item.get("checks") or []:
            if chk["status"] == "FAIL":
                failed_details.append(f"- `{item['format']}` **{chk['check']}**: FAIL ({chk['detail']})")
    if failed_details:
        lines.append("")
        lines.extend(failed_details)
    return lines
