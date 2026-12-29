"""Pure-Python FFmpeg command builders and low-memory segment+concat renderer."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

DEFAULT_DISCLAIMER = "Educational commentary only. Not financial advice."
TRADING_AUDIO_FILTER = "highpass=f=80,loudnorm=I=-14:TP=-1.5:LRA=11"
AUDIO_FILTER = TRADING_AUDIO_FILTER  # backwards compatibility
PODCAST_AUDIO_FILTER = (
    "highpass=f=80,afftdn=nf=-25,"
    "acompressor=threshold=-18dB:ratio=3:attack=10:release=120,"
    "loudnorm=I=-16:TP=-1.5:LRA=11"
)

CAPTION_BURN_FORMATS = {"reel_9x16", "yt_short"}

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


def get_audio_filter(mode: str = "trading") -> str:
    """Return the FFmpeg audio mastering filter chain for trading or podcast mode."""
    return PODCAST_AUDIO_FILTER if mode == "podcast" else TRADING_AUDIO_FILTER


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


def escape_filter_path(path: str | Path) -> str:
    """Escape filesystem path for FFmpeg ass=/subtitles= filter arguments."""
    text = Path(path).as_posix()
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace(",", "\\,")
    )


def _disclaimer_drawtext(format_name: str, disclaimer: str, font_path: str) -> str:
    if format_name in {"reel_9x16", "yt_short"}:
        safe_y = "150"
        font_size = 28
    else:
        safe_y = "h-th-60"
        font_size = 24
    text_escaped = escape_drawtext(disclaimer.strip())
    font_escaped = escape_drawtext(font_path)
    return (
        f"drawtext=fontfile='{font_escaped}':text='{text_escaped}':"
        f"fontcolor=white@0.9:fontsize={font_size}:"
        f"box=1:boxcolor=black@0.45:boxborderw=10:"
        f"x=(w-text_w)/2:y={safe_y}"
    )


def build_video_filter(
    format_name: str,
    chart_crop: str = "blur_bg_pad",
    disclaimer: str = DEFAULT_DISCLAIMER,
    font_path: str | None = None,
    video_grade: str = "",
) -> tuple[str, list[str]]:
    """Build FFmpeg video filtergraph string for the target format and chart crop mode.

    Returns (filtergraph_str, warnings). Never crashes if font_path is absent.
    Allows blank disclaimer (no drawtext bar and no missing-font warning).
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
                video_grade=video_grade,
            )
    else:
        # yt_talk (16:9)
        base_filter = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black"
        )
        in_label = ""

    post_ops: list[str] = []
    grade = (video_grade or "").strip()
    if grade:
        post_ops.append(grade)

    if disclaimer and disclaimer.strip():
        if font_path:
            post_ops.append(_disclaimer_drawtext(format_name, disclaimer, font_path))
        else:
            warnings.append("No system font found; skipping disclaimer drawtext overlay.")

    if post_ops:
        ops_str = ",".join(post_ops)
        if in_label:
            return f"{base_filter};{in_label}{ops_str}[vout]", warnings
        return f"{base_filter},{ops_str}", warnings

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
    mode: str = "trading",
    audio_filter: str | None = None,
    video_grade: str = "",
) -> tuple[list[str], list[str]]:
    """Build FFmpeg command for trimming and encoding one low-memory segment."""
    vfilter, warnings = build_video_filter(
        format_name=format_name,
        chart_crop=chart_crop,
        disclaimer=disclaimer,
        font_path=font_path,
        video_grade=video_grade,
    )
    uses_complex = "[vout]" in vfilter
    af = audio_filter if audio_filter is not None else get_audio_filter(mode)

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
        cmd.extend(["-map", "0:a:0?", "-af", af, "-c:a", "aac", "-b:a", "192k"])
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


def build_post_overlay_cmd(
    base_video_path: str | Path,
    output_path: str | Path,
    format_name: str,
    broll_overlays: list[dict[str, Any]] | None = None,
    ass_path: str | Path | None = None,
    disclaimer: str = "",
    font_path: str | None = None,
) -> list[str]:
    """Build FFmpeg command overlaying B-roll clips and burning .ass captions after silence-cut."""
    if format_name not in FORMAT_DIMENSIONS:
        raise ValueError(f"Unsupported format '{format_name}'. Expected one of {sorted(FORMAT_DIMENSIONS)}")

    width, height = FORMAT_DIMENSIONS[format_name]
    overlays = [ov for ov in (broll_overlays or []) if ov.get("path") and float(ov.get("duration", 0)) > 0]
    burn_ass = bool(ass_path) and format_name in CAPTION_BURN_FORMATS

    cmd = ["ffmpeg", "-y", "-hide_banner", "-i", str(base_video_path)]
    for ov in overlays:
        cmd.extend(["-i", str(ov["path"])])

    if not overlays:
        simple_filters: list[str] = []
        if burn_ass and ass_path is not None:
            simple_filters.append(f"ass='{escape_filter_path(ass_path)}'")
        if simple_filters:
            cmd.extend(["-vf", ",".join(simple_filters)])
        cmd.extend(["-map", "0:v:0", "-map", "0:a:0?", "-c:a", "copy"])
    else:
        chain_parts: list[str] = []
        cur_label = "0:v"
        for idx, ov in enumerate(overlays):
            in_idx = idx + 1
            start = max(0.0, float(ov.get("start", 0.0)))
            dur = max(0.1, float(ov.get("duration", 3.0)))
            end = start + dur
            br_label = f"br{idx}"
            out_label = f"ov{idx}"
            chain_parts.append(
                f"[{in_idx}:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},setsar=1,trim=duration={dur:.3f},"
                f"setpts=PTS-STARTPTS+{start:.3f}/TB[{br_label}]"
            )
            chain_parts.append(
                f"[{cur_label}][{br_label}]overlay=0:0:enable='between(t,{start:.3f},{end:.3f})':"
                f"eof_action=pass[{out_label}]"
            )
            cur_label = out_label

        tail_filters: list[str] = []
        if disclaimer and disclaimer.strip() and font_path:
            tail_filters.append(_disclaimer_drawtext(format_name, disclaimer, font_path))
        if burn_ass and ass_path is not None:
            tail_filters.append(f"ass='{escape_filter_path(ass_path)}'")

        if tail_filters:
            chain_parts.append(f"[{cur_label}]{','.join(tail_filters)}[vfinal]")
        else:
            chain_parts.append(f"[{cur_label}]null[vfinal]")

        cmd.extend(["-filter_complex", ";".join(chain_parts), "-map", "[vfinal]", "-map", "0:a:0?", "-c:a", "copy"])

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
        str(output_path),
    ])
    return cmd


