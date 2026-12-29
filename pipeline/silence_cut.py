"""Pure-Python silence-to-keep interval math and adaptive denoised FFmpeg silencedetect runner."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

DENOISE_FILTER = (
    "highpass=f=115:p=2,lowpass=f=10000,"
    "afftdn=nr=18:nf=-28:tn=1,"
    "agate=threshold=0.015:ratio=2.5:attack=15:release=180:range=0.25"
)
ADAPTIVE_NOISE_MIN_DB = -38.0
ADAPTIVE_NOISE_MAX_DB = -22.0
LONG_PAUSE_BREATH_THRESHOLD_S = 1.0
MIN_LONG_PAUSE_CUSHION_S = 0.18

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
_MEAN_VOL_RE = re.compile(r"mean_volume:\s*([-+]?\d+(?:\.\d+)?)\s*dB")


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


def parse_mean_volume_db(stderr_text: str) -> float | None:
    """Parse FFmpeg volumedetect mean_volume value in dB."""
    match = _MEAN_VOL_RE.search(stderr_text or "")
    return float(match.group(1)) if match else None


def compute_adaptive_noise_db(
    base_noise_db: float,
    mean_volume_db: float | None,
    offset_db: float = 12.0,
    min_db: float = ADAPTIVE_NOISE_MIN_DB,
    max_db: float = ADAPTIVE_NOISE_MAX_DB,
) -> float:
    """Tighten silence threshold upward on louder/noisy phone floors, clamped to [-38, -22] dB."""
    if mean_volume_db is None:
        return round(max(min_db, min(max_db, float(base_noise_db))), 1)
    candidate = max(float(base_noise_db), float(mean_volume_db) - float(offset_db))
    return round(max(min_db, min(max_db, candidate)), 1)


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

    raw_keeps: list[tuple[float, float, float, float]] = []
    cursor = 0.0
    prev_sil_dur = 0.0
    for s_start, s_end in clamped_silences:
        sil_dur = s_end - s_start
        if s_start > cursor:
            raw_keeps.append((cursor, s_start, prev_sil_dur, sil_dur))
        cursor = max(cursor, s_end)
        prev_sil_dur = sil_dur
    if cursor < duration:
        raw_keeps.append((cursor, duration, prev_sil_dur, 0.0))

    pad_val = max(0.0, float(pad))
    padded: list[tuple[float, float]] = []
    for start, end, left_sil, right_sil in raw_keeps:
        # Preserve a natural breath cushion (>=0.18s) when trimming long pauses >1.0s
        left_pad = max(pad_val, MIN_LONG_PAUSE_CUSHION_S) if left_sil > LONG_PAUSE_BREATH_THRESHOLD_S else pad_val
        right_pad = max(pad_val, MIN_LONG_PAUSE_CUSHION_S) if right_sil > LONG_PAUSE_BREATH_THRESHOLD_S else pad_val
        padded.append((max(0.0, start - left_pad), min(duration, end + right_pad)))

    merged_keeps = merge_intervals(padded)
    return [
        (round(s, 4), round(e, 4))
        for s, e in merged_keeps
        if (e - s) >= min_keep
    ]


def build_denoise_wav_cmd(
    media_path: str | Path,
    wav_path: str | Path,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    """Build FFmpeg command extracting noise-reduced 16kHz mono PCM WAV prior to silence detection."""
    return [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-i",
        str(media_path),
        "-vn",
        "-af",
        DENOISE_FILTER,
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(wav_path),
    ]


def extract_denoised_wav(media_path: str | Path, wav_path: str | Path) -> dict[str, Any]:
    """Extract noise-reduced 16kHz mono WAV for accurate silencedetect."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {
            "ok": False,
            "wav_path": None,
            "blocked": [{"stage": "silence_cut", "reason": "ffmpeg is not installed in PATH", "detail": ""}],
        }
    out_wav = Path(wav_path)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = build_denoise_wav_cmd(media_path, out_wav, ffmpeg_bin=ffmpeg_bin)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except Exception as exc:
        return {
            "ok": False,
            "wav_path": None,
            "blocked": [{"stage": "silence_cut", "reason": "Denoised WAV extraction failed", "detail": str(exc)}],
        }
    if proc.returncode != 0 or not out_wav.exists():
        err = (proc.stderr or proc.stdout or "Unknown ffmpeg error").strip()
        return {
            "ok": False,
            "wav_path": None,
            "blocked": [{"stage": "silence_cut", "reason": "Denoised WAV extraction error", "detail": err[-300:]}],
        }
    return {"ok": True, "wav_path": str(out_wav), "blocked": []}


