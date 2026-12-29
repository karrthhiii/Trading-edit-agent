"""Pure-Python FFmpeg command builders and low-memory segment+concat renderer."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

DEFAULT_DISCLAIMER = "Educational commentary only. Not financial advice."
AUDIO_FILTER = "highpass=f=80,loudnorm=I=-14:TP=-1.5:LRA=11"

FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
)

FORMAT_DIMENSIONS: dict[str, tuple[int, int]] = {
    "reel_9x16": (1080, 1920),
    "yt_short": (1080, 1920),
    "yt_talk": (1920, 1080),
}


def find_system_font(candidates: tuple[str, ...] = FONT_CANDIDATES) -> str | None:
    """Return the first available system TTF font path, or None if absent."""
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return None


def escape_drawtext(text: str) -> str:
    """Escape special characters for FFmpeg drawtext filter."""
    escaped = text.replace("\\", "\\\\")
    escaped = escaped.replace(":", "\\:")
    escaped = escaped.replace("'", "\\'")
    escaped = escaped.replace("%", "\\%")
    return escaped


def build_video_filter(
    format_name: str,
    chart_crop: str = "blur_bg_pad",
    disclaimer: str = DEFAULT_DISCLAIMER,
    font_path: str | None = None,
) -> tuple[str, list[str]]:
    """Build FFmpeg video filtergraph string for the target format and chart crop mode.

    Returns (filtergraph_str, warnings). Never crashes if font_path is absent.
    """
    if format_name not in FORMAT_DIMENSIONS:
        raise ValueError(f"Unsupported format '{format_name}'. Expected one of {sorted(FORMAT_DIMENSIONS)}")

    width, height = FORMAT_DIMENSIONS[format_name]
    warnings: list[str] = []

    if format_name in {"reel_9x16", "yt_short"}:
        if chart_crop == "blur_bg_pad":
            base_filter = (
                f"split=2[bg][fg];"
                f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},boxblur=20:10[bg_blur];"
                f"[fg]scale={width}:{height}:force_original_aspect_ratio=decrease[fg_fit];"
                f"[bg_blur][fg_fit]overlay=(W-w)/2:(H-h)/2[vbase]"
            )
            in_label = "[vbase]"
        elif chart_crop == "full_frame":
            base_filter = (
                f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height}"
            )
            in_label = ""
        else:
            warnings.append(f"Unknown chart_crop '{chart_crop}'; falling back to 'blur_bg_pad'")
            return build_video_filter(
                format_name=format_name,
                chart_crop="blur_bg_pad",
                disclaimer=disclaimer,
                font_path=font_path,
            )
        safe_y = "h-th-240"
        font_size = 28
    else:
        # yt_talk (16:9)
        base_filter = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black"
        )
        in_label = ""
        safe_y = "h-th-60"
        font_size = 24

    if disclaimer and disclaimer.strip():
        if font_path:
            text_escaped = escape_drawtext(disclaimer.strip())
            font_escaped = escape_drawtext(font_path)
            drawtext = (
                f"drawtext=fontfile='{font_escaped}':text='{text_escaped}':"
                f"fontcolor=white@0.9:fontsize={font_size}:"
                f"box=1:boxcolor=black@0.45:boxborderw=10:"
                f"x=(w-text_w)/2:y={safe_y}"
            )
            if in_label:
                return f"{base_filter};{in_label}{drawtext}[vout]", warnings
            return f"{base_filter},{drawtext}", warnings

        warnings.append("No system font found; skipping disclaimer drawtext overlay.")

    if in_label:
        return f"{base_filter};{in_label}null[vout]", warnings
    return base_filter, warnings


def build_segment_cmd(
    source_path: str | Path,
    start: float,
    end: float,
    out_segment_path: str | Path,
    format_name: str,
    chart_crop: str = "blur_bg_pad",
    disclaimer: str = DEFAULT_DISCLAIMER,
    font_path: str | None = None,
    has_audio: bool = True,
) -> tuple[list[str], list[str]]:
    """Build FFmpeg command for trimming and encoding one low-memory segment."""
    vfilter, warnings = build_video_filter(
        format_name=format_name,
        chart_crop=chart_crop,
        disclaimer=disclaimer,
        font_path=font_path,
    )
    uses_complex = "[vout]" in vfilter

    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-ss",
        f"{max(0.0, float(start)):.4f}",
        "-to",
        f"{max(0.0, float(end)):.4f}",
        "-i",
        str(source_path),
    ]

    if uses_complex:
        cmd.extend(["-filter_complex", vfilter, "-map", "[vout]"])
    else:
        cmd.extend(["-vf", vfilter, "-map", "0:v:0"])

    if has_audio:
        cmd.extend(["-map", "0:a:0?", "-af", AUDIO_FILTER, "-c:a", "aac", "-b:a", "192k"])
    else:
        cmd.append("-an")

    cmd.extend([
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "22",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(out_segment_path),
    ])
    return cmd, warnings


def build_concat_cmd(concat_list_path: str | Path, output_path: str | Path) -> list[str]:
    """Build FFmpeg concat demuxer command to join rendered segments cleanly."""
    return [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_list_path),
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        str(output_path),
    ]


def render_format(
    source_path: str | Path,
    keep_intervals: list[tuple[float, float]],
    output_path: str | Path,
    format_name: str,
    chart_crop: str = "blur_bg_pad",
    disclaimer: str = DEFAULT_DISCLAIMER,
    tmp_segments_dir: str | Path = "tmp/segments",
    has_audio: bool = True,
    font_path: str | None = None,
) -> dict[str, Any]:
    """Render one target format using low-memory segment trimming + concat demuxer."""
    warnings: list[str] = []
    blocked: list[dict[str, str]] = []
    commands: list[list[str]] = []

    if not keep_intervals:
        return {
            "ok": False,
            "output_path": str(output_path),
            "warnings": warnings,
            "blocked": [
                {"stage": f"render:{format_name}", "reason": "No keep intervals to render", "detail": ""}
            ],
            "commands": commands,
        }

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {
            "ok": False,
            "output_path": str(output_path),
            "warnings": warnings,
            "blocked": [
                {
                    "stage": f"render:{format_name}",
                    "reason": "ffmpeg is not installed in PATH",
                    "detail": "Install ffmpeg to render video outputs",
                }
            ],
            "commands": commands,
        }

    resolved_font = font_path if font_path is not None else find_system_font()
    seg_dir = Path(tmp_segments_dir) / format_name
    seg_dir.mkdir(parents=True, exist_ok=True)
    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    segment_paths: list[Path] = []
    for idx, (start, end) in enumerate(keep_intervals):
        seg_path = seg_dir / f"seg_{idx:04d}.mp4"
        cmd, seg_warnings = build_segment_cmd(
            source_path=source_path,
            start=start,
            end=end,
            out_segment_path=seg_path,
            format_name=format_name,
            chart_crop=chart_crop,
            disclaimer=disclaimer,
            font_path=resolved_font,
            has_audio=has_audio,
        )
        cmd[0] = ffmpeg_bin
        commands.append(cmd)
        if idx == 0:
            warnings.extend(seg_warnings)

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        except Exception as exc:
            blocked.append(
                {"stage": f"render:{format_name}", "reason": f"Segment {idx} failed", "detail": str(exc)}
            )
            return {
                "ok": False,
                "output_path": str(out_path),
                "warnings": warnings,
                "blocked": blocked,
                "commands": commands,
            }

        if proc.returncode != 0 or not seg_path.exists():
            err = (proc.stderr or proc.stdout or "Unknown ffmpeg error").strip()
            blocked.append(
                {"stage": f"render:{format_name}", "reason": f"Segment {idx} encode error", "detail": err[-300:]}
            )
            return {
                "ok": False,
                "output_path": str(out_path),
                "warnings": warnings,
                "blocked": blocked,
                "commands": commands,
            }
        segment_paths.append(seg_path)

    concat_list_path = seg_dir / "concat_list.txt"
    concat_lines = [f"file '{p.resolve().as_posix()}'" for p in segment_paths]
    concat_list_path.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")

    concat_cmd = build_concat_cmd(concat_list_path, out_path)
    concat_cmd[0] = ffmpeg_bin
    commands.append(concat_cmd)

    try:
        proc = subprocess.run(concat_cmd, capture_output=True, text=True, timeout=300)
    except Exception as exc:
        blocked.append({"stage": f"render:{format_name}", "reason": "Concat execution failed", "detail": str(exc)})
        return {
            "ok": False,
            "output_path": str(out_path),
            "warnings": warnings,
            "blocked": blocked,
            "commands": commands,
        }

    if proc.returncode != 0 or not out_path.exists():
        err = (proc.stderr or proc.stdout or "Unknown concat error").strip()
        blocked.append({"stage": f"render:{format_name}", "reason": "Concat failed", "detail": err[-300:]})
        return {
            "ok": False,
            "output_path": str(out_path),
            "warnings": warnings,
            "blocked": blocked,
            "commands": commands,
        }

    return {
        "ok": True,
        "output_path": str(out_path),
        "warnings": warnings,
        "blocked": blocked,
        "commands": commands,
    }
