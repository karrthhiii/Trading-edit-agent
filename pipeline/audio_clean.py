"""Studio voice cleanup: light EQ/de-esser FFmpeg chain + strong NumPy/SciPy STFT spectral gate."""

from __future__ import annotations

import shutil
import struct
import subprocess
import wave
from pathlib import Path
from typing import Any

TARGET_AUDIO_SAMPLE_RATE = 48000
AUDIO_CLEAN_MODES = ("light", "strong")
DEFAULT_AUDIO_CLEAN_MODE = "light"
DEFAULT_HIGHPASS_HZ = 115
DEFAULT_ROOM_TONE_FLOOR = 0.06  # ~ -24 dB floor prevents dead digital silence
DEFAULT_GATE_SMOOTH = 0.72
NOISE_PROFILE_PERCENTILE = 15.0

_SUPPORTED_FILTERS_CACHE: dict[str, set[str]] = {}


def normalize_audio_clean_mode(mode: str | None) -> str:
    """Validate audio clean mode ('light' or 'strong')."""
    val = (mode or DEFAULT_AUDIO_CLEAN_MODE).strip().lower()
    if val not in AUDIO_CLEAN_MODES:
        raise ValueError(f"Unsupported audio_clean_mode '{val}'. Expected one of {list(AUDIO_CLEAN_MODES)}")
    return val


def build_polish_filter(
    highpass_hz: int = DEFAULT_HIGHPASS_HZ,
    nr: int = 14,
    nf: int = -36,
    include_loudnorm: bool = True,
    target_lufs: float = -14.0,
    true_peak_db: float = -1.5,
    lra: float = 11.0,
    include_afftdn: bool = True,
) -> str:
    """Build the Phase 1 studio polish EQ + de-esser + compressor + limiter FFmpeg chain."""
    parts = [f"highpass=f={int(highpass_hz)}:p=2", "lowpass=f=10000"]
    if include_afftdn:
        parts.append(f"afftdn=nr={int(nr)}:nf={int(nf)}:tn=1")
    parts.extend([
        "equalizer=f=300:t=q:w=1.0:g=-2.5",
        "equalizer=f=3000:t=q:w=1.2:g=2",
        "highshelf=f=7500:g=1",
        "deesser=i=0.3",
        "acompressor=threshold=-20dB:ratio=2.5:attack=5:release=120:makeup=2",
        "alimiter=limit=0.89",
    ])
    if include_loudnorm:
        parts.append(f"loudnorm=I={target_lufs:g}:TP={true_peak_db:g}:LRA={lra:g}")
    return ",".join(parts)


LIGHT_POLISH_FILTER = build_polish_filter()
STRONG_POST_POLISH_FILTER = build_polish_filter(include_afftdn=True)


