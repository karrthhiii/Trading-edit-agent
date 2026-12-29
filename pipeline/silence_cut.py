"""Pure-Python silence-to-keep interval math and FFmpeg silencedetect runner."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

PROFILES: dict[str, dict[str, float]] = {
    "short_form": {
        "noise_db": -32.0,
        "min_silence": 0.35,
        "pad": 0.08,
    },
    "yt_talk": {
        "noise_db": -35.0,
        "min_silence": 0.70,
        "pad": 0.15,
    },
    "podcast": {
        "noise_db": -36.0,
        "min_silence": 1.2,
        "pad": 0.20,
    },
}

_SILENCE_START_RE = re.compile(r"silence_start:\s*([-+]?\d+(?:\.\d+)?)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*([-+]?\d+(?:\.\d+)?)")


def get_profile(profile_name: str) -> dict[str, float]:
    """Return pacing profile settings by name."""
    if profile_name not in PROFILES:
        raise ValueError(f"Unknown silence profile '{profile_name}'. Expected one of {sorted(PROFILES)}")
    return dict(PROFILES[profile_name])


def parse_silencedetect_log(stderr_text: str, total_duration: float | None = None) -> list[tuple[float, float]]:
    """Parse FFmpeg silencedetect stderr output into (start, end) silence intervals."""
    silences: list[tuple[float, float]] = []
    current_start: float | None = None

    for line in stderr_text.splitlines():
        start_match = _SILENCE_START_RE.search(line)
        if start_match:
            current_start = max(0.0, float(start_match.group(1)))
            continue

        end_match = _SILENCE_END_RE.search(line)
        if end_match and current_start is not None:
            end_val = max(current_start, float(end_match.group(1)))
            silences.append((current_start, end_val))
            current_start = None

    if current_start is not None and total_duration is not None and total_duration > current_start:
        silences.append((current_start, float(total_duration)))

    return silences


def merge_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Sort and merge overlapping or touching (start, end) intervals."""
    valid = sorted((s, e) for s, e in intervals if e > s)
    if not valid:
        return []
    merged: list[tuple[float, float]] = [valid[0]]
    for start, end in valid[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def silences_to_keep_intervals(
    silences: list[tuple[float, float]],
    total_duration: float,
    pad: float = 0.08,
    min_keep: float = 0.05,
) -> list[tuple[float, float]]:
    """Convert silence intervals into padded, merged keep intervals within [0, total_duration]."""
    duration = float(total_duration)
    if duration <= 0:
        return []

    clamped_silences = merge_intervals(
        [(max(0.0, min(duration, s)), max(0.0, min(duration, e))) for s, e in silences]
    )
    if not clamped_silences:
        return [(0.0, round(duration, 4))]

    # Raw speech/keep spans are the complement of silences.
    raw_keeps: list[tuple[float, float]] = []
    cursor = 0.0
    for s_start, s_end in clamped_silences:
        if s_start > cursor:
            raw_keeps.append((cursor, s_start))
        cursor = max(cursor, s_end)
    if cursor < duration:
        raw_keeps.append((cursor, duration))

    # Apply padding outward onto each keep segment, clamp, and merge overlaps.
    pad_val = max(0.0, float(pad))
    padded = [
        (max(0.0, start - pad_val), min(duration, end + pad_val))
        for start, end in raw_keeps
    ]
    merged_keeps = merge_intervals(padded)
    return [
        (round(s, 4), round(e, 4))
        for s, e in merged_keeps
        if (e - s) >= min_keep
    ]


def build_silencedetect_cmd(
    media_path: str | Path,
    profile_name: str = "short_form",
    profile_override: dict[str, float] | None = None,
) -> list[str]:
    """Build the FFmpeg silencedetect command for the chosen pacing profile."""
    profile = dict(profile_override) if profile_override else get_profile(profile_name)
    noise_str = f"{profile['noise_db']:g}dB"
    dur_str = f"{profile['min_silence']:g}"
    return [
        "ffmpeg",
        "-hide_banner",
        "-nostats",
        "-i",
        str(media_path),
        "-af",
        f"silencedetect=noise={noise_str}:d={dur_str}",
        "-f",
        "null",
        "-",
    ]


def build_edl_dict(
    episode_id: str,
    source_path: str,
    total_duration: float,
    profile_name: str,
    silences: list[tuple[float, float]],
    keep_intervals: list[tuple[float, float]],
    profile_override: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Build a serializable EDL JSON dictionary."""
    kept_duration = round(sum(e - s for s, e in keep_intervals), 4)
    profile = dict(profile_override) if profile_override else get_profile(profile_name)
    return {
        "episode_id": episode_id,
        "source_path": source_path,
        "profile": profile_name,
        "profile_settings": profile,
        "source_duration": round(float(total_duration), 4),
        "kept_duration": kept_duration,
        "removed_duration": round(max(0.0, float(total_duration) - kept_duration), 4),
        "silences": [{"start": round(s, 4), "end": round(e, 4)} for s, e in silences],
        "keep_intervals": [{"start": round(s, 4), "end": round(e, 4)} for s, e in keep_intervals],
    }


def save_edl(edl: dict[str, Any], out_dir: str | Path = "out") -> Path:
    """Save EDL JSON to out/<episode_id>/<episode_id>_edl.json."""
    episode_id = edl["episode_id"]
    target_dir = Path(out_dir) / episode_id
    target_dir.mkdir(parents=True, exist_ok=True)
    edl_path = target_dir / f"{episode_id}_edl.json"
    edl_path.write_text(json.dumps(edl, indent=2) + "\n", encoding="utf-8")
    return edl_path


def detect_silences(
    media_path: str | Path,
    total_duration: float,
    profile_name: str = "short_form",
    episode_id: str = "episode",
    profile_override: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Run FFmpeg silencedetect and compute keep intervals + EDL."""
    profile = dict(profile_override) if profile_override else get_profile(profile_name)
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {
            "ok": False,
            "silences": [],
            "keep_intervals": silences_to_keep_intervals([], total_duration, pad=profile["pad"]),
            "edl": None,
            "blocked": [
                {
                    "stage": "silence_cut",
                    "reason": "ffmpeg is not installed in PATH",
                    "detail": "Install ffmpeg to run silencedetect",
                }
            ],
        }

    cmd = build_silencedetect_cmd(media_path, profile_name=profile_name, profile_override=profile)
    cmd[0] = ffmpeg_bin
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except Exception as exc:
        return {
            "ok": False,
            "silences": [],
            "keep_intervals": [],
            "edl": None,
            "blocked": [
                {"stage": "silence_cut", "reason": "silencedetect execution failed", "detail": str(exc)}
            ],
        }

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "Unknown ffmpeg error").strip()
        return {
            "ok": False,
            "silences": [],
            "keep_intervals": [],
            "edl": None,
            "blocked": [
                {"stage": "silence_cut", "reason": "silencedetect returned non-zero status", "detail": err[-300:]}
            ],
        }

    silences = parse_silencedetect_log(proc.stderr, total_duration=total_duration)
    keep_intervals = silences_to_keep_intervals(
        silences,
        total_duration=total_duration,
        pad=profile["pad"],
    )
    edl = build_edl_dict(
        episode_id=episode_id,
        source_path=str(media_path),
        total_duration=total_duration,
        profile_name=profile_name,
        silences=silences,
        keep_intervals=keep_intervals,
        profile_override=profile,
    )
    return {
        "ok": True,
        "silences": silences,
        "keep_intervals": keep_intervals,
        "edl": edl,
        "blocked": [],
    }
