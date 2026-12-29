"""Pure-Python FFmpeg command builders and low-memory segment+concat renderer.

Includes universal voice denoising (afftdn), 30 fps CFR normalization, dynamic
AI Director punch-in zooms, stacked split-screen/PiP visual overlays, compact
callout badges, hardened ASS caption burn-in, SFX mixing, and ducked music mix.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from . import audio_clean, faces

DEFAULT_DISCLAIMER = "Educational commentary only. Not financial advice."
TARGET_FPS = 30
TARGET_AUDIO_SAMPLE_RATE = audio_clean.TARGET_AUDIO_SAMPLE_RATE
MICRO_FADE_SECONDS = 0.025

# Phase 1 studio voice polish chain (EQ + de-esser + compressor + limiter + loudnorm) BEFORE final AAC 48kHz
UNIVERSAL_AUDIO_FILTER = audio_clean.LIGHT_POLISH_FILTER
TRADING_AUDIO_FILTER = UNIVERSAL_AUDIO_FILTER
PODCAST_AUDIO_FILTER = UNIVERSAL_AUDIO_FILTER
AUDIO_FILTER = UNIVERSAL_AUDIO_FILTER  # backwards compatibility

_SUPPORTED_FILTERS_CACHE: dict[str, set[str]] = {}

CAPTION_BURN_FORMATS = {"reel_9x16", "yt_short"}

DEFAULT_SFX_DIR = "assets/sfx"
SFX_EXTS = {".mp3", ".wav"}
SFX_TYPES = ("whoosh", "pop", "riser", "click", "stamp", "tick")
DEFAULT_SFX_GAIN_DB = -14.0
BUNDLED_FONTS_DIR = "assets/fonts"

FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
)

TAMIL_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/noto/NotoSansTamil-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansTamil-Regular.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansTamil-Regular.otf",
)

FORMAT_DIMENSIONS: dict[str, tuple[int, int]] = {
    "reel_9x16": (1080, 1920),
    "yt_short": (1080, 1920),
    "yt_talk": (1920, 1080),
}


def _even(n: float) -> int:
    val = max(2, int(round(n)))
    return val if val % 2 == 0 else val - 1


def get_x264_preset(preset: str | None = None) -> str:
    """Use superfast on CI runners for ~2x faster H.264 encoding, veryfast locally."""
    if preset and preset.strip():
        return preset.strip()
    return "superfast" if os.environ.get("CI") else "veryfast"


def _get_ffmpeg_supported_filters(ffmpeg_bin: str) -> set[str]:
    if ffmpeg_bin in _SUPPORTED_FILTERS_CACHE:
        return _SUPPORTED_FILTERS_CACHE[ffmpeg_bin]
    supported = audio_clean._get_ffmpeg_supported_filters(ffmpeg_bin)
    _SUPPORTED_FILTERS_CACHE[ffmpeg_bin] = supported
    return supported


def resolve_compatible_audio_filter(audio_filter: str, ffmpeg_bin: str | None = None) -> str:
    """Gracefully strip optional audio filters only if the active ffmpeg binary lacks them."""
    if not audio_filter or not ffmpeg_bin:
        return audio_filter
    supported = _get_ffmpeg_supported_filters(ffmpeg_bin)
    return audio_clean.resolve_compatible_audio_filter(audio_filter, supported_filters=supported)


def get_audio_filter(mode: str = "trading") -> str:
    """Return the universal denoised + EQ + de-essed + compressed + normalized audio filter chain."""
    del mode  # Universal chain applies to ALL modes and styles
    return UNIVERSAL_AUDIO_FILTER


def find_system_font(candidates: tuple[str, ...] = FONT_CANDIDATES) -> str | None:
    """Return the first available system TTF font path, or None if absent."""
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return None


def find_tamil_font(candidates: tuple[str, ...] = TAMIL_FONT_CANDIDATES) -> str | None:
    """Return the first available Noto Sans Tamil font path, or None if absent."""
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return None


def find_fonts_dir(default_dir: str = "/usr/share/fonts", bundled_dir: str | None = None) -> str | None:
    """Return explicit bundled fonts dir (when present) or system fonts directory for libass."""
    if bundled_dir and Path(bundled_dir).is_dir():
        return str(Path(bundled_dir))
    p = Path(default_dir)
    return str(p) if p.is_dir() else None


def escape_drawtext(text: str) -> str:
    """Escape special characters for FFmpeg drawtext filter."""
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace(",", "\\,")
        .replace(";", "\\;")
    )


def escape_filter_path(path: str | Path) -> str:
    """Escape filesystem path for FFmpeg ass=/subtitles= filter arguments inside single quotes."""
    text = Path(path).as_posix()
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace(",", "\\,")
        .replace(";", "\\;")
        .replace("'", r"'\''")
    )


def build_ass_filter(ass_path: str | Path, fonts_dir: str | None = None) -> str:
    """Build hardened FFmpeg ass= filter string with optional explicit fontsdir."""
    escaped = escape_filter_path(ass_path)
    if fonts_dir:
        return f"ass='{escaped}':fontsdir='{escape_filter_path(fonts_dir)}'"
    return f"ass='{escaped}'"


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


def build_static_crop_scale_filter(
    scale: float,
    width: int,
    height: int,
    face_box: dict[str, float] | None = None,
) -> str:
    """Build a fast static even-dimension crop+scale filter (hair-safe face crop when face_box provided)."""
    clamped = max(1.04, min(1.15, float(scale)))
    if face_box:
        ax, ay = faces.compute_hair_safe_crop_offsets(clamped, face_box=face_box)
        pos_expr = f"x=(iw-ow)*{ax:.4f}:y=(ih-oh)*{ay:.4f}"
    else:
        pos_expr = "x=(iw-ow)/2:y=(ih-oh)/2"
    return (
        f"crop=w=trunc(iw/{clamped:.3f}/2)*2:h=trunc(ih/{clamped:.3f}/2)*2:"
        f"{pos_expr},"
        f"scale={width}:{height}:flags=fast_bilinear,setsar=1,format=yuv420p"
    )


def split_timeline_for_zooms(
    total_duration: float,
    zooms: list[dict[str, Any]] | None,
    min_delta: float = 0.04,
) -> list[tuple[float, float, float]]:
    """Split [0, total_duration] into contiguous non-overlapping (start, end, scale) segments."""
    dur = max(0.0, float(total_duration))
    if dur <= 0.05:
        return []
    valid: list[tuple[float, float, float]] = []
    for item in (zooms or []):
        if not isinstance(item, dict):
            continue
        scale = float(item.get("scale", 1.0))
        if (scale - 1.0) < min_delta:
            continue
        s = max(0.0, min(dur, float(item.get("start", 0.0))))
        e = max(s, min(dur, float(item.get("end", s))))
        if e - s < 0.25:
            continue
        valid.append((round(s, 4), round(e, 4), round(max(1.08, min(1.15, scale)), 3)))
    if not valid:
        return [(0.0, round(dur, 4), 1.0)]

    valid.sort(key=lambda t: (t[0], t[1]))
    slices: list[tuple[float, float, float]] = []
    cursor = 0.0
    for s, e, sc in valid:
        if s > cursor + 0.05:
            slices.append((round(cursor, 4), round(s, 4), 1.0))
        actual_s = max(cursor, s)
        if e > actual_s + 0.05:
            slices.append((round(actual_s, 4), round(e, 4), sc))
            cursor = e
    if cursor < dur - 0.05:
        slices.append((round(cursor, 4), round(dur, 4), 1.0))
    return slices


def build_zoom_segment_cmd(
    source_path: str | Path,
    start: float,
    end: float,
    out_segment_path: str | Path,
    width: int,
    height: int,
    scale: float = 1.0,
    has_audio: bool = True,
    fps: int = TARGET_FPS,
    preset: str | None = None,
    face_box: dict[str, float] | None = None,
) -> list[str]:
    """Build fast CFR 30fps segment command applying hair-safe static crop+scale only on zoomed intervals."""
    dur = max(0.05, float(end) - float(start))
    vf_parts = ["setpts=PTS-STARTPTS"]
    if (float(scale) - 1.0) >= 0.04:
        vf_parts.append(build_static_crop_scale_filter(scale, width=width, height=height, face_box=face_box))
    else:
        vf_parts.append("setsar=1,format=yuv420p")

    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-ss",
        f"{max(0.0, float(start)):.4f}",
        "-i",
        str(source_path),
        "-t",
        f"{dur:.4f}",
        "-vf",
        ",".join(vf_parts),
        "-map",
        "0:v:0",
    ]
    if has_audio:
        fade_d = min(MICRO_FADE_SECONDS, dur / 3.0)
        fade_out_st = max(0.0, dur - fade_d)
        af = (
            f"aresample=async=1:first_pts=0,"
            f"afade=t=in:st=0:d={fade_d:.4f},afade=t=out:st={fade_out_st:.4f}:d={fade_d:.4f},"
            f"asetpts=PTS-STARTPTS"
        )
        cmd.extend(["-map", "0:a:0?", "-af", af, "-ar", str(TARGET_AUDIO_SAMPLE_RATE), "-c:a", "aac", "-b:a", "192k"])
    else:
        cmd.append("-an")

    cmd.extend([
        "-fps_mode",
        "cfr",
        "-r",
        str(fps),
        "-c:v",
        "libx264",
        "-preset",
        get_x264_preset(preset),
        "-crf",
        "22",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(out_segment_path),
    ])
    return cmd


def apply_segment_zooms(
    base_video_path: str | Path,
    output_path: str | Path,
    format_name: str,
    zooms: list[dict[str, Any]] | None,
    total_duration: float,
    tmp_dir: str | Path,
    has_audio: bool = True,
    fps: int = TARGET_FPS,
    preset: str | None = None,
    face_box: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Apply punch-in zooms via fast hair-safe static crop+scale segments + concat (zero zoompan)."""
    width, height = FORMAT_DIMENSIONS[format_name]
    slices = split_timeline_for_zooms(total_duration, zooms)
    if not slices or all(sc <= 1.0 + 1e-6 for _, _, sc in slices):
        return {"ok": True, "skipped": True, "output_path": str(base_video_path), "blocked": []}

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {
            "ok": False,
            "skipped": False,
            "output_path": str(output_path),
            "blocked": [{"stage": f"zoom:{format_name}", "reason": "ffmpeg not installed in PATH", "detail": ""}],
        }

    zdir = Path(tmp_dir) / "zoom_segments" / format_name
    zdir.mkdir(parents=True, exist_ok=True)
    seg_paths: list[Path] = []
    for idx, (s, e, sc) in enumerate(slices):
        seg_out = zdir / f"zseg_{idx:04d}.mp4"
        cmd = build_zoom_segment_cmd(
            source_path=base_video_path,
            start=s,
            end=e,
            out_segment_path=seg_out,
            width=width,
            height=height,
            scale=sc,
            has_audio=has_audio,
            fps=fps,
            preset=preset,
            face_box=face_box,
        )
        cmd[0] = ffmpeg_bin
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        except Exception as exc:
            return {
                "ok": False,
                "skipped": False,
                "output_path": str(output_path),
                "blocked": [{"stage": f"zoom:{format_name}", "reason": f"Zoom seg {idx} failed", "detail": str(exc)[:200]}],
            }
        if proc.returncode != 0 or not seg_out.is_file():
            err = (proc.stderr or proc.stdout or "Unknown ffmpeg error").strip()[-240:]
            return {
                "ok": False,
                "skipped": False,
                "output_path": str(output_path),
                "blocked": [{"stage": f"zoom:{format_name}", "reason": f"Zoom seg {idx} encode error", "detail": err}],
            }
        seg_paths.append(seg_out)

    clist = zdir / "concat_list.txt"
    clist.write_text("\n".join(f"file '{p.resolve().as_posix()}'" for p in seg_paths) + "\n", encoding="utf-8")
    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ccmd = build_concat_cmd(clist, out_path)
    ccmd[0] = ffmpeg_bin
    try:
        proc = subprocess.run(ccmd, capture_output=True, text=True, timeout=180)
    except Exception as exc:
        return {
            "ok": False,
            "skipped": False,
            "output_path": str(out_path),
            "blocked": [{"stage": f"zoom:{format_name}", "reason": "Zoom concat failed", "detail": str(exc)[:200]}],
        }
    if proc.returncode != 0 or not out_path.is_file():
        err = (proc.stderr or proc.stdout or "Unknown concat error").strip()[-240:]
        return {
            "ok": False,
            "skipped": False,
            "output_path": str(out_path),
            "blocked": [{"stage": f"zoom:{format_name}", "reason": "Zoom concat error", "detail": err}],
        }
    return {"ok": True, "skipped": False, "output_path": str(out_path), "blocked": []}