def _get_ffmpeg_supported_filters(ffmpeg_bin: str) -> set[str]:
    if ffmpeg_bin in _SUPPORTED_FILTERS_CACHE:
        return _SUPPORTED_FILTERS_CACHE[ffmpeg_bin]
    supported: set[str] = set()
    try:
        proc = subprocess.run([ffmpeg_bin, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=15)
        if proc.returncode == 0:
            for line in (proc.stdout or "").splitlines():
                parts = line.strip().split()
                if len(parts) >= 2 and "->" in line:
                    supported.add(parts[1])
    except Exception:
        supported = set()
    _SUPPORTED_FILTERS_CACHE[ffmpeg_bin] = supported
    return supported


def resolve_compatible_audio_filter(
    audio_filter: str,
    ffmpeg_bin: str | None = None,
    supported_filters: set[str] | None = None,
) -> str:
    """Gracefully strip optional filters (afftdn/agate/deesser/equalizer/highshelf/alimiter) if absent."""
    if not audio_filter:
        return audio_filter
    supported = supported_filters
    if supported is None:
        if not ffmpeg_bin:
            return audio_filter
        supported = _get_ffmpeg_supported_filters(ffmpeg_bin)
    if not supported:
        return audio_filter

    optional_names = {"afftdn", "agate", "deesser", "equalizer", "highshelf", "alimiter"}
    kept: list[str] = []
    for part in audio_filter.split(","):
        name = part.split("=", 1)[0].strip()
        if name in optional_names and name not in supported:
            continue
        kept.append(part)
    return ",".join(kept) or audio_filter


def _uniform_smooth_2d(arr: Any, size: tuple[int, int] = (3, 5)) -> Any:
    """Apply scipy.ndimage.uniform_filter when available, otherwise lightweight NumPy box smoothing."""
    try:
        from scipy.ndimage import uniform_filter  # type: ignore[import-not-found]

        return uniform_filter(arr, size=size, mode="nearest")
    except ImportError:
        import numpy as np  # type: ignore[import-not-found]

        out = arr.astype(np.float32, copy=True)
        for axis, win in enumerate(size):
            if win <= 1 or out.shape[axis] <= 1:
                continue
            pad_before = win // 2
            pad_after = win - 1 - pad_before
            pad_spec = [(0, 0)] * out.ndim
            pad_spec[axis] = (pad_before, pad_after)
            padded = np.pad(out, pad_spec, mode="edge")
            kernel = np.ones(win, dtype=np.float32) / float(win)
            out = np.apply_along_axis(lambda v: np.convolve(v, kernel, mode="valid"), axis, padded)
        return out


def compute_spectral_gate_mask(
    magnitude: Any,
    noise_percentile: float = NOISE_PROFILE_PERCENTILE,
    smooth_decay: float = DEFAULT_GATE_SMOOTH,
    room_tone_floor: float = DEFAULT_ROOM_TONE_FLOOR,
    threshold_mult: float = 1.85,
) -> Any:
    """Compute smoothed STFT spectral gate gain mask using the quietest 15% frames as noise profile."""
    import numpy as np  # type: ignore[import-not-found]

    mag = np.asarray(magnitude, dtype=np.float32)
    if mag.ndim != 2 or mag.shape[1] == 0:
        return np.ones_like(mag, dtype=np.float32)

    frame_energy = np.sqrt(np.mean(mag * mag, axis=0) + 1e-12)
    cutoff = float(np.percentile(frame_energy, noise_percentile))
    quiet_mask = frame_energy <= max(cutoff, 1e-12)
    if not np.any(quiet_mask):
        quiet_mask = np.zeros_like(frame_energy, dtype=bool)
        quiet_mask[int(np.argmin(frame_energy))] = True

    noise_profile = np.median(mag[:, quiet_mask], axis=1, keepdims=True)
    threshold = np.maximum(noise_profile * float(threshold_mult), 1e-6)

    # Soft ratio mask with room-tone floor (never hard digital silence)
    ratio = mag / threshold
    raw_mask = np.clip((ratio - 0.5) / 1.5, float(room_tone_floor), 1.0).astype(np.float32)

    # Fast-attack (jump up immediately) / slow-release (decay by smooth_decay) across time frames
    decay = max(0.0, min(0.98, float(smooth_decay)))
    smoothed = np.empty_like(raw_mask)
    smoothed[:, 0] = raw_mask[:, 0]
    for t in range(1, raw_mask.shape[1]):
        prev_decayed = smoothed[:, t - 1] * decay
        smoothed[:, t] = np.maximum(raw_mask[:, t], np.maximum(float(room_tone_floor), prev_decayed))

    smoothed = _uniform_smooth_2d(smoothed, size=(3, 5))
    return np.clip(smoothed, float(room_tone_floor), 1.0).astype(np.float32)


def spectral_gate_array(
    samples: Any,
    sample_rate: int = TARGET_AUDIO_SAMPLE_RATE,
    nperseg: int = 1024,
    noverlap: int = 768,
    noise_percentile: float = NOISE_PROFILE_PERCENTILE,
    smooth_decay: float = DEFAULT_GATE_SMOOTH,
    room_tone_floor: float = DEFAULT_ROOM_TONE_FLOOR,
) -> Any:
    """Apply STFT/ISTFT spectral noise gate in float32 using numpy + scipy.signal."""
    import numpy as np  # type: ignore[import-not-found]
    from scipy import signal  # type: ignore[import-not-found]

    audio = np.asarray(samples, dtype=np.float32).reshape(-1)
    if audio.size < max(64, nperseg // 2):
        return audio.copy()

    seg_len = min(int(nperseg), audio.size)
    overlap = min(int(noverlap), max(0, seg_len - 1))
    _, _, zxx = signal.stft(audio, fs=sample_rate, nperseg=seg_len, noverlap=overlap, window="hann")
    mask = compute_spectral_gate_mask(
        np.abs(zxx),
        noise_percentile=noise_percentile,
        smooth_decay=smooth_decay,
        room_tone_floor=room_tone_floor,
    )
    _, cleaned = signal.istft(zxx * mask, fs=sample_rate, nperseg=seg_len, noverlap=overlap, window="hann")
    cleaned = np.asarray(cleaned[: audio.size], dtype=np.float32)
    if cleaned.size < audio.size:
        cleaned = np.pad(cleaned, (0, audio.size - cleaned.size), mode="constant")
    return np.clip(cleaned, -1.0, 1.0).astype(np.float32)


def read_wav_mono_float32(wav_path: str | Path) -> tuple[Any, int]:
    """Read a 16-bit PCM WAV into a mono float32 NumPy array and sample rate."""
    import numpy as np  # type: ignore[import-not-found]

    with wave.open(str(wav_path), "rb") as wf:
        sampwidth = wf.getsampwidth()
        n_channels = wf.getnchannels()
        sample_rate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    if sampwidth != 2:
        raise ValueError(f"Expected 16-bit PCM WAV, got sampwidth={sampwidth}")
    if not raw:
        return np.zeros(0, dtype=np.float32), int(sample_rate)
    arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if n_channels > 1:
        usable = (arr.size // n_channels) * n_channels
        arr = arr[:usable].reshape(-1, n_channels).mean(axis=1)
    return np.ascontiguousarray(np.clip(arr, -1.0, 1.0), dtype=np.float32), int(sample_rate)


def write_wav_mono_int16(wav_path: str | Path, samples: Any, sample_rate: int = TARGET_AUDIO_SAMPLE_RATE) -> Path:
    """Write a mono float32 array in [-1, 1] as a 16-bit PCM WAV file."""
    import numpy as np  # type: ignore[import-not-found]

    out = Path(wav_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    arr = np.clip(np.asarray(samples, dtype=np.float32).reshape(-1), -1.0, 1.0)
    pcm = (arr * 32767.0).round().astype(np.int16)
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm.tobytes())
    return out


def clean_wav_strong(
    input_wav: str | Path,
    output_wav: str | Path,
    room_tone_floor: float = DEFAULT_ROOM_TONE_FLOOR,
    smooth_decay: float = DEFAULT_GATE_SMOOTH,
) -> dict[str, Any]:
    """Run strong STFT spectral gate on a 48kHz mono PCM WAV; gracefully report if scipy/numpy missing."""
    try:
        import numpy as np  # noqa: F401  # type: ignore[import-not-found]
        from scipy import signal as _sig  # noqa: F401  # type: ignore[import-not-found]
    except ImportError as exc:
        return {
            "ok": False,
            "mode_used": "light",
            "wav_path": None,
            "warning": f"Strong spectral gate unavailable ({exc}); falling back to light FFmpeg chain.",
            "blocked": [],
        }

    try:
        audio, sr = read_wav_mono_float32(input_wav)
        cleaned = spectral_gate_array(
            audio,
            sample_rate=sr,
            smooth_decay=smooth_decay,
            room_tone_floor=room_tone_floor,
        )
        out_path = write_wav_mono_int16(output_wav, cleaned, sample_rate=sr)
        return {"ok": True, "mode_used": "strong", "wav_path": str(out_path), "warning": "", "blocked": []}
    except Exception as exc:
        return {
            "ok": False,
            "mode_used": "light",
            "wav_path": None,
            "warning": f"Strong spectral gate failed ({str(exc)[:180]}); falling back to light FFmpeg chain.",
            "blocked": [],
        }


def build_extract_48k_wav_cmd(
    media_path: str | Path,
    wav_path: str | Path,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    """Build FFmpeg command extracting raw 48kHz mono 16-bit PCM WAV for spectral gating / A-B checks."""
    return [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-i",
        str(media_path),
        "-vn",
        "-ar",
        str(TARGET_AUDIO_SAMPLE_RATE),
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(wav_path),
    ]


def build_replace_audio_polish_cmd(
    video_path: str | Path,
    cleaned_wav_path: str | Path,
    output_video_path: str | Path,
    polish_filter: str = STRONG_POST_POLISH_FILTER,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    """Mux spectrally gated 48kHz WAV back onto video with the polish EQ/de-esser/loudnorm chain."""
    return [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-i",
        str(video_path),
        "-i",
        str(cleaned_wav_path),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-af",
        polish_filter,
        "-c:v",
        "copy",
        "-ar",
        str(TARGET_AUDIO_SAMPLE_RATE),
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-shortest",
        "-movflags",
        "+faststart",
        str(output_video_path),
    ]


def clean_media_audio_strong(
    input_media: str | Path,
    output_media: str | Path,
    tmp_dir: str | Path,
    highpass_hz: int = DEFAULT_HIGHPASS_HZ,
) -> dict[str, Any]:
    """Run strong 48kHz STFT spectral gate + POLISH FFmpeg chain on a video file (non-blocking fallback)."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {
            "ok": False,
            "mode_used": "light",
            "output_path": str(input_media),
            "warning": "ffmpeg missing; skipped strong audio cleanup.",
            "blocked": [],
        }

    work = Path(tmp_dir) / "audio_clean"
    work.mkdir(parents=True, exist_ok=True)
    raw_wav = work / "raw_48k.wav"
    gated_wav = work / "gated_48k.wav"

    ext_cmd = build_extract_48k_wav_cmd(input_media, raw_wav, ffmpeg_bin=ffmpeg_bin)
    try:
        proc = subprocess.run(ext_cmd, capture_output=True, text=True, timeout=300)
        if proc.returncode != 0 or not raw_wav.is_file():
            return {
                "ok": False,
                "mode_used": "light",
                "output_path": str(input_media),
                "warning": "48kHz WAV extraction failed for strong gate; keeping light chain.",
                "blocked": [],
            }
    except Exception as exc:
        return {
            "ok": False,
            "mode_used": "light",
            "output_path": str(input_media),
            "warning": f"48kHz WAV extraction error ({str(exc)[:120]}); keeping light chain.",
            "blocked": [],
        }

    gate_res = clean_wav_strong(raw_wav, gated_wav)
    if not gate_res["ok"] or not gate_res.get("wav_path"):
        return {
            "ok": False,
            "mode_used": "light",
            "output_path": str(input_media),
            "warning": gate_res.get("warning", "Strong spectral gate skipped."),
            "blocked": [],
        }

    polish = resolve_compatible_audio_filter(
        build_polish_filter(highpass_hz=highpass_hz),
        ffmpeg_bin=ffmpeg_bin,
    )
    out_path = Path(output_media)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    mux_cmd = build_replace_audio_polish_cmd(
        input_media,
        gated_wav,
        out_path,
        polish_filter=polish,
        ffmpeg_bin=ffmpeg_bin,
    )
    try:
        proc = subprocess.run(mux_cmd, capture_output=True, text=True, timeout=600)
        if proc.returncode != 0 or not out_path.is_file():
            return {
                "ok": False,
                "mode_used": "light",
                "output_path": str(input_media),
                "warning": "Strong polish mux failed; keeping light chain.",
                "blocked": [],
            }
    except Exception as exc:
        return {
            "ok": False,
            "mode_used": "light",
            "output_path": str(input_media),
            "warning": f"Strong polish mux error ({str(exc)[:120]}); keeping light chain.",
            "blocked": [],
        }
    return {
        "ok": True,
        "mode_used": "strong",
        "output_path": str(out_path),
        "raw_wav": str(raw_wav),
        "gated_wav": str(gated_wav),
        "warning": "",
        "blocked": [],
    }


def _read_wav_pcm16_frames(path: str | Path, max_seconds: float) -> tuple[bytes, int]:
    with wave.open(str(path), "rb") as wf:
        if wf.getsampwidth() != 2 or wf.getnchannels() != 1:
            raise ValueError("A/B snippet helper expects 16-bit mono PCM WAV.")
        sr = wf.getframerate()
        n_frames = min(wf.getnframes(), max(1, int(round(sr * max_seconds))))
        return wf.readframes(n_frames), sr


def create_ab_comparison_wav(
    original_wav: str | Path,
    cleaned_wav: str | Path,
    out_wav: str | Path,
    snippet_seconds: float = 5.0,
    gap_seconds: float = 0.4,
) -> Path:
    """Concatenate original snippet + short silence gap + cleaned snippet into one A/B WAV."""
    orig_frames, sr_a = _read_wav_pcm16_frames(original_wav, snippet_seconds)
    clean_frames, sr_b = _read_wav_pcm16_frames(cleaned_wav, snippet_seconds)
    sample_rate = sr_a if sr_a == sr_b else sr_a
    gap_frames = struct.pack("<h", 0) * max(0, int(round(sample_rate * gap_seconds)))

    target = Path(out_wav)
    target.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(target), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(orig_frames)
        wf.writeframes(gap_frames)
        wf.writeframes(clean_frames)
    return target