def build_volumedetect_cmd(media_path: str | Path, ffmpeg_bin: str = "ffmpeg") -> list[str]:
    """Build FFmpeg volumedetect command to probe overall mean volume before adaptive thresholding."""
    return [
        ffmpeg_bin,
        "-hide_banner",
        "-nostats",
        "-i",
        str(media_path),
        "-af",
        "volumedetect",
        "-vn",
        "-f",
        "null",
        "-",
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
    mean_volume_db: float | None = None,
    adaptive_retry: bool = False,
) -> dict[str, Any]:
    """Build a serializable EDL JSON dictionary."""
    kept_duration = round(sum(e - s for s, e in keep_intervals), 4)
    profile = dict(profile_override) if profile_override else get_profile(profile_name)
    if mean_volume_db is not None:
        profile["mean_volume_db"] = round(float(mean_volume_db), 2)
    profile["adaptive_retry"] = adaptive_retry
    return {
        "episode_id": episode_id,
        "source_path": source_path,
        "profile": profile_name,
        "profile_settings": profile,
        "source_duration": round(float(total_duration), 4),
        "kept_duration": kept_duration,
        "removed_duration": round(max(0.0, float(total_duration) - kept_duration), 4),
        "silence_count": len(silences),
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
    adaptive: bool = True,
) -> dict[str, Any]:
    """Run volumedetect + adaptive FFmpeg silencedetect and compute keep intervals + EDL."""
    base_profile = dict(profile_override) if profile_override else get_profile(profile_name)
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {
            "ok": False,
            "silences": [],
            "keep_intervals": silences_to_keep_intervals([], total_duration, pad=base_profile["pad"]),
            "edl": None,
            "mean_volume_db": None,
            "effective_noise_db": base_profile["noise_db"],
            "adaptive_retry": False,
            "removed_duration": 0.0,
            "blocked": [
                {
                    "stage": "silence_cut",
                    "reason": "ffmpeg is not installed in PATH",
                    "detail": "Install ffmpeg to run silencedetect",
                }
            ],
        }

    mean_volume_db: float | None = None
    if adaptive:
        try:
            vcmd = build_volumedetect_cmd(media_path, ffmpeg_bin=ffmpeg_bin)
            vproc = subprocess.run(vcmd, capture_output=True, text=True, timeout=180)
            if vproc.returncode == 0:
                mean_volume_db = parse_mean_volume_db(vproc.stderr)
        except Exception:
            mean_volume_db = None

    effective_noise_db = (
        compute_adaptive_noise_db(base_profile["noise_db"], mean_volume_db, offset_db=12.0)
        if adaptive
        else float(base_profile["noise_db"])
    )
    run_profile = dict(base_profile)
    run_profile["noise_db"] = effective_noise_db

    cmd = build_silencedetect_cmd(media_path, profile_name=profile_name, profile_override=run_profile)
    cmd[0] = ffmpeg_bin
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except Exception as exc:
        return {
            "ok": False,
            "silences": [],
            "keep_intervals": [],
            "edl": None,
            "mean_volume_db": mean_volume_db,
            "effective_noise_db": effective_noise_db,
            "adaptive_retry": False,
            "removed_duration": 0.0,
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
            "mean_volume_db": mean_volume_db,
            "effective_noise_db": effective_noise_db,
            "adaptive_retry": False,
            "removed_duration": 0.0,
            "blocked": [
                {"stage": "silence_cut", "reason": "silencedetect returned non-zero status", "detail": err[-300:]}
            ],
        }

    silences = parse_silencedetect_log(proc.stderr, total_duration=total_duration)
    adaptive_retry = False

    # Adaptive retry when noisy room hum leaves zero pauses detected on first pass
    if adaptive and not silences and total_duration >= 3.0 and effective_noise_db < ADAPTIVE_NOISE_MAX_DB:
        retry_noise_db = compute_adaptive_noise_db(
            effective_noise_db + 4.0,
            mean_volume_db,
            offset_db=7.5,
        )
        if retry_noise_db > effective_noise_db:
            retry_profile = dict(run_profile)
            retry_profile["noise_db"] = retry_noise_db
            rcmd = build_silencedetect_cmd(media_path, profile_name=profile_name, profile_override=retry_profile)
            rcmd[0] = ffmpeg_bin
            try:
                rproc = subprocess.run(rcmd, capture_output=True, text=True, timeout=600)
                if rproc.returncode == 0:
                    retry_silences = parse_silencedetect_log(rproc.stderr, total_duration=total_duration)
                    adaptive_retry = True
                    effective_noise_db = retry_noise_db
                    run_profile["noise_db"] = retry_noise_db
                    if retry_silences:
                        silences = retry_silences
            except Exception:
                pass

    keep_intervals = silences_to_keep_intervals(
        silences,
        total_duration=total_duration,
        pad=run_profile["pad"],
    )
    edl = build_edl_dict(
        episode_id=episode_id,
        source_path=str(media_path),
        total_duration=total_duration,
        profile_name=profile_name,
        silences=silences,
        keep_intervals=keep_intervals,
        profile_override=run_profile,
        mean_volume_db=mean_volume_db,
        adaptive_retry=adaptive_retry,
    )
    return {
        "ok": True,
        "silences": silences,
        "keep_intervals": keep_intervals,
        "edl": edl,
        "mean_volume_db": mean_volume_db,
        "effective_noise_db": effective_noise_db,
        "adaptive_retry": adaptive_retry,
        "removed_duration": edl["removed_duration"],
        "blocked": [],
    }
