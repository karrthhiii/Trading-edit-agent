#!/usr/bin/env python3
"""Batch orchestrator for the ₹0 / $0 cloud-only Tamil/English/Tanglish video-editing agent."""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pipeline import audio_clean, bgm, broll, captions, director, faces, ingest, qc, render, silence_cut, styles, visual_generator

DEFAULT_DISCLAIMER = "Educational commentary only. Not financial advice."
FORMAT_CHOICES = ("reel_9x16", "yt_short", "yt_talk", "all")
DEFAULT_FORMATS_ARG = "reel_9x16"
MUSIC_BED_CHOICES = ("off", "on")
DEFAULT_MUSIC_BED = "off"
DEFAULT_STYLE_ARG = "lesson"


def normalize_music_bed(value: str | None) -> str:
    """Normalize --music-bed values (including YAML/boolean coercion) to 'off' or 'on'."""
    raw = ("" if value is None else str(value)).strip().lower()
    if raw in {"", "off", "false", "0", "no"}:
        return "off"
    if raw in {"on", "true", "1", "yes"}:
        return "on"
    raise ValueError(
        f"Unsupported music_bed '{value}'. Expected 'off' or 'on' "
        "(also accepts false/0/no or true/1/yes)."
    )


def _argparse_music_bed(value: str) -> str:
    try:
        return normalize_music_bed(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def normalize_style_arg(value: str | None) -> str:
    """Normalize --style value, mapping empty string safely to default 'lesson'."""
    raw = ("" if value is None else str(value)).strip().lower()
    if not raw:
        return DEFAULT_STYLE_ARG
    if raw in styles.STYLE_NAMES:
        return raw
    raise ValueError(
        f"Unsupported style '{value}'. Expected one of {list(styles.STYLE_NAMES)}."
    )


def _argparse_style(value: str) -> str:
    try:
        return normalize_style_arg(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def format_timing_line(timings: dict[str, float]) -> str:
    """Format compact single-line stage wall-clock timings for stdout and reports."""
    return (
        f"[timing] silence={timings.get('silence', 0.0):.1f}s "
        f"captions={timings.get('captions', 0.0):.1f}s "
        f"director={timings.get('director', 0.0):.1f}s "
        f"render={timings.get('render', 0.0):.1f}s "
        f"qc={timings.get('qc', 0.0):.1f}s "
        f"total={timings.get('total', 0.0):.1f}s"
    )


def load_spec(spec_path: str | Path) -> dict[str, Any]:
    path = Path(spec_path)
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Spec must be a JSON object: {path}")
    return data


def resolve_target_formats(formats_arg: str | None, spec_formats: list[str] | None = None) -> list[str]:
    """Resolve --formats CLI/workflow flag against episode spec target_formats."""
    base_formats = list(spec_formats or ["reel_9x16", "yt_short", "yt_talk"])
    choice = (formats_arg or "").strip().lower()
    if not choice or choice == "all":
        return base_formats
    if choice in render.FORMAT_DIMENSIONS:
        return [choice]
    raise ValueError(f"Unsupported formats option '{choice}'. Expected one of {list(FORMAT_CHOICES)}")


def _profile_for_format(fmt: str, mode: str = "trading") -> str:
    if mode == "podcast":
        return "podcast"
    return "yt_talk" if fmt == "yt_talk" else "short_form"


def format_youtube_chapters(chapters: list[dict[str, Any]]) -> list[str]:
    """Format chapters as copy-paste YouTube timestamp lines."""
    lines: list[str] = []
    for ch in chapters or []:
        if not isinstance(ch, dict):
            continue
        sec = max(0, int(round(float(ch.get("start", 0)))))
        label = str(ch.get("label") or "Section").strip()
        hours, rem = divmod(sec, 3600)
        mins, secs = divmod(rem, 60)
        ts = f"{hours}:{mins:02d}:{secs:02d}" if hours else f"{mins:02d}:{secs:02d}"
        lines.append(f"{ts} {label}")
    return lines


def write_report(
    report_path: Path,
    episode_id: str,
    title: str,
    mode: str,
    dry_run: bool,
    source_desc: str,
    probe_meta: dict[str, Any] | None,
    edl_paths: list[str],
    caption_files: list[str],
    broll_assets: list[dict[str, Any]],
    outputs: list[dict[str, Any]],
    qc_results: list[dict[str, Any]],
    chapters: list[dict[str, Any]],
    warnings: list[str],
    blocked: list[dict[str, str]],
    style_name: str = "lesson",
    music_note: str = "",
    sfx_note: str = "",
    caption_language: str = captions.DEFAULT_CAPTION_LANGUAGE,
    caption_font: str = captions.FONT_LATIN,
    detected_language: str = "unknown",
    language_probability: float = 0.0,
    caption_line_count: int = 0,
    dialogue_count: int = 0,
    words_json_path: str = "",
    edit_plan_summary: dict[str, Any] | None = None,
    formats_label: str = DEFAULT_FORMATS_ARG,
    silence_stats: list[dict[str, Any]] | None = None,
    caption_versions: dict[str, str] | None = None,
    suspect_repeats: list[dict[str, Any]] | None = None,
    timings: dict[str, float] | None = None,
    audio_clean_mode: str = audio_clean.DEFAULT_AUDIO_CLEAN_MODE,
    retake_flags: list[dict[str, Any]] | None = None,
    stuck_word_warnings: list[dict[str, Any]] | None = None,
    face_note: str = "",
    ab_audio_path: str = "",
) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    status = "DRY_RUN" if dry_run else ("BLOCKED" if blocked else "OK")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    lines = [
        f"# Episode Report: `{episode_id}`",
        "",
        f"- **Title:** {title}",
        f"- **Style Preset:** `{style_name}`",
        f"- **Preset Mode:** `{mode}`",
        f"- **Target Formats:** `{formats_label}`",
        f"- **Caption Language:** `{caption_language}` (font: `{caption_font}`)",
        f"- **Detected Speech Language:** `{detected_language}` (prob={language_probability:.2f})",
        f"- **Caption Line Count:** `{caption_line_count}` phrases / `{dialogue_count}` ASS dialogue events",
        f"- **Audio Clean Mode:** `{audio_clean_mode}` (48 kHz AAC)",
        f"- **Face Tracking:** {face_note or 'Not run (dry-run or skipped)'}",
        f"- **Run Mode:** {'dry-run' if dry_run else 'render'}",
        f"- **Status:** `{status}`",
        f"- **Timestamp:** {now}",
        f"- **Source:** `{source_desc}`",
        f"- **SFX Mixing:** {sfx_note or 'Skipped'}",
        f"- **Background Music:** {music_note or 'Skipped'}",
        *([f"- **A/B Audio Snippet:** `{ab_audio_path}`"] if ab_audio_path else []),
        "",
        "## Timing",
        f"- `{format_timing_line(timings or {})}`" if timings else "- Not measured (dry-run).",
        "",
        "## Media Probe",
    ]
    if probe_meta:
        lines.append(
            f"- {probe_meta['width']}x{probe_meta['height']} | {probe_meta['fps']} fps | "
            f"{probe_meta['duration']}s | audio={probe_meta['has_audio']} | rotation={probe_meta['rotation']}"
        )
    else:
        lines.append("- Not probed (dry-run or source unavailable).")

    lines.extend(["", "## Silence Cutting"])
    if silence_stats:
        for st in silence_stats:
            mv = f"{st['mean_volume_db']:.1f} dB" if st.get("mean_volume_db") is not None else "n/a"
            lines.append(
                f"- **`{st['profile']}`**: silences=`{st['silence_count']}` | "
                f"removed_duration=`{st['removed_duration']:.2f}s` | "
                f"effective_noise_db=`{st['effective_noise_db']}` dB | "
                f"mean_volume=`{mv}` | adaptive_retry=`{st['adaptive_retry']}`"
            )
    else:
        lines.append("- Not run (dry-run or no audio).")

    lines.extend(["", "## AI Director Plan"])
    if edit_plan_summary:
        plan = edit_plan_summary.get("plan") or {}
        plan_path = edit_plan_summary.get("path") or "(in-memory preview)"
        lines.extend([
            f"- **Planner:** `{plan.get('planner', 'local_fallback')}` (`{plan.get('model', 'n/a')}`)",
            f"- **Cleaned Captions Count:** `{len(plan.get('cleaned_captions') or [])}`",
            f"- **Edit Plan JSON:** `{plan_path}`",
            f"- **Note:** {plan.get('note', '')}",
            f"- **Counts:** zooms={len(plan.get('zooms') or [])}, "
            f"visual_cues={len(plan.get('visual_cues') or [])}, "
            f"callouts={len(plan.get('callouts') or [])}, "
            f"sfx_cues={len(plan.get('sfx_cues') or [])}, "
            f"retake_cuts={len(plan.get('retake_cuts') or [])}, "
            f"viral_clips={len(plan.get('viral_clips') or [])}",
        ])
    else:
        lines.append("- Not generated.")

    lines.extend(["", "## EDL Files"])
    lines.extend(f"- `{p}`" for p in edl_paths) if edl_paths else lines.append("- None generated.")

    lines.extend(["", "## Captions (SRT / ASS / Words JSON)"])
    if caption_versions:
        lines.append(
            f"- **Package Versions:** `faster-whisper={caption_versions.get('faster-whisper', '?')}`, "
            f"`av={caption_versions.get('av', '?')}`"
        )
    if words_json_path:
        lines.append(f"- `{words_json_path}`")
    if caption_files:
        lines.extend(f"- `{p}`" for p in caption_files)
    elif not words_json_path and not caption_versions:
        lines.append("- None generated.")
    if suspect_repeats:
        lines.append(f"- **Suspect Repeated Segments ({len(suspect_repeats)}):**")
        for rep in suspect_repeats:
            lines.append(
                f"  - `\"{rep['text']}\"` at `{rep['prev_start']}s` and `{rep['start']}s` (gap=`{rep['gap']}s`)"
            )
    if stuck_word_warnings:
        lines.append(f"- **Stuck Raw Words > 3.0s ({len(stuck_word_warnings)}):**")
        for sw in stuck_word_warnings:
            lines.append(
                f"  - `\"{sw['word']}\"` at `{sw['start']}s–{sw['end']}s` (`{sw['duration']}s`, clamped)"
            )
    if retake_flags:
        lines.append(f"- **Retake Diagnostics — Repeated 3-Word Phrases <= 8.0s ({len(retake_flags)}):**")
        for rf in retake_flags:
            lines.append(
                f"  - `\"{rf['phrase']}\"` at `{rf['first_start']}s` and `{rf['repeat_start']}s` (gap=`{rf['gap_seconds']}s`)"
            )

    lines.extend(["", "## B-Roll & AI Visual Assets"])
    if broll_assets:
        for asset in broll_assets:
            attr_part = f" — {asset['attribution']}" if asset.get("attribution") else ""
            url_part = f" | {asset['url']}" if asset.get("url") else ""
            layout_part = f", `{asset['layout']}`" if asset.get("layout") else ""
            lines.append(
                f"- **Cue {asset['index']}** (`{asset['start']}s`, `{asset['duration']}s`{layout_part}, "
                f"`{asset['source_type']}`, `{asset['status']}`): {asset.get('license', '')}{attr_part}{url_part}"
            )
    else:
        lines.append("- None.")

    lines.extend(["", "## Outputs"])
    if outputs:
        for item in outputs:
            lines.append(f"- **{item['format']}**: `{item['path']}` (`{item['status']}`)")
    else:
        lines.append("- None.")

    lines.extend(["", "## Automated QC"])
    lines.extend(qc.format_qc_markdown_table(qc_results))

    if mode == "podcast" and chapters:
        yt_lines = format_youtube_chapters(chapters)
        if yt_lines:
            lines.extend(["", "## YouTube Chapters (Copy-Paste)", "```text", *yt_lines, "```"])

    lines.extend(["", "## Warnings"])
    lines.extend(f"- {w}" for w in warnings) if warnings else lines.append("- None.")

    lines.extend(["", "## BLOCKED"])
    if blocked:
        for entry in blocked:
            detail = f" — {entry['detail']}" if entry.get("detail") else ""
            lines.append(f"- **[{entry['stage']}]** {entry['reason']}{detail}")
    else:
        lines.append("- None.")

    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_status(
    status_path: Path,
    episode_id: str,
    mode: str,
    dry_run: bool,
    outputs: list[dict[str, Any]],
    qc_results: list[dict[str, Any]],
    warnings: list[str],
    blocked: list[dict[str, str]],
    style_name: str = "lesson",
    caption_language: str = captions.DEFAULT_CAPTION_LANGUAGE,
    formats_label: str = DEFAULT_FORMATS_ARG,
) -> None:
    """Write a concise root STATUS.md (<20 lines)."""
    status = "DRY_RUN" if dry_run else ("BLOCKED" if blocked else "OK")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    ok_count = sum(1 for o in outputs if o["status"] in {"rendered", "planned"})
    qc_pass = sum(1 for q in qc_results if q.get("overall") == "PASS")
    qc_summary = f"{qc_pass}/{len(qc_results)} PASS" if qc_results else "n/a"
    lines = [
        "# STATUS",
        "",
        f"- **Episode:** `{episode_id}` (`{mode}` / `{style_name}` / `{caption_language}`)",
        f"- **Formats:** `{formats_label}`",
        f"- **Mode:** `{'dry-run' if dry_run else 'render'}`",
        f"- **Result:** `{status}`",
        f"- **Updated:** {now}",
        f"- **Outputs:** {ok_count}/{len(outputs)}",
        f"- **QC:** {qc_summary}",
        f"- **Warnings:** {len(warnings)}",
        f"- **Blocked:** {len(blocked)}",
        f"- **Report:** `out/{episode_id}_REPORT.md`",
    ]
    status_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _clip_overlays_for_duration(assets: list[dict[str, Any]], kept_duration: float) -> list[dict[str, Any]]:
    overlays: list[dict[str, Any]] = []
    for item in assets:
        if item.get("status") != "resolved" or not item.get("path"):
            continue
        start = float(item.get("start", 0.0))
        dur = float(item.get("duration", 0.0))
        if start >= kept_duration or dur <= 0:
            continue
        clamped_dur = min(dur, kept_duration - start)
        if clamped_dur < 0.2:
            continue
        overlays.append({**item, "duration": round(clamped_dur, 3)})
    return overlays


def _apply_style_to_broll_cues(broll_cues: list[dict[str, Any]], style_name: str) -> list[dict[str, Any]]:
    styled: list[dict[str, Any]] = []
    for cue in broll_cues or []:
        if not isinstance(cue, dict):
            continue
        base_q = str(cue.get("query") or cue.get("note") or "").strip()
        updated = dict(cue)
        if base_q:
            updated["query"] = styles.apply_broll_mood(base_q, style_name)
        styled.append(updated)
    return styled


def resolve_spec_broll_cues(
    spec_cues: list[dict[str, Any]] | None,
    video_url: str = "",
    use_spec_broll: bool = False,
) -> tuple[list[dict[str, Any]], bool]:
    """Ignore stale hardcoded template broll_cues when custom --video-url overrides input."""
    cues = list(spec_cues or [])
    if cues and (video_url or "").strip() and not use_spec_broll:
        return [], True
    return cues, False


def _select_hook_text(edit_plan: dict[str, Any], style_name: str, spec_title: str) -> str:
    if style_name not in {"lesson", "motivational"}:
        return ""
    plan_hook = str(edit_plan.get("hook_text") or "").strip()
    if plan_hook:
        return plan_hook[:42]
    callouts = edit_plan.get("callouts") or []
    if callouts and isinstance(callouts[0], dict):
        first_title = str(callouts[0].get("title") or "").strip()
        if first_title:
            return first_title[:42]
    return (spec_title or "").strip()[:42]


def run_batch(
    spec_path: str | Path,
    video_url: str = "",
    local_path: str = "",
    dry_run: bool = False,
    style: str = "",
    formats: str = DEFAULT_FORMATS_ARG,
    caption_language: str = captions.DEFAULT_CAPTION_LANGUAGE,
    use_spec_broll: bool = False,
    audio_clean_mode: str = audio_clean.DEFAULT_AUDIO_CLEAN_MODE,
    ab_audio: bool = False,
    detect_retakes: bool = False,
    whisper_chunks: bool = False,
    music_bed: str = "off",
    bpm: float = bgm.DEFAULT_BPM,
    out_dir: str | Path = "out",
    tmp_dir: str | Path = "tmp",
    status_path: str | Path = "STATUS.md",
) -> int:
    spec = load_spec(spec_path)
    episode_id = str(spec.get("episode_id", "episode_01"))
    mode = str(spec.get("mode", "trading")).strip().lower()
    if mode not in {"trading", "podcast"}:
        mode = "trading"

    default_style = "conversation" if mode == "podcast" else "lesson"
    chosen_style_name = (style or spec.get("style") or default_style).strip().lower()
    style_cfg = styles.get_style(chosen_style_name)
    style_name = style_cfg["name"]

    cap_lang = captions.normalize_caption_language(caption_language)
    cap_font, cap_fonts_dir = captions.resolve_caption_font(cap_lang, prefer_bundled=True)
    clean_mode = audio_clean.normalize_audio_clean_mode(audio_clean_mode)
    music_bed_mode = normalize_music_bed(music_bed)

    title = str(spec.get("title", episode_id))
    force_disclaimer = bool(spec.get("force_disclaimer", False))
    if style_cfg["show_disclaimer"] or force_disclaimer:
        disclaimer = str(spec.get("disclaimer") if "disclaimer" in spec else DEFAULT_DISCLAIMER)
    else:
        disclaimer = ""

    video_grade = str(style_cfg.get("video_grade") or "")
    cap_style = style_cfg["captions"]
    silence_override = style_cfg["silence"]

    chart_crop = str(spec.get("chart_crop", "blur_bg_pad"))
    target_formats = resolve_target_formats(formats, spec.get("target_formats"))
    formats_label = ",".join(target_formats)
    chapters = list(spec.get("chapters") or [])
    raw_broll_cues, skipped_template_broll = resolve_spec_broll_cues(
        spec.get("broll_cues"),
        video_url=video_url,
        use_spec_broll=use_spec_broll,
    )
    broll_cues = _apply_style_to_broll_cues(raw_broll_cues, style_name)

    spec_source = spec.get("source") or {}
    effective_url = (video_url or spec_source.get("video_url") or "").strip()
    effective_local = (local_path or spec_source.get("local_path") or "").strip()
    source_desc = effective_url or effective_local or "(unspecified)"

    music_track = styles.find_music_track(style_name)
    if music_track:
        music_note = f"`{music_track.as_posix()}` (sidechain ducked at -22dB)"
    elif music_bed_mode == "on":
        music_note = f"Procedural NumPy BGM ({bpm:g} BPM, sidechain ducked at -18dB)"
    else:
        music_note = f"Skipped — no MP3/WAV found in `{style_cfg['music_dir']}/` (pass --music-bed on for procedural)"

    sfx_map = render.find_sfx_map()
    if sfx_map:
        sfx_note = f"Available: {', '.join(sorted(sfx_map))} (-14dB via adelay)"
    else:
        sfx_note = f"Skipped — no SFX MP3/WAV found in `{render.DEFAULT_SFX_DIR}/`"

    out_root = Path(out_dir)
    ep_out_dir = out_root / episode_id
    out_root.mkdir(parents=True, exist_ok=True)
    report_path = out_root / f"{episode_id}_REPORT.md"

    warnings: list[str] = []
    if skipped_template_broll:
        msg = "Ignored template spec broll_cues because custom --video-url was supplied (pass --use-spec-broll to include)."
        warnings.append(msg)
        print(f"[visuals] {msg}")

    blocked: list[dict[str, str]] = []
    outputs: list[dict[str, Any]] = []
    edl_paths: list[str] = []
    caption_files: list[str] = []
    broll_assets: list[dict[str, Any]] = []
    qc_results: list[dict[str, Any]] = []
    silence_stats: list[dict[str, Any]] = []
    retake_flags: list[dict[str, Any]] = []
    stuck_word_warnings: list[dict[str, Any]] = []
    face_note = ""
    ab_audio_path = ""
    probe_meta: dict[str, Any] | None = None
    detected_language = "unknown"
    language_probability = 0.0
    caption_line_count = 0
    dialogue_count = 0
    words_json_path = ""
    caption_versions: dict[str, str] | None = None
    edit_plan_summary: dict[str, Any] | None = None

    font_path = render.find_system_font()
    if not font_path and disclaimer.strip():
        warnings.append("No system TTF font detected; disclaimer drawtext will be skipped unless font is installed.")

    if dry_run:
        if not shutil.which("ffmpeg"):
            warnings.append("ffmpeg not found in PATH (acceptable for dry-run; required for rendering).")
        if not shutil.which("ffprobe"):
            warnings.append("ffprobe not found in PATH (acceptable for dry-run; required for probing).")
        if importlib.util.find_spec("faster_whisper") is None:
            warnings.append("faster-whisper not installed (acceptable for dry-run; required for auto-captions).")

        if broll_cues:
            broll_assets, broll_blocked = broll.resolve_broll_cues(
                broll_cues,
                inbox_dir="inbox",
                cache_dir=Path(tmp_dir) / "cache",
                work_dir=Path(tmp_dir) / "broll",
                prefer_vertical=True,
                font_path=font_path,
                dry_run=True,
            )
            blocked.extend(broll_blocked)

        plan_res = director.create_edit_plan(
            words_data=None,
            episode_id=episode_id,
            style_name=style_name,
            caption_language=cap_lang,
            duration=30.0,
            out_dir=None,
            dry_run=True,
        )
        edit_plan_summary = {"plan": plan_res["edit_plan"], "path": "(dry-run preview — not written)"}

        for fmt in target_formats:
            out_file = ep_out_dir / f"{episode_id}_{fmt}.mp4"
            _, fmt_warnings = render.build_video_filter(
                format_name=fmt,
                chart_crop=chart_crop,
                disclaimer=disclaimer,
                font_path=font_path,
                video_grade=video_grade,
            )
            for w in fmt_warnings:
                if w not in warnings:
                    warnings.append(w)
            outputs.append({"format": fmt, "path": str(out_file), "status": "planned"})

        write_report(
            report_path, episode_id, title, mode, True, source_desc, None,
            edl_paths, caption_files, broll_assets, outputs, qc_results,
            chapters, warnings, blocked, style_name=style_name, music_note=music_note,
            sfx_note=sfx_note, caption_language=cap_lang, caption_font=cap_font,
            detected_language=detected_language, language_probability=language_probability,
            caption_line_count=caption_line_count, dialogue_count=dialogue_count,
            words_json_path=words_json_path, edit_plan_summary=edit_plan_summary,
            formats_label=formats_label, silence_stats=silence_stats,
            audio_clean_mode=clean_mode,
        )
        write_status(
            Path(status_path), episode_id, mode, True, outputs, qc_results,
            warnings, blocked, style_name=style_name, caption_language=cap_lang,
            formats_label=formats_label,
        )
        print(
            f"[DRY_RUN] ({mode}/{style_name}/{cap_lang}) Planned {len(outputs)} outputs "
            f"({formats_label}) for {episode_id}. Report: {report_path}"
        )
        return 0

    # Real run: ingest -> probe -> denoised WAV -> adaptive silence_cut -> CFR base render -> Whisper(numpy) -> AI Director -> visuals -> overlay+hook+bar -> SFX -> music -> QC
    ingest_res = ingest.resolve_input(
        local_path=effective_local,
        video_url=effective_url,
        tmp_dir=tmp_dir,
        episode_id=episode_id,
    )
    if not ingest_res["ok"]:
        blocked.extend(ingest_res["blocked"])
        write_report(
            report_path, episode_id, title, mode, False, source_desc, None,
            edl_paths, caption_files, broll_assets, outputs, qc_results,
            chapters, warnings, blocked, style_name=style_name, music_note=music_note,
            sfx_note=sfx_note, caption_language=cap_lang, caption_font=cap_font,
            formats_label=formats_label, silence_stats=silence_stats,
        )
        write_status(
            Path(status_path), episode_id, mode, False, outputs, qc_results,
            warnings, blocked, style_name=style_name, caption_language=cap_lang,
            formats_label=formats_label,
        )
        print(f"[BLOCKED] Ingest failed for {episode_id}. See {report_path}")
        return 0

    source_media = ingest_res["path"]
    probe_res = ingest.probe_media(source_media)
    if not probe_res["ok"]:
        blocked.extend(probe_res["blocked"])
        write_report(
            report_path, episode_id, title, mode, False, source_desc, None,
            edl_paths, caption_files, broll_assets, outputs, qc_results,
            chapters, warnings, blocked, style_name=style_name, music_note=music_note,
            sfx_note=sfx_note, caption_language=cap_lang, caption_font=cap_font,
            formats_label=formats_label, silence_stats=silence_stats,
        )
        write_status(
            Path(status_path), episode_id, mode, False, outputs, qc_results,
            warnings, blocked, style_name=style_name, caption_language=cap_lang,
            formats_label=formats_label,
        )
        print(f"[BLOCKED] Probe failed for {episode_id}. See {report_path}")
        return 0

    probe_meta = probe_res["metadata"]
    duration = float(probe_meta["duration"])
    has_audio = bool(probe_meta["has_audio"])

    # Extract denoised WAV once BEFORE silence detection so room/fan hum doesn't block pause cuts
    run_t0 = time.perf_counter()
    timings: dict[str, float] = {"silence": 0.0, "captions": 0.0, "director": 0.0, "render": 0.0, "qc": 0.0, "total": 0.0}
    suspect_repeats: list[dict[str, Any]] = []

    silence_media = source_media
    if has_audio:
        t0 = time.perf_counter()
        denoised_wav_path = Path(tmp_dir) / "audio" / f"{episode_id}_denoised.wav"
        dw_res = silence_cut.extract_denoised_wav(source_media, denoised_wav_path)
        timings["silence"] += time.perf_counter() - t0
        if dw_res["ok"] and dw_res.get("wav_path"):
            silence_media = dw_res["wav_path"]
            print(f"[silence] Extracted denoised WAV for pause detection: {silence_media}")
        else:
            warnings.append("Denoised WAV extraction failed before silencedetect; falling back to source audio.")
            print("[silence] Denoised WAV extraction failed; using source audio for silencedetect.")

    # Resolve spec B-roll cues per orientation (no blue slate cards, near-black FLUX rejected)
    broll_by_orient: dict[str, list[dict[str, Any]]] = {}
    if broll_cues:
        needed_orients = {"vertical" if fmt in render.CAPTION_BURN_FORMATS else "landscape" for fmt in target_formats}
        for orient in sorted(needed_orients):
            prefer_vert = orient == "vertical"
            w, h = (1080, 1920) if prefer_vert else (1920, 1080)
            assets, br_blocked = broll.resolve_broll_cues(
                broll_cues,
                inbox_dir="inbox",
                cache_dir=Path(tmp_dir) / "cache",
                work_dir=Path(tmp_dir) / "broll" / orient,
                prefer_vertical=prefer_vert,
                width=w,
                height=h,
                font_path=font_path,
                dry_run=False,
            )
            broll_by_orient[orient] = assets
            blocked.extend(br_blocked)
            if orient == "vertical" or not broll_assets:
                broll_assets = assets
            res_cnt = sum(1 for a in assets if a.get("status") == "resolved")
            rej_cnt = sum(1 for a in assets if a.get("source_type") == "rejected_near_black")
            print(f"[visuals] spec_broll orient={orient} resolved={res_cnt} rejected_near_black={rej_cnt} total={len(assets)}")

    edl_cache: dict[str, dict[str, Any]] = {}
    captions_cache: dict[str, dict[str, Any]] = {}
    director_cache: dict[str, dict[str, Any]] = {}
    ai_visuals_cache: dict[tuple[str, str], list[dict[str, Any]]] = {}

    for fmt in target_formats:
        profile_name = _profile_for_format(fmt, mode=mode)
        if profile_name not in edl_cache:
            if has_audio:
                t0 = time.perf_counter()
                sc_res = silence_cut.detect_silences(
                    media_path=silence_media,
                    total_duration=duration,
                    profile_name=profile_name,
                    episode_id=episode_id,
                    profile_override=silence_override,
                    adaptive=True,
                )
                timings["silence"] += time.perf_counter() - t0
                if not sc_res["ok"]:
                    blocked.extend(sc_res["blocked"])
                    outputs.append({"format": fmt, "path": "", "status": "blocked"})
                    print(f"[silence] profile={profile_name} FAILED: {sc_res['blocked'][0]['reason']}")
                    continue
                # Cross-verify against 10 ms RMS quiet frames when numpy + denoised WAV are available
                if Path(silence_media).suffix.lower() == ".wav":
                    rms_sils = silence_cut.rms_silences_from_wav(
                        silence_media,
                        min_silence=float(silence_override["min_silence"]),
                    )
                    if rms_sils is not None:
                        verified_sils = silence_cut.verify_silences_with_rms_and_words(
                            sc_res["silences"],
                            rms_silences=rms_sils,
                            min_silence=float(silence_override["min_silence"]),
                        )
                        if verified_sils != sc_res["silences"]:
                            sc_res["silences"] = verified_sils
                            sc_res["keep_intervals"] = silence_cut.silences_to_keep_intervals(
                                verified_sils,
                                total_duration=duration,
                                pad=float(silence_override["pad"]),
                            )
                            sc_res["edl"] = silence_cut.build_edl_dict(
                                episode_id=episode_id,
                                source_path=str(silence_media),
                                total_duration=duration,
                                profile_name=profile_name,
                                silences=verified_sils,
                                keep_intervals=sc_res["keep_intervals"],
                                profile_override=dict(sc_res["edl"]["profile_settings"]),
                                mean_volume_db=sc_res.get("mean_volume_db"),
                                adaptive_retry=bool(sc_res.get("adaptive_retry")),
                            )
                            sc_res["removed_duration"] = sc_res["edl"]["removed_duration"]
                edl_cache[profile_name] = sc_res
                silence_stats.append({
                    "profile": profile_name,
                    "silence_count": len(sc_res.get("silences") or []),
                    "removed_duration": float(sc_res.get("removed_duration") or 0.0),
                    "effective_noise_db": sc_res.get("effective_noise_db"),
                    "mean_volume_db": sc_res.get("mean_volume_db"),
                    "adaptive_retry": bool(sc_res.get("adaptive_retry")),
                })
                print(
                    f"[silence] profile={profile_name} silences={len(sc_res.get('silences') or [])} "
                    f"removed={sc_res.get('removed_duration', 0.0):.2f}s "
                    f"noise_db={sc_res.get('effective_noise_db')} "
                    f"mean_db={sc_res.get('mean_volume_db')} "
                    f"retry={sc_res.get('adaptive_retry')}"
                )
                if profile_name in {"short_form", "podcast"} or not edl_paths:
                    edl_path = silence_cut.save_edl(sc_res["edl"], out_dir=out_root)
                    edl_paths.append(str(edl_path))
            else:
                keep_intervals = silence_cut.silences_to_keep_intervals([], duration)
                edl = silence_cut.build_edl_dict(
                    episode_id=episode_id,
                    source_path=source_media,
                    total_duration=duration,
                    profile_name=profile_name,
                    silences=[],
                    keep_intervals=keep_intervals,
                    profile_override=silence_override,
                )
                edl_cache[profile_name] = {"ok": True, "keep_intervals": keep_intervals, "edl": edl}
                if not edl_paths:
                    edl_path = silence_cut.save_edl(edl, out_dir=out_root)
                    edl_paths.append(str(edl_path))

        keep_intervals = edl_cache[profile_name]["keep_intervals"]
        kept_duration = sum(e - s for s, e in keep_intervals)
        out_file = ep_out_dir / f"{episode_id}_{fmt}.mp4"
        orient = "vertical" if fmt in render.CAPTION_BURN_FORMATS else "landscape"
        w, h = render.FORMAT_DIMENSIONS[fmt]

        # Render clean silence-cut, denoised, micro-faded CFR 30fps base video (0.0 -> kept_duration)
        base_target = Path(tmp_dir) / "segments" / fmt / "base_concat.mp4"
        t0 = time.perf_counter()
        ren_res = render.render_format(
            source_path=source_media,
            keep_intervals=keep_intervals,
            output_path=base_target,
            format_name=fmt,
            chart_crop=chart_crop,
            disclaimer="",
            tmp_segments_dir=Path(tmp_dir) / "segments",
            has_audio=has_audio,
            font_path=font_path,
            mode=mode,
            video_grade=video_grade,
            fps=render.TARGET_FPS,
        )
        timings["render"] += time.perf_counter() - t0
        for w_msg in ren_res["warnings"]:
            if w_msg not in warnings:
                warnings.append(w_msg)
        if not ren_res["ok"]:
            blocked.extend(ren_res["blocked"])
            outputs.append({"format": fmt, "path": str(out_file), "status": "blocked"})
            continue

        # Optional strong STFT spectral gate (48 kHz NumPy/SciPy) + optional A/B comparison WAV
        if has_audio and clean_mode == "strong":
            strong_target = Path(tmp_dir) / "segments" / fmt / "base_strong.mp4"
            st_res = audio_clean.clean_media_audio_strong(base_target, strong_target, tmp_dir=tmp_dir)
            if st_res["ok"]:
                shutil.copy2(strong_target, base_target)
                print(f"[audio_clean] mode=strong applied on {fmt}")
                if ab_audio and st_res.get("raw_wav") and st_res.get("gated_wav"):
                    try:
                        ab_out = ep_out_dir / f"{episode_id}_ab_audio.wav"
                        audio_clean.create_ab_comparison_wav(st_res["raw_wav"], st_res["gated_wav"], ab_out)
                        ab_audio_path = str(ab_out)
                    except Exception as exc:
                        warnings.append(f"A/B audio snippet skipped: {str(exc)[:120]}")
            elif st_res.get("warning"):
                warnings.append(st_res["warning"])
                print(f"[audio_clean] {st_res['warning']}")
        elif has_audio and ab_audio and silence_media != source_media:
            try:
                raw_ab = Path(tmp_dir) / "audio" / f"{episode_id}_orig_48k.wav"
                clean_ab = Path(tmp_dir) / "audio" / f"{episode_id}_clean_48k.wav"
                ff = shutil.which("ffmpeg")
                if ff:
                    subprocess_ok = True
                    import subprocess as _sp
                    _sp.run(audio_clean.build_extract_48k_wav_cmd(source_media, raw_ab, ffmpeg_bin=ff), capture_output=True, timeout=120)
                    _sp.run(audio_clean.build_extract_48k_wav_cmd(base_target, clean_ab, ffmpeg_bin=ff), capture_output=True, timeout=120)
                    if subprocess_ok and raw_ab.is_file() and clean_ab.is_file():
                        ab_out = ep_out_dir / f"{episode_id}_ab_audio.wav"
                        audio_clean.create_ab_comparison_wav(raw_ab, clean_ab, ab_out)
                        ab_audio_path = str(ab_out)
            except Exception as exc:
                warnings.append(f"A/B audio snippet skipped: {str(exc)[:120]}")

        # Strictly transcribe base_target (already silence-cut & denoised 0.0 -> kept_duration timeline!)
        if has_audio and profile_name not in captions_cache:
            t0 = time.perf_counter()
            cap_res = captions.generate_captions(
                trimmed_media_path=base_target,
                out_dir=ep_out_dir,
                stem=f"{episode_id}_{profile_name}",
                model_size=captions.DEFAULT_MODEL_SIZE,
                tmp_dir=Path(tmp_dir) / "captions",
                max_words=int(cap_style["max_words_per_line"]),
                font_size=int(cap_style["font_size"]),
                active_color=str(cap_style["highlight_color"]),
                uppercase=bool(cap_style["uppercase"]),
                caption_language=cap_lang,
                episode_id=episode_id,
                denoise_audio=False,  # base_target already cleaned with studio polish chain
                whisper_chunks=whisper_chunks,
                prefer_bundled_font=True,
            )
            timings["captions"] += time.perf_counter() - t0
            captions_cache[profile_name] = cap_res
            caption_versions = cap_res.get("versions")
            suspect_repeats = list(cap_res.get("suspect_repeats") or [])
            stuck_word_warnings = list(cap_res.get("stuck_word_warnings") or [])
            warnings.extend(cap_res.get("warnings") or [])
            if cap_res["ok"]:
                detected_language = str(cap_res.get("detected_language") or "unknown")
                language_probability = float(cap_res.get("language_probability") or 0.0)
                if cap_res.get("words_path"):
                    words_json_path = str(cap_res["words_path"])
                if cap_res.get("srt_path") and cap_res["srt_path"] not in caption_files:
                    caption_files.append(cap_res["srt_path"])
                if cap_res.get("ass_path") and cap_res["ass_path"] not in caption_files:
                    caption_files.append(cap_res["ass_path"])
                caption_line_count = int(cap_res.get("caption_line_count") or 0)
                dialogue_count = int(cap_res.get("dialogue_count") or 0)
                if detect_retakes:
                    wd = cap_res.get("words_data") or {}
                    retake_flags = silence_cut.detect_retakes(wd.get("words") or cap_res.get("phrases") or [])
                    if retake_flags:
                        warnings.append(f"Retake diagnostic flagged {len(retake_flags)} repeated 3-word phrase(s) <= 8.0s.")
                last_end = max((p["end"] for p in (cap_res.get("phrases") or [])), default=0.0)
                print(
                    f"[captions] ok=True source=silence_cut({kept_duration:.1f}s) chunks={whisper_chunks} "
                    f"last_end={last_end:.1f}s detected={detected_language} ({language_probability:.2f}) "
                    f"lines={caption_line_count} dialogue={dialogue_count} repeats={len(suspect_repeats)} "
                    f"stuck_gt3s={len(stuck_word_warnings)} font='{cap_font}'"
                )
            else:
                blocked.extend(cap_res.get("blocked") or [])
                err_msg = (cap_res.get("blocked") or [{}])[0].get("detail", "unknown error")
                print(f"[captions] ok=False error={err_msg}")

        # Run bilingual AI Director (Gemini REST + ListModels 404 retry + deterministic ₹0 local fallback)
        if profile_name not in director_cache:
            words_data = (captions_cache.get(profile_name) or {}).get("words_data")
            t0 = time.perf_counter()
            plan_res = director.create_edit_plan(
                words_data=words_data,
                episode_id=episode_id,
                style_name=style_name,
                caption_language=cap_lang,
                duration=kept_duration,
                out_dir=ep_out_dir,
            )
            timings["director"] += time.perf_counter() - t0
            director_cache[profile_name] = plan_res
            warnings.extend(plan_res.get("warnings") or [])
            plan_obj = plan_res["edit_plan"]
            edit_plan_summary = {"plan": plan_obj, "path": plan_res.get("edit_plan_path") or ""}
            cleaned_caps = plan_obj.get("cleaned_captions") or []
            print(
                f"[director] planner={plan_obj.get('planner')} model={plan_obj.get('model')} "
                f"cleaned_captions={len(cleaned_caps)} "
                f"zooms={len(plan_obj.get('zooms') or [])} visuals={len(plan_obj.get('visual_cues') or [])} "
                f"callouts={len(plan_obj.get('callouts') or [])} sfx={len(plan_obj.get('sfx_cues') or [])} "
                f"note={str(plan_obj.get('note') or '')[:140]}"
            )

            # Rebuild SRT/ASS from AI Director's cleaned_captions with transliteration + clamping + wrapping
            if cleaned_caps:
                cleaned_phrases = captions.cleaned_captions_to_phrases(
                    cleaned_caps,
                    max_words=int(cap_style["max_words_per_line"]),
                    caption_language=cap_lang,
                )
                if cleaned_phrases:
                    suspect_repeats = captions.detect_suspect_repeats(cleaned_phrases)
                    srt_p, ass_p = captions.save_captions_files(
                        cleaned_phrases,
                        out_dir=ep_out_dir,
                        stem=f"{episode_id}_{profile_name}",
                        font_name=cap_font,
                        font_size=int(cap_style["font_size"]),
                        active_color=str(cap_style["highlight_color"]),
                        uppercase=bool(cap_style["uppercase"]),
                        caption_language=cap_lang,
                    )
                    if str(srt_p) not in caption_files:
                        caption_files.append(str(srt_p))
                    if str(ass_p) not in caption_files:
                        caption_files.append(str(ass_p))
                    caption_line_count = len(cleaned_phrases)
                    dialogue_count = captions.count_ass_dialogue_lines(ass_p)
                    if profile_name in captions_cache:
                        captions_cache[profile_name]["ass_path"] = str(ass_p)
                        captions_cache[profile_name]["srt_path"] = str(srt_p)
                        captions_cache[profile_name]["phrases"] = cleaned_phrases
                        captions_cache[profile_name]["caption_line_count"] = caption_line_count
                        captions_cache[profile_name]["dialogue_count"] = dialogue_count

        edit_plan = director_cache[profile_name]["edit_plan"]
        zooms = list(edit_plan.get("zooms") or [])
        callouts = list(edit_plan.get("callouts") or [])
        sfx_cues = list(edit_plan.get("sfx_cues") or [])
        hook_badge_text = _select_hook_text(edit_plan, style_name=style_name, spec_title=title)

        # Generate AI visuals matched to edit_plan.json visual_cues (skip cleanly without CF creds or near-black PNG)
        ai_key = (profile_name, orient)
        if ai_key not in ai_visuals_cache:
            ai_assets, ai_blocked = visual_generator.generate_visuals_from_edit_plan(
                edit_plan=edit_plan,
                style_name=style_name,
                width=w,
                height=h,
                fps=render.TARGET_FPS,
                cache_dir=Path(tmp_dir) / "cache",
                work_dir=Path(tmp_dir) / "ai_visuals" / orient,
            )
            ai_visuals_cache[ai_key] = ai_assets
            blocked.extend(ai_blocked)
            if ai_assets:
                broll_assets.extend(ai_assets)
                res_cnt = sum(1 for a in ai_assets if a.get("status") == "resolved")
                rej_cnt = sum(1 for a in ai_assets if a.get("source_type") == "rejected_near_black")
                skip_cnt = sum(1 for a in ai_assets if a.get("status") == "skipped")
                print(
                    f"[visuals] ai_visuals orient={orient} resolved={res_cnt} "
                    f"skipped={skip_cnt} rejected_near_black={rej_cnt} total={len(ai_assets)}"
                )
            else:
                print(f"[visuals] ai_visuals orient={orient} none requested")

        combined_visuals = list(broll_by_orient.get(orient, [])) + list(ai_visuals_cache.get(ai_key, []))
        fmt_overlays = _clip_overlays_for_duration(combined_visuals, kept_duration)

        ass_to_burn: str | None = None
        if fmt in render.CAPTION_BURN_FORMATS and profile_name in captions_cache:
            c_res = captions_cache[profile_name]
            if c_res.get("ok") and c_res.get("phrases") and c_res.get("ass_path"):
                ass_to_burn = c_res["ass_path"]

        t0 = time.perf_counter()
        # Hair-safe 2 fps OpenCV face tracking for punch-in zoom framing (graceful fallback without cv2)
        face_box: dict[str, float] | None = None
        if zooms:
            f_res = faces.detect_speaker_face(base_target)
            face_box = f_res.get("face_box")
            face_note = f"ok={f_res['ok']} center={f_res['center']} hits={f_res['kept_hits']}/{f_res['hits']} ({f_res['reason']})"
            print(f"[faces] {face_note}")

        # Fast segment-level static crop+scale zooms (zero slow talking-head zoompan)
        post_input_video = base_target
        if zooms:
            zoomed_target = Path(tmp_dir) / "segments" / fmt / "zoomed_concat.mp4"
            z_res = render.apply_segment_zooms(
                base_video_path=base_target,
                output_path=zoomed_target,
                format_name=fmt,
                zooms=zooms,
                total_duration=kept_duration,
                tmp_dir=tmp_dir,
                has_audio=has_audio,
                fps=render.TARGET_FPS,
                face_box=face_box,
            )
            if z_res["ok"] and not z_res.get("skipped"):
                post_input_video = zoomed_target
            elif not z_res["ok"]:
                blocked.extend(z_res["blocked"])
                warnings.append(f"Skipped fast segment zooms for {fmt} after FFmpeg error.")

        need_post_pass = (
            bool(fmt_overlays)
            or bool(callouts)
            or bool(ass_to_burn)
            or bool(disclaimer.strip())
            or bool(hook_badge_text)
            or kept_duration > 0.2
        )
        if need_post_pass:
            ov_res = render.apply_post_overlays(
                base_video_path=post_input_video,
                output_path=out_file,
                format_name=fmt,
                broll_overlays=fmt_overlays,
                ass_path=ass_to_burn,
                disclaimer=disclaimer,
                font_path=font_path,
                callouts=callouts,
                fonts_dir=cap_fonts_dir if cap_fonts_dir else None,
                has_audio=has_audio,
                fps=render.TARGET_FPS,
                duration_seconds=kept_duration,
                hook_text=hook_badge_text,
            )
            if not ov_res["ok"]:
                blocked.extend(ov_res["blocked"])
                out_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(post_input_video, out_file)
                warnings.append(f"Used base concat output for {fmt} after overlay/caption failure.")
        else:
            out_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(post_input_video, out_file)

        # Optional SFX mixing at edit_plan sfx_cues (-14dB adelay, normalize=0)
        if has_audio and sfx_cues and sfx_map:
            pre_sfx = Path(tmp_dir) / "segments" / fmt / "pre_sfx.mp4"
            shutil.copy2(out_file, pre_sfx)
            sfx_res = render.mix_sfx_cues(pre_sfx, sfx_cues, out_file)
            if not sfx_res["ok"]:
                blocked.extend(sfx_res["blocked"])
                shutil.copy2(pre_sfx, out_file)
                warnings.append(f"Skipped SFX mix for {fmt} after FFmpeg error.")
                print(f"[sfx] format={fmt} failed; skipped cleanly")
            elif not sfx_res.get("skipped"):
                sfx_note = f"Mixed {sfx_res.get('mixed_count', 0)} cues (-14dB via adelay)"
                print(f"[sfx] format={fmt} mixed={sfx_res.get('mixed_count', 0)} cues from assets/sfx/")
            else:
                print(f"[sfx] format={fmt} skipped (no matching cues)")
        else:
            print(f"[sfx] format={fmt} skipped (audio={has_audio}, cues={len(sfx_cues)}, files={len(sfx_map)})")

        # Optional background music mixing (real track in assets/music/ or procedural NumPy BGM at --music-bed on)
        effective_music_track = music_track
        effective_music_db = -22.0
        if not effective_music_track and music_bed_mode == "on" and has_audio:
            proc_bgm_path = Path(tmp_dir) / "audio" / f"{episode_id}_bgm_{int(round(bpm))}bpm.wav"
            bgm_res = bgm.generate_bgm_wav(proc_bgm_path, duration=max(1.0, kept_duration), bpm=bpm)
            if bgm_res["ok"] and bgm_res.get("path"):
                effective_music_track = Path(bgm_res["path"])
                effective_music_db = -18.0
                print(f"[bgm] generated procedural 48kHz WAV ({bgm_res['bpm']:g} BPM, peak={bgm_res['peak']})")
            elif bgm_res.get("warning"):
                warnings.append(bgm_res["warning"])

        if effective_music_track and has_audio:
            pre_music = Path(tmp_dir) / "segments" / fmt / "pre_music.mp4"
            shutil.copy2(out_file, pre_music)
            mix_res = render.mix_background_music(
                pre_music,
                effective_music_track,
                out_file,
                music_volume_db=effective_music_db,
            )
            if not mix_res["ok"]:
                blocked.extend(mix_res["blocked"])
                shutil.copy2(pre_music, out_file)
                warnings.append(f"Skipped music mix for {fmt} after FFmpeg error.")
        timings["render"] += time.perf_counter() - t0

        outputs.append({"format": fmt, "path": str(out_file), "status": "rendered"})

        # Automated QC + IG safe-zone/caption/SFX preflight + lightweight 4x2 contact sheet
        t0 = time.perf_counter()
        cap_phrases = (captions_cache.get(profile_name) or {}).get("phrases")
        preflight = qc.evaluate_caption_and_sfx_preflight(
            phrases=cap_phrases if fmt in render.CAPTION_BURN_FORMATS else None,
            caption_language=cap_lang,
            edit_plan=edit_plan,
            sfx_cues=sfx_cues,
        )
        preview_png = ep_out_dir / f"{episode_id}_{fmt}_preview.png"
        qc_res = qc.run_qc_and_preview(
            video_path=out_file,
            format_name=fmt,
            preview_png=preview_png,
            expected_audio=has_audio,
            expected_duration=kept_duration,
            preflight_checks=preflight,
        )
        timings["qc"] += time.perf_counter() - t0
        blocked.extend(qc_res.pop("blocked", []))
        qc_results.append(qc_res)

    timings["total"] = time.perf_counter() - run_t0
    print(format_timing_line(timings))
    if qc_results:
        print(qc.format_check_summary(qc_results))

    write_report(
        report_path, episode_id, title, mode, False, source_desc, probe_meta,
        edl_paths, caption_files, broll_assets, outputs, qc_results,
        chapters, warnings, blocked, style_name=style_name, music_note=music_note,
        sfx_note=sfx_note, caption_language=cap_lang, caption_font=cap_font,
        detected_language=detected_language, language_probability=language_probability,
        caption_line_count=caption_line_count, dialogue_count=dialogue_count,
        words_json_path=words_json_path, edit_plan_summary=edit_plan_summary,
        formats_label=formats_label, silence_stats=silence_stats,
        caption_versions=caption_versions, suspect_repeats=suspect_repeats,
        timings=timings, audio_clean_mode=clean_mode, retake_flags=retake_flags,
        stuck_word_warnings=stuck_word_warnings, face_note=face_note,
        ab_audio_path=ab_audio_path,
    )
    write_status(
        Path(status_path), episode_id, mode, False, outputs, qc_results,
        warnings, blocked, style_name=style_name, caption_language=cap_lang,
        formats_label=formats_label,
    )
    print(f"[DONE] ({mode}/{style_name}/{cap_lang}) Report: {report_path} | Blocked: {len(blocked)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="₹0 / $0 cloud-only Tamil/English/Tanglish video-editing agent")
    parser.add_argument("--spec", default="specs/episode_01.json", help="Path to episode spec JSON")
    parser.add_argument("--video-url", default="", help="Override source video URL (Google Drive or direct)")
    parser.add_argument("--local-path", default="", help="Override local source video path")
    parser.add_argument(
        "--style",
        type=_argparse_style,
        default=None,
        choices=list(styles.STYLE_NAMES),
        help="One-tap style preset override (lesson, motivational, emotional, update, conversation; empty defaults to lesson)",
    )
    parser.add_argument(
        "--formats",
        default=DEFAULT_FORMATS_ARG,
        choices=list(FORMAT_CHOICES),
        help="Target output formats (reel_9x16, yt_short, yt_talk, or all; default: reel_9x16)",
    )
    parser.add_argument(
        "--caption-language",
        default=captions.DEFAULT_CAPTION_LANGUAGE,
        choices=list(captions.CAPTION_LANGUAGES),
        help="Output caption language (tanglish, english, or tamil; default: tanglish)",
    )
    parser.add_argument(
        "--audio-clean-mode",
        default=audio_clean.DEFAULT_AUDIO_CLEAN_MODE,
        choices=list(audio_clean.AUDIO_CLEAN_MODES),
        help="Voice cleanup mode: light (EQ/de-ess FFmpeg chain) or strong (48kHz STFT spectral gate + polish)",
    )
    parser.add_argument(
        "--ab-audio",
        action="store_true",
        help="Emit an original-vs-cleaned WAV snippet in out/<episode_id>/ for headphone spot-checking",
    )
    parser.add_argument(
        "--detect-retakes",
        action="store_true",
        help="Report-only diagnostic flagging repeated 3-word phrases occurring within 8.0s",
    )
    parser.add_argument(
        "--whisper-chunks",
        action="store_true",
        help="Transcribe in 4.0s overlapping windows (0.5s overlap, language=None per chunk in tanglish mode)",
    )
    parser.add_argument(
        "--music-bed",
        type=_argparse_music_bed,
        default=DEFAULT_MUSIC_BED,
        choices=list(MUSIC_BED_CHOICES),
        help="Enable procedural 48kHz NumPy background music bed when assets/music/<style>/ is empty (default: off; accepts off/on or false/true)",
    )
    parser.add_argument(
        "--bpm",
        type=float,
        default=bgm.DEFAULT_BPM,
        help="Tempo BPM for procedural NumPy background music bed (default: 92)",
    )
    parser.add_argument(
        "--use-spec-broll",
        action="store_true",
        help="Keep template spec broll_cues even when a custom --video-url override is supplied",
    )
    parser.add_argument("--dry-run", action="store_true", help="Plan outputs and write report without rendering")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return run_batch(
        spec_path=args.spec,
        video_url=args.video_url,
        local_path=args.local_path,
        dry_run=args.dry_run,
        style=args.style or "",
        formats=args.formats,
        caption_language=args.caption_language,
        use_spec_broll=args.use_spec_broll,
        audio_clean_mode=args.audio_clean_mode,
        ab_audio=args.ab_audio,
        detect_retakes=args.detect_retakes,
        whisper_chunks=args.whisper_chunks,
        music_bed=args.music_bed,
        bpm=args.bpm,
    )


if __name__ == "__main__":
    sys.exit(main())
