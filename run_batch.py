#!/usr/bin/env python3
"""Batch orchestrator for the ₹0 / $0 cloud-only trading & podcast video-editing agent."""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pipeline import broll, captions, ingest, qc, render, silence_cut

DEFAULT_DISCLAIMER = "Educational commentary only. Not financial advice."


def load_spec(spec_path: str | Path) -> dict[str, Any]:
    path = Path(spec_path)
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Spec must be a JSON object: {path}")
    return data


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
) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    status = "DRY_RUN" if dry_run else ("BLOCKED" if blocked else "OK")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    lines = [
        f"# Episode Report: `{episode_id}`",
        "",
        f"- **Title:** {title}",
        f"- **Preset Mode:** `{mode}`",
        f"- **Run Mode:** {'dry-run' if dry_run else 'render'}",
        f"- **Status:** `{status}`",
        f"- **Timestamp:** {now}",
        f"- **Source:** `{source_desc}`",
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

    lines.extend(["", "## EDL Files"])
    lines.extend(f"- `{p}`" for p in edl_paths) if edl_paths else lines.append("- None generated.")

    lines.extend(["", "## Captions (SRT / ASS)"])
    lines.extend(f"- `{p}`" for p in caption_files) if caption_files else lines.append("- None generated.")

    lines.extend(["", "## B-Roll Assets & Licenses"])
    if broll_assets:
        for asset in broll_assets:
            attr_part = f" — {asset['attribution']}" if asset.get("attribution") else ""
            url_part = f" | {asset['url']}" if asset.get("url") else ""
            lines.append(
                f"- **Cue {asset['index']}** (`{asset['start']}s`, `{asset['duration']}s`, `{asset['source_type']}`, "
                f"`{asset['status']}`): {asset.get('license', '')}{attr_part}{url_part}"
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
        f"- **Episode:** `{episode_id}` (`{mode}`)",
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


def _clip_broll_for_duration(assets: list[dict[str, Any]], kept_duration: float) -> list[dict[str, Any]]:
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


def run_batch(
    spec_path: str | Path,
    video_url: str = "",
    local_path: str = "",
    dry_run: bool = False,
    out_dir: str | Path = "out",
    tmp_dir: str | Path = "tmp",
    status_path: str | Path = "STATUS.md",
) -> int:
    spec = load_spec(spec_path)
    episode_id = str(spec.get("episode_id", "episode_01"))
    mode = str(spec.get("mode", "trading")).strip().lower()
    if mode not in {"trading", "podcast"}:
        mode = "trading"

    title = str(spec.get("title", episode_id))
    if "disclaimer" in spec:
        disclaimer = str(spec.get("disclaimer") or "")
    else:
        disclaimer = "" if mode == "podcast" else DEFAULT_DISCLAIMER

    chart_crop = str(spec.get("chart_crop", "blur_bg_pad"))
    target_formats = list(spec.get("target_formats") or ["reel_9x16", "yt_short", "yt_talk"])
    chapters = list(spec.get("chapters") or [])
    broll_cues = list(spec.get("broll_cues") or [])

    spec_source = spec.get("source") or {}
    effective_url = (video_url or spec_source.get("video_url") or "").strip()
    effective_local = (local_path or spec_source.get("local_path") or "").strip()
    source_desc = effective_url or effective_local or "(unspecified)"

    out_root = Path(out_dir)
    ep_out_dir = out_root / episode_id
    out_root.mkdir(parents=True, exist_ok=True)
    report_path = out_root / f"{episode_id}_REPORT.md"

    warnings: list[str] = []
    blocked: list[dict[str, str]] = []
    outputs: list[dict[str, Any]] = []
    edl_paths: list[str] = []
    caption_files: list[str] = []
    broll_assets: list[dict[str, Any]] = []
    qc_results: list[dict[str, Any]] = []
    probe_meta: dict[str, Any] | None = None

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

        for fmt in target_formats:
            out_file = ep_out_dir / f"{episode_id}_{fmt}.mp4"
            _, fmt_warnings = render.build_video_filter(
                format_name=fmt,
                chart_crop=chart_crop,
                disclaimer=disclaimer,
                font_path=font_path,
            )
            for w in fmt_warnings:
                if w not in warnings:
                    warnings.append(w)
            outputs.append({"format": fmt, "path": str(out_file), "status": "planned"})

        write_report(
            report_path, episode_id, title, mode, True, source_desc, None,
            edl_paths, caption_files, broll_assets, outputs, qc_results,
            chapters, warnings, blocked,
        )
        write_status(Path(status_path), episode_id, mode, True, outputs, qc_results, warnings, blocked)
        print(f"[DRY_RUN] ({mode}) Planned {len(outputs)} outputs for {episode_id}. Report: {report_path}")
        return 0

    # Real run: ingest -> probe -> silence_cut -> base render -> captions (post-cut) -> overlay -> QC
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
            chapters, warnings, blocked,
        )
        write_status(Path(status_path), episode_id, mode, False, outputs, qc_results, warnings, blocked)
        print(f"[BLOCKED] Ingest failed for {episode_id}. See {report_path}")
        return 0

    source_media = ingest_res["path"]
    probe_res = ingest.probe_media(source_media)
    if not probe_res["ok"]:
        blocked.extend(probe_res["blocked"])
        write_report(
            report_path, episode_id, title, mode, False, source_desc, None,
            edl_paths, caption_files, broll_assets, outputs, qc_results,
            chapters, warnings, blocked,
        )
        write_status(Path(status_path), episode_id, mode, False, outputs, qc_results, warnings, blocked)
        print(f"[BLOCKED] Probe failed for {episode_id}. See {report_path}")
        return 0

    probe_meta = probe_res["metadata"]
    duration = float(probe_meta["duration"])
    has_audio = bool(probe_meta["has_audio"])

    # Resolve B-roll cues per orientation (vertical vs landscape) once
    broll_by_orient: dict[str, list[dict[str, Any]]] = {}
    if broll_cues:
        needed_orients = set()
        for fmt in target_formats:
            needed_orients.add("vertical" if fmt in render.CAPTION_BURN_FORMATS else "landscape")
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

    edl_cache: dict[str, dict[str, Any]] = {}
    captions_cache: dict[str, dict[str, Any]] = {}

    for fmt in target_formats:
        profile_name = _profile_for_format(fmt, mode=mode)
        if profile_name not in edl_cache:
            if has_audio:
                sc_res = silence_cut.detect_silences(
                    media_path=source_media,
                    total_duration=duration,
                    profile_name=profile_name,
                    episode_id=episode_id,
                )
                if not sc_res["ok"]:
                    blocked.extend(sc_res["blocked"])
                    outputs.append({"format": fmt, "path": "", "status": "blocked"})
                    continue
                edl_cache[profile_name] = sc_res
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
                )
                edl_cache[profile_name] = {"ok": True, "keep_intervals": keep_intervals, "edl": edl}
                if not edl_paths:
                    edl_path = silence_cut.save_edl(edl, out_dir=out_root)
                    edl_paths.append(str(edl_path))

        keep_intervals = edl_cache[profile_name]["keep_intervals"]
        kept_duration = sum(e - s for s, e in keep_intervals)
        out_file = ep_out_dir / f"{episode_id}_{fmt}.mp4"
        orient = "vertical" if fmt in render.CAPTION_BURN_FORMATS else "landscape"
        fmt_broll = _clip_broll_for_duration(broll_by_orient.get(orient, []), kept_duration)

        need_caption_gen = has_audio and (fmt in render.CAPTION_BURN_FORMATS) and (profile_name not in captions_cache)
        need_post_pass = bool(fmt_broll) or (has_audio and fmt in render.CAPTION_BURN_FORMATS)
        base_target = Path(tmp_dir) / "segments" / fmt / "base_concat.mp4" if need_post_pass else out_file

        ren_res = render.render_format(
            source_path=source_media,
            keep_intervals=keep_intervals,
            output_path=base_target,
            format_name=fmt,
            chart_crop=chart_crop,
            disclaimer=disclaimer,
            tmp_segments_dir=Path(tmp_dir) / "segments",
            has_audio=has_audio,
            font_path=font_path,
            mode=mode,
        )
        for w in ren_res["warnings"]:
            if w not in warnings:
                warnings.append(w)
        if not ren_res["ok"]:
            blocked.extend(ren_res["blocked"])
            outputs.append({"format": fmt, "path": str(out_file), "status": "blocked"})
            continue

        # Run Whisper AFTER silence cutting on the trimmed audio for zero timestamp drift
        if need_caption_gen:
            cap_res = captions.generate_captions(
                trimmed_media_path=base_target,
                out_dir=ep_out_dir,
                stem=f"{episode_id}_{profile_name}",
                tmp_dir=Path(tmp_dir) / "captions",
            )
            captions_cache[profile_name] = cap_res
            warnings.extend(cap_res.get("warnings") or [])
            if cap_res["ok"]:
                if cap_res.get("srt_path"):
                    caption_files.append(cap_res["srt_path"])
                if cap_res.get("ass_path"):
                    caption_files.append(cap_res["ass_path"])
            else:
                blocked.extend(cap_res.get("blocked") or [])

        ass_to_burn: str | None = None
        if fmt in render.CAPTION_BURN_FORMATS and profile_name in captions_cache:
            c_res = captions_cache[profile_name]
            if c_res["ok"] and c_res.get("phrases") and c_res.get("ass_path"):
                ass_to_burn = c_res["ass_path"]

        if need_post_pass:
            if fmt_broll or ass_to_burn:
                ov_res = render.apply_post_overlays(
                    base_video_path=base_target,
                    output_path=out_file,
                    format_name=fmt,
                    broll_overlays=fmt_broll,
                    ass_path=ass_to_burn,
                    disclaimer=disclaimer,
                    font_path=font_path,
                )
                if not ov_res["ok"]:
                    blocked.extend(ov_res["blocked"])
                    # Non-blocking fallback: preserve base concat MP4 so output isn't lost
                    shutil.copy2(base_target, out_file)
                    warnings.append(f"Used base concat output for {fmt} after overlay/caption failure.")
            else:
                out_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(base_target, out_file)

        outputs.append({"format": fmt, "path": str(out_file), "status": "rendered"})

        # Automated QC + lightweight 4x2 phone preview contact sheet
        preview_png = ep_out_dir / f"{episode_id}_{fmt}_preview.png"
        qc_res = qc.run_qc_and_preview(
            video_path=out_file,
            format_name=fmt,
            preview_png=preview_png,
            expected_audio=has_audio,
        )
        blocked.extend(qc_res.pop("blocked", []))
        qc_results.append(qc_res)

    write_report(
        report_path, episode_id, title, mode, False, source_desc, probe_meta,
        edl_paths, caption_files, broll_assets, outputs, qc_results,
        chapters, warnings, blocked,
    )
    write_status(Path(status_path), episode_id, mode, False, outputs, qc_results, warnings, blocked)
    print(f"[DONE] ({mode}) Report: {report_path} | Blocked: {len(blocked)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="₹0 / $0 cloud-only batch video-editing agent")
    parser.add_argument("--spec", default="specs/episode_01.json", help="Path to episode spec JSON")
    parser.add_argument("--video-url", default="", help="Override source video URL (Google Drive or direct)")
    parser.add_argument("--local-path", default="", help="Override local source video path")
    parser.add_argument("--dry-run", action="store_true", help="Plan outputs and write report without rendering")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return run_batch(
        spec_path=args.spec,
        video_url=args.video_url,
        local_path=args.local_path,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    sys.exit(main())