def apply_post_overlays(
    base_video_path: str | Path,
    output_path: str | Path,
    format_name: str,
    broll_overlays: list[dict[str, Any]] | None = None,
    ass_path: str | Path | None = None,
    disclaimer: str = "",
    font_path: str | None = None,
) -> dict[str, Any]:
    """Run FFmpeg post-concat pass to overlay B-roll clips and burn .ass captions."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {
            "ok": False,
            "output_path": str(output_path),
            "blocked": [
                {
                    "stage": f"overlay:{format_name}",
                    "reason": "ffmpeg is not installed in PATH",
                    "detail": "Cannot overlay B-roll or burn captions",
                }
            ],
        }

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = build_post_overlay_cmd(
        base_video_path=base_video_path,
        output_path=out_path,
        format_name=format_name,
        broll_overlays=broll_overlays,
        ass_path=ass_path,
        disclaimer=disclaimer,
        font_path=font_path,
    )
    cmd[0] = ffmpeg_bin
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    except Exception as exc:
        return {
            "ok": False,
            "output_path": str(out_path),
            "blocked": [{"stage": f"overlay:{format_name}", "reason": "Overlay pass failed", "detail": str(exc)[:300]}],
        }

    if proc.returncode != 0 or not out_path.exists():
        err = (proc.stderr or proc.stdout or "Unknown ffmpeg error").strip()
        return {
            "ok": False,
            "output_path": str(out_path),
            "blocked": [{"stage": f"overlay:{format_name}", "reason": "Overlay encode error", "detail": err[-300:]}],
        }
    return {"ok": True, "output_path": str(out_path), "blocked": []}


def build_music_mix_cmd(
    video_path: str | Path,
    music_path: str | Path,
    output_path: str | Path,
    music_volume_db: float = -22.0,
) -> list[str]:
    """Build FFmpeg command to loop music under voice with sidechain ducking (~-22dB)."""
    filter_complex = (
        f"[1:a]volume={music_volume_db:g}dB,aresample=async=1[bg_raw];"
        f"[bg_raw][0:a]sidechaincompress=threshold=0.05:ratio=6:attack=20:release=250[bg_duck];"
        f"[0:a][bg_duck]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]"
    )
    return [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-i",
        str(video_path),
        "-stream_loop",
        "-1",
        "-i",
        str(music_path),
        "-filter_complex",
        filter_complex,
        "-map",
        "0:v:0",
        "-map",
        "[aout]",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]


def mix_background_music(
    video_path: str | Path,
    music_path: str | Path,
    output_path: str | Path,
    music_volume_db: float = -22.0,
) -> dict[str, Any]:
    """Mix a looped MP3/WAV track under voice using FFmpeg sidechain ducking."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {
            "ok": False,
            "output_path": str(output_path),
            "blocked": [{"stage": "music", "reason": "ffmpeg is not installed in PATH", "detail": ""}],
        }

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = build_music_mix_cmd(video_path, music_path, out_path, music_volume_db=music_volume_db)
    cmd[0] = ffmpeg_bin
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except Exception as exc:
        return {
            "ok": False,
            "output_path": str(out_path),
            "blocked": [{"stage": "music", "reason": "Music mix failed", "detail": str(exc)[:300]}],
        }
    if proc.returncode != 0 or not out_path.exists():
        err = (proc.stderr or proc.stdout or "Unknown ffmpeg error").strip()
        return {
            "ok": False,
            "output_path": str(out_path),
            "blocked": [{"stage": "music", "reason": "Music mix error", "detail": err[-300:]}],
        }
    return {"ok": True, "output_path": str(out_path), "blocked": []}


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
    mode: str = "trading",
    audio_filter: str | None = None,
    video_grade: str = "",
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
            mode=mode,
            audio_filter=audio_filter,
            video_grade=video_grade,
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