def build_callout_filters(
    callouts: list[dict[str, Any]] | None,
    format_name: str,
    font_path: str | None,
    max_callouts: int = 12,
) -> list[str]:
    """Build compact dark-mode upper-middle callout drawtext filters (never blocks speaker face)."""
    if not callouts or not font_path:
        return []
    font_esc = escape_drawtext(font_path)
    is_vertical = format_name in {"reel_9x16", "yt_short"}
    title_y = 250 if is_vertical else 58
    sub_y = 302 if is_vertical else 104
    title_size = 34 if is_vertical else 28
    sub_size = 24 if is_vertical else 22

    filters: list[str] = []
    for item in callouts[:max_callouts]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:36]
        if not title:
            continue
        subtitle = str(item.get("subtitle") or "").strip()[:54]
        start = max(0.0, float(item.get("start", 0.0)))
        end = float(item.get("end", start + 2.5))
        if end <= start + 0.2:
            continue
        enable = f"between(t,{start:.3f},{end:.3f})"
        t_esc = escape_drawtext(title.upper())
        filters.append(
            f"drawtext=fontfile='{font_esc}':text='{t_esc}':"
            f"fontcolor=0x38bdf8:fontsize={title_size}:"
            f"box=1:boxcolor=0x0f172a@0.86:boxborderw=12:"
            f"x=(w-text_w)/2:y={title_y}:enable='{enable}'"
        )
        if subtitle:
            s_esc = escape_drawtext(subtitle)
            filters.append(
                f"drawtext=fontfile='{font_esc}':text='{s_esc}':"
                f"fontcolor=white@0.95:fontsize={sub_size}:"
                f"box=1:boxcolor=0x0f172a@0.82:boxborderw=8:"
                f"x=(w-text_w)/2:y={sub_y}:enable='{enable}'"
            )
    return filters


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

    post_ops.append("setpts=PTS-STARTPTS")

    ops_str = ",".join(post_ops)
    if in_label:
        return f"{base_filter};{in_label}{ops_str}[vout]", warnings
    return f"{base_filter},{ops_str}", warnings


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
    fps: int = TARGET_FPS,
    preset: str | None = None,
) -> tuple[list[str], list[str]]:
    """Build FFmpeg command for trimming and encoding one low-memory 30fps CFR segment with 25ms micro-fades."""
    vfilter, warnings = build_video_filter(
        format_name=format_name,
        chart_crop=chart_crop,
        disclaimer=disclaimer,
        font_path=font_path,
        video_grade=video_grade,
    )
    uses_complex = "[vout]" in vfilter
    safe_start = max(0.0, float(start))
    seg_dur = max(0.05, float(end) - safe_start)
    fade_d = min(MICRO_FADE_SECONDS, seg_dur / 3.0)
    fade_out_st = max(0.0, seg_dur - fade_d)

    af_base = audio_filter if audio_filter is not None else get_audio_filter(mode)
    fade_chain = f"afade=t=in:st=0:d={fade_d:.4f},afade=t=out:st={fade_out_st:.4f}:d={fade_d:.4f}"
    sync_tail = f"{fade_chain},aresample=async=1:first_pts=0,asetpts=PTS-STARTPTS"
    af_chain = f"{af_base},{sync_tail}" if af_base else sync_tail

    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-ss",
        f"{safe_start:.4f}",
        "-i",
        str(source_path),
        "-t",
        f"{seg_dur:.4f}",
    ]

    if uses_complex:
        cmd.extend(["-filter_complex", vfilter, "-map", "[vout]"])
    else:
        cmd.extend(["-vf", vfilter, "-map", "0:v:0"])

    if has_audio:
        cmd.extend(["-map", "0:a:0?", "-af", af_chain, "-ar", str(TARGET_AUDIO_SAMPLE_RATE), "-c:a", "aac", "-b:a", "192k"])
    else:
        cmd.append("-an")

    cmd.extend([
        "-fps_mode",
        "cfr",
        "-r",
        str(fps),
        "-c:v",
        "libx264",
        "-preset",
        get_x264_preset(preset),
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
    """Build FFmpeg concat demuxer command to join CFR segments cleanly."""
    return [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-fflags",
        "+genpts",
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


def _build_overlay_placement(
    input_idx: int,
    ov: dict[str, Any],
    width: int,
    height: int,
    format_name: str,
    idx: int,
) -> tuple[str, str]:
    """Return (prep_filter, overlay_expr) for fullscreen, split_top, or pip visual overlays."""
    start = max(0.0, float(ov.get("start", 0.0)))
    dur = max(0.1, float(ov.get("duration", 3.0)))
    end = start + dur
    layout = str(ov.get("layout") or "fullscreen").strip().lower()
    br_label = f"br{idx}"

    if layout == "split_top":
        top_h = _even(height * 0.42)
        prep = (
            f"[{input_idx}:v]scale={width}:{top_h}:force_original_aspect_ratio=increase,"
            f"crop={width}:{top_h},setsar=1,"
            f"drawbox=x=0:y={top_h - 4}:w={width}:h=4:color=0x38bdf8@0.9:t=fill,"
            f"trim=duration={dur:.3f},setpts=PTS-STARTPTS+{start:.3f}/TB[{br_label}]"
        )
        pos_expr = f"overlay=x=0:y=0:enable='between(t,{start:.3f},{end:.3f})':eof_action=pass"
    elif layout == "pip":
        side = _even(min(width * 0.36, height * 0.36))
        is_vert = format_name in {"reel_9x16", "yt_short"}
        px = "W-w-50" if is_vert else "W-w-48"
        py = "220" if is_vert else "48"
        prep = (
            f"[{input_idx}:v]scale={side}:{side}:force_original_aspect_ratio=increase,"
            f"crop={side}:{side},setsar=1,"
            f"pad=iw+6:ih+6:3:3:color=0x38bdf8@0.85,"
            f"trim=duration={dur:.3f},setpts=PTS-STARTPTS+{start:.3f}/TB[{br_label}]"
        )
        pos_expr = f"overlay=x={px}:y={py}:enable='between(t,{start:.3f},{end:.3f})':eof_action=pass"
    else:
        prep = (
            f"[{input_idx}:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},setsar=1,trim=duration={dur:.3f},"
            f"setpts=PTS-STARTPTS+{start:.3f}/TB[{br_label}]"
        )
        pos_expr = f"overlay=0:0:enable='between(t,{start:.3f},{end:.3f})':eof_action=pass"

    return prep, pos_expr


def build_hook_badge_filter(
    hook_text: str | None,
    format_name: str,
    font_path: str | None,
    duration: float = 2.5,
) -> str:
    """Build a compact 2.5s top hook pill drawtext filter safely below the disclaimer bar."""
    clean = (hook_text or "").strip()[:42]
    if not clean or not font_path:
        return ""
    is_vertical = format_name in {"reel_9x16", "yt_short"}
    y_pos = 205 if is_vertical else 48
    font_size = 30 if is_vertical else 26
    escaped = escape_drawtext(clean.upper())
    font_esc = escape_drawtext(font_path)
    return (
        f"drawtext=fontfile='{font_esc}':text='{escaped}':"
        f"fontcolor=0xF5B700:fontsize={font_size}:"
        f"box=1:boxcolor=0x0f172a@0.90:boxborderw=12:"
        f"x=(w-text_w)/2:y={y_pos}:enable='between(t,0.000,{duration:.3f})'"
    )


def build_post_overlay_cmd(
    base_video_path: str | Path,
    output_path: str | Path,
    format_name: str,
    broll_overlays: list[dict[str, Any]] | None = None,
    ass_path: str | Path | None = None,
    disclaimer: str = "",
    font_path: str | None = None,
    zooms: list[dict[str, Any]] | None = None,
    callouts: list[dict[str, Any]] | None = None,
    fonts_dir: str | None = None,
    has_audio: bool = True,
    fps: int = TARGET_FPS,
    duration_seconds: float = 0.0,
    hook_text: str = "",
    preset: str | None = None,
) -> list[str]:
    """Build FFmpeg 30fps CFR post-concat pass executing stacked visuals, hook pill, progress bar, callouts, and ASS burn-in."""
    del zooms  # Fast static crop+scale punch-ins run in apply_segment_zooms (zero talking-head zoompan)
    if format_name not in FORMAT_DIMENSIONS:
        raise ValueError(f"Unsupported format '{format_name}'. Expected one of {sorted(FORMAT_DIMENSIONS)}")

    width, height = FORMAT_DIMENSIONS[format_name]
    overlays = [ov for ov in (broll_overlays or []) if ov.get("path") and float(ov.get("duration", 0)) > 0]
    burn_ass = bool(ass_path) and format_name in CAPTION_BURN_FORMATS
    callout_filters = build_callout_filters(callouts, format_name=format_name, font_path=font_path)
    hook_filter = build_hook_badge_filter(hook_text, format_name=format_name, font_path=font_path)
    use_progress_bar = float(duration_seconds or 0.0) > 0.2

    cmd = ["ffmpeg", "-y", "-hide_banner", "-i", str(base_video_path)]
    for ov in overlays:
        cmd.extend(["-i", str(ov["path"])])

    if not overlays and not use_progress_bar:
        simple_filters: list[str] = ["setpts=PTS-STARTPTS"]
        if hook_filter:
            simple_filters.append(hook_filter)
        simple_filters.extend(callout_filters)
        if disclaimer and disclaimer.strip() and font_path:
            simple_filters.append(_disclaimer_drawtext(format_name, disclaimer, font_path))
        if burn_ass and ass_path is not None:
            simple_filters.append(build_ass_filter(ass_path, fonts_dir=fonts_dir))
        cmd.extend(["-vf", ",".join(simple_filters), "-map", "0:v:0"])
    else:
        chain_parts: list[str] = ["[0:v]setpts=PTS-STARTPTS[vbase]"]
        cur_label = "vbase"

        for idx, ov in enumerate(overlays):
            prep, pos_expr = _build_overlay_placement(
                input_idx=idx + 1,
                ov=ov,
                width=width,
                height=height,
                format_name=format_name,
                idx=idx,
            )
            out_label = f"ov{idx}"
            chain_parts.append(prep)
            chain_parts.append(f"[{cur_label}][br{idx}]{pos_expr}[{out_label}]")
            cur_label = out_label

        if use_progress_bar:
            dur = float(duration_seconds)
            chain_parts.append(
                f"[{cur_label}]drawbox=x=0:y=ih-20:w=iw:h=4:color=0xffffff@0.18:t=fill[ptrack]"
            )
            chain_parts.append(
                f"color=c=0xF5B700@0.92:s={width}x4:d={dur:.3f}:r={fps}[pbar]"
            )
            chain_parts.append(
                f"[ptrack][pbar]overlay=x='-w+w*min(t/{dur:.3f},1)':y=H-20:eof_action=pass[vpbar]"
            )
            cur_label = "vpbar"

        tail_filters: list[str] = []
        if hook_filter:
            tail_filters.append(hook_filter)
        tail_filters.extend(callout_filters)
        if disclaimer and disclaimer.strip() and font_path:
            tail_filters.append(_disclaimer_drawtext(format_name, disclaimer, font_path))
        if burn_ass and ass_path is not None:
            tail_filters.append(build_ass_filter(ass_path, fonts_dir=fonts_dir))

        if tail_filters:
            chain_parts.append(f"[{cur_label}]{','.join(tail_filters)}[vfinal]")
        else:
            chain_parts.append(f"[{cur_label}]null[vfinal]")

        cmd.extend(["-filter_complex", ";".join(chain_parts), "-map", "[vfinal]"])

    if has_audio:
        cmd.extend([
            "-map",
            "0:a:0?",
            "-af",
            "aresample=async=1:first_pts=0,asetpts=PTS-STARTPTS",
            "-ar",
            str(TARGET_AUDIO_SAMPLE_RATE),
            "-c:a",
            "aac",
            "-b:a",
            "192k",
        ])
    else:
        cmd.append("-an")

    cmd.extend([
        "-fps_mode",
        "cfr",
        "-r",
        str(fps),
        "-c:v",
        "libx264",
        "-preset",
        get_x264_preset(preset),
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
    zooms: list[dict[str, Any]] | None = None,
    callouts: list[dict[str, Any]] | None = None,
    fonts_dir: str | None = None,
    has_audio: bool = True,
    fps: int = TARGET_FPS,
    duration_seconds: float = 0.0,
    hook_text: str = "",
) -> dict[str, Any]:
    """Run FFmpeg post-concat pass to apply zooms, stacked visuals, hook pill, progress bar, callouts, and burn .ass captions."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {
            "ok": False,
            "output_path": str(output_path),
            "blocked": [
                {
                    "stage": f"overlay:{format_name}",
                    "reason": "ffmpeg is not installed in PATH",
                    "detail": "Cannot overlay B-roll, zooms, or burn captions",
                }
            ],
        }

    resolved_ass: str | Path | None = ass_path
    if ass_path:
        ass_candidate = Path(ass_path)
        if ass_candidate.is_file():
            resolved_ass = ass_candidate.resolve()
    resolved_fonts_dir = fonts_dir if fonts_dir is not None else find_fonts_dir()

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = build_post_overlay_cmd(
        base_video_path=base_video_path,
        output_path=out_path,
        format_name=format_name,
        broll_overlays=broll_overlays,
        ass_path=resolved_ass,
        disclaimer=disclaimer,
        font_path=font_path,
        zooms=zooms,
        callouts=callouts,
        fonts_dir=resolved_fonts_dir,
        has_audio=has_audio,
        fps=fps,
        duration_seconds=duration_seconds,
        hook_text=hook_text,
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


def find_sfx_map(sfx_dir: str | Path = DEFAULT_SFX_DIR) -> dict[str, Path]:
    """Discover available SFX files (whoosh, pop, riser) inside assets/sfx/."""
    directory = Path(sfx_dir)
    if not directory.is_dir():
        return {}
    mapping: dict[str, Path] = {}
    for entry in sorted(directory.iterdir()):
        if not entry.is_file() or entry.suffix.lower() not in SFX_EXTS or entry.stat().st_size == 0:
            continue
        stem = entry.stem.strip().lower()
        for sfx_name in SFX_TYPES:
            if stem == sfx_name and sfx_name not in mapping:
                mapping[sfx_name] = entry
    return mapping


def build_sfx_mix_cmd(
    video_path: str | Path,
    sfx_cues: list[dict[str, Any]],
    sfx_map: dict[str, Path],
    output_path: str | Path,
    default_gain_db: float = DEFAULT_SFX_GAIN_DB,
    max_cues: int = 24,
) -> list[str]:
    """Build FFmpeg command mixing matching SFX cues (whoosh, pop, riser) via adelay at -14dB."""
    matched: list[tuple[float, float, Path]] = []
    for cue in (sfx_cues or []):
        if not isinstance(cue, dict):
            continue
        sfx_type = str(cue.get("type") or "").strip().lower()
        if sfx_type not in sfx_map:
            continue
        cue_time = max(0.0, float(cue.get("time", cue.get("start", 0.0))))
        gain_db = float(cue.get("gain_db", default_gain_db))
        matched.append((cue_time, gain_db, sfx_map[sfx_type]))
        if len(matched) >= max_cues:
            break

    if not matched:
        return []

    cmd = ["ffmpeg", "-y", "-hide_banner", "-i", str(video_path)]
    filter_parts: list[str] = []
    mix_labels = ["[0:a]"]
    for idx, (cue_time, gain_db, sfx_path) in enumerate(matched):
        cmd.extend(["-i", str(sfx_path)])
        delay_ms = max(0, int(round(cue_time * 1000)))
        in_idx = idx + 1
        label = f"sfx{idx}"
        filter_parts.append(
            f"[{in_idx}:a]volume={gain_db:g}dB,adelay={delay_ms}|{delay_ms},aresample=async=1[{label}]"
        )
        mix_labels.append(f"[{label}]")

    total_inputs = 1 + len(matched)
    filter_parts.append(
        f"{''.join(mix_labels)}amix=inputs={total_inputs}:duration=first:dropout_transition=0:normalize=0,"
        f"asetpts=PTS-STARTPTS[aout]"
    )
    cmd.extend([
        "-filter_complex",
        ";".join(filter_parts),
        "-map",
        "0:v:0",
        "-map",
        "[aout]",
        "-c:v",
        "copy",
        "-ar",
        str(TARGET_AUDIO_SAMPLE_RATE),
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(output_path),
    ])
    return cmd


def mix_sfx_cues(
    video_path: str | Path,
    sfx_cues: list[dict[str, Any]] | None,
    output_path: str | Path,
    sfx_dir: str | Path = DEFAULT_SFX_DIR,
    default_gain_db: float = DEFAULT_SFX_GAIN_DB,
) -> dict[str, Any]:
    """Mix matching SFX clips from assets/sfx/ at edit_plan sfx_cues; skip cleanly if empty."""
    sfx_map = find_sfx_map(sfx_dir)
    if not sfx_map or not sfx_cues:
        return {"ok": True, "skipped": True, "mixed_count": 0, "output_path": str(output_path), "blocked": []}

    cmd = build_sfx_mix_cmd(
        video_path=video_path,
        sfx_cues=sfx_cues,
        sfx_map=sfx_map,
        output_path=output_path,
        default_gain_db=default_gain_db,
    )
    if not cmd:
        return {"ok": True, "skipped": True, "mixed_count": 0, "output_path": str(output_path), "blocked": []}

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {
            "ok": False,
            "skipped": False,
            "mixed_count": 0,
            "output_path": str(output_path),
            "blocked": [{"stage": "sfx", "reason": "ffmpeg is not installed in PATH", "detail": ""}],
        }

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd[0] = ffmpeg_bin
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except Exception as exc:
        return {
            "ok": False,
            "skipped": False,
            "mixed_count": 0,
            "output_path": str(out_path),
            "blocked": [{"stage": "sfx", "reason": "SFX mix failed", "detail": str(exc)[:300]}],
        }
    if proc.returncode != 0 or not out_path.exists():
        err = (proc.stderr or proc.stdout or "Unknown ffmpeg error").strip()
        return {
            "ok": False,
            "skipped": False,
            "mixed_count": 0,
            "output_path": str(out_path),
            "blocked": [{"stage": "sfx", "reason": "SFX mix error", "detail": err[-300:]}],
        }
    mixed_count = sum(
        1 for c in sfx_cues if isinstance(c, dict) and str(c.get("type") or "").strip().lower() in sfx_map
    )
    return {"ok": True, "skipped": False, "mixed_count": mixed_count, "output_path": str(out_path), "blocked": []}


def build_music_mix_cmd(
    video_path: str | Path,
    music_path: str | Path,
    output_path: str | Path,
    music_volume_db: float = -22.0,
    use_sidechain: bool = True,
) -> list[str]:
    """Build FFmpeg command to loop music under voice with sidechain ducking (or simple amix normalize=0)."""
    if use_sidechain:
        filter_complex = (
            f"[1:a]volume={music_volume_db:g}dB,aresample={TARGET_AUDIO_SAMPLE_RATE}[bg_raw];"
            f"[bg_raw][0:a]sidechaincompress=threshold=0.05:ratio=6:attack=20:release=250[bg_duck];"
            f"[0:a][bg_duck]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,"
            f"asetpts=PTS-STARTPTS[aout]"
        )
    else:
        filter_complex = (
            f"[1:a]volume={music_volume_db:g}dB,aresample={TARGET_AUDIO_SAMPLE_RATE}[bg_raw];"
            f"[0:a][bg_raw]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,"
            f"asetpts=PTS-STARTPTS[aout]"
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
        "-ar",
        str(TARGET_AUDIO_SAMPLE_RATE),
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
    """Mix a looped MP3/WAV track under voice using sidechain ducking (fallback to amix normalize=0)."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {
            "ok": False,
            "output_path": str(output_path),
            "blocked": [{"stage": "music", "reason": "ffmpeg is not installed in PATH", "detail": ""}],
        }

    supported = _get_ffmpeg_supported_filters(ffmpeg_bin)
    use_sc = (not supported) or ("sidechaincompress" in supported)

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = build_music_mix_cmd(
        video_path,
        music_path,
        out_path,
        music_volume_db=music_volume_db,
        use_sidechain=use_sc,
    )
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
    return {"ok": True, "sidechain": use_sc, "output_path": str(out_path), "blocked": []}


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
    fps: int = TARGET_FPS,
) -> dict[str, Any]:
    """Render one target format using low-memory CFR 30fps segment trimming + concat demuxer."""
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
    resolved_af = resolve_compatible_audio_filter(
        audio_filter if audio_filter is not None else get_audio_filter(mode),
        ffmpeg_bin=ffmpeg_bin,
    )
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
            audio_filter=resolved_af,
            video_grade=video_grade,
            fps=fps,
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
