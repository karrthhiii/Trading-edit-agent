#!/usr/bin/env python3
"""Batch orchestrator for the ₹0 / $0 cloud-only trading video-editing agent."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pipeline import ingest, render, silence_cut

DEFAULT_DISCLAIMER = "Educational commentary only. Not financial advice."


def load_spec(spec_path: str | Path) -> dict[str, Any]:
    path = Path(spec_path)
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Spec must be a JSON object: {path}")
    return data


def _profile_for_format(fmt: str) -> str:
    return "yt_talk" if fmt == "yt_talk" else "short_form"


def write_report(
    report_path: Path,
    episode_id: str,
    title: str,
    dry_run: bool,
    source_desc: str,
    probe_meta: dict[str, Any] | None,
    edl_paths: list[str],
    outputs: list[dict[str, Any]],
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
        f"- **Mode:** {'dry-run' if dry_run else 'render'}",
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
    if edl_paths:
        lines.extend(f"- `{p}`" for p in edl_paths)
    else:
        lines.append("- None generated.")

    lines.extend(["", "## Outputs"])
    if outputs:
        for item in outputs:
            lines.append(f"- **{item['format']}**: `{item['path']}` (`{item['status']}`)")
    else:
        lines.append("- None.")

    lines.extend(["", "## Warnings"])
    if warnings:
        lines.extend(f"- {w}" for w in warnings)
    else:
        lines.append("- None.")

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
    dry_run: bool,
    outputs: list[dict[str, Any]],
    warnings: list[str],
    blocked: list[dict[str, str]],
) -> None:
    """Write a concise root STATUS.md (<20 lines)."""
    status = "DRY_RUN" if dry_run else ("BLOCKED" if blocked else "OK")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    ok_count = sum(1 for o in outputs if o["status"] in {"rendered", "planned"})
    lines = [
        "# STATUS",
        "",
        f"- **Episode:** `{episode_id}`",
        f"- **Mode:** `{'dry-run' if dry_run else 'render'}`",
        f"- **Result:** `{status}`",
        f"- **Updated:** {now}",
        f"- **Outputs:** {ok_count}/{len(outputs)}",
        f"- **Warnings:** {len(warnings)}",
        f"- **Blocked:** {len(blocked)}",
        f"- **Report:** `out/{episode_id}_REPORT.md`",
    ]
    status_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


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
    title = str(spec.get("title", episode_id))
    disclaimer = str(spec.get("disclaimer", DEFAULT_DISCLAIMER))
    chart_crop = str(spec.get("chart_crop", "blur_bg_pad"))
    target_formats = list(spec.get("target_formats") or ["reel_9x16", "yt_short", "yt_talk"])

    spec_source = spec.get("source") or {}
    effective_url = (video_url or spec_source.get("video_url") or "").strip()
    effective_local = (local_path or spec_source.get("local_path") or "").strip()
    source_desc = effective_url or effective_local or "(unspecified)"

    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    report_path = out_root / f"{episode_id}_REPORT.md"

    warnings: list[str] = []
    blocked: list[dict[str, str]] = []
    outputs: list[dict[str, Any]] = []
    edl_paths: list[str] = []
    probe_meta: dict[str, Any] | None = None

    font_path = render.find_system_font()
    if not font_path:
        warnings.append("No system TTF font detected; disclaimer drawtext will be skipped unless font is installed.")

    if dry_run:
        if not shutil.which("ffmpeg"):
            warnings.append("ffmpeg not found in PATH (acceptable for dry-run; required for rendering).")
        if not shutil.which("ffprobe"):
            warnings.append("ffprobe not found in PATH (acceptable for dry-run; required for probing).")

        for fmt in target_formats:
            out_file = out_root / episode_id / f"{episode_id}_{fmt}.mp4"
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

        write_report(report_path, episode_id, title, True, source_desc, None, edl_paths, outputs, warnings, blocked)
        write_status(Path(status_path), episode_id, True, outputs, warnings, blocked)
        print(f"[DRY_RUN] Planned {len(outputs)} outputs for {episode_id}. Report: {report_path}")
        return 0

    # Real run: ingest -> probe -> silence_cut -> render
    ingest_res = ingest.resolve_input(
        local_path=effective_local,
        video_url=effective_url,
        tmp_dir=tmp_dir,
        episode_id=episode_id,
    )
    if not ingest_res["ok"]:
        blocked.extend(ingest_res["blocked"])
        write_report(report_path, episode_id, title, False, source_desc, None, edl_paths, outputs, warnings, blocked)
        write_status(Path(status_path), episode_id, False, outputs, warnings, blocked)
        print(f"[BLOCKED] Ingest failed for {episode_id}. See {report_path}")
        return 0

    source_media = ingest_res["path"]
    probe_res = ingest.probe_media(source_media)
    if not probe_res["ok"]:
        blocked.extend(probe_res["blocked"])
        write_report(report_path, episode_id, title, False, source_desc, None, edl_paths, outputs, warnings, blocked)
        write_status(Path(status_path), episode_id, False, outputs, warnings, blocked)
        print(f"[BLOCKED] Probe failed for {episode_id}. See {report_path}")
        return 0

    probe_meta = probe_res["metadata"]
    duration = float(probe_meta["duration"])
    has_audio = bool(probe_meta["has_audio"])

    edl_cache: dict[str, dict[str, Any]] = {}
    for fmt in target_formats:
        profile_name = _profile_for_format(fmt)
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
                if profile_name == "short_form" or not edl_paths:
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
        out_file = out_root / episode_id / f"{episode_id}_{fmt}.mp4"
        ren_res = render.render_format(
            source_path=source_media,
            keep_intervals=keep_intervals,
            output_path=out_file,
            format_name=fmt,
            chart_crop=chart_crop,
            disclaimer=disclaimer,
            tmp_segments_dir=Path(tmp_dir) / "segments",
            has_audio=has_audio,
            font_path=font_path,
        )
        for w in ren_res["warnings"]:
            if w not in warnings:
                warnings.append(w)
        if ren_res["ok"]:
            outputs.append({"format": fmt, "path": str(out_file), "status": "rendered"})
        else:
            blocked.extend(ren_res["blocked"])
            outputs.append({"format": fmt, "path": str(out_file), "status": "blocked"})

    write_report(report_path, episode_id, title, False, source_desc, probe_meta, edl_paths, outputs, warnings, blocked)
    write_status(Path(status_path), episode_id, False, outputs, warnings, blocked)
    print(f"[DONE] Report: {report_path} | Blocked: {len(blocked)}")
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
