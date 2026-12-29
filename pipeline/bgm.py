"""Procedural pure-NumPy 48 kHz mono BGM bed generator (electric piano, pluck, bass, soft drums)."""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

SAMPLE_RATE = 48000
DEFAULT_BPM = 92.0
INTRO_BUILD_SECONDS = 2.0
FADEOUT_SECONDS = 1.8

# Warm educational dark-editorial minor/major progression (Am7 - Fmaj7 - Cmaj7 - G6) in Hz
_CHORDS_HZ: tuple[tuple[float, ...], ...] = (
    (220.00, 261.63, 329.63, 392.00),  # Am7
    (174.61, 220.00, 261.63, 329.63),  # Fmaj7
    (261.63, 329.63, 392.00, 493.88),  # Cmaj7
    (196.00, 246.94, 293.66, 329.63),  # G6
)
_BASS_HZ: tuple[float, ...] = (110.00, 87.31, 130.81, 98.00)


def synthesize_bgm_samples(
    duration: float,
    bpm: float = DEFAULT_BPM,
    sample_rate: int = SAMPLE_RATE,
    seed: int = 7,
) -> Any:
    """Synthesize a deterministic 48 kHz mono procedural BGM float32 array in [-1, 1]."""
    import numpy as np  # type: ignore[import-not-found]

    dur = max(0.5, float(duration))
    sr = int(sample_rate)
    safe_bpm = max(50.0, min(180.0, float(bpm)))
    n_samples = max(1, int(round(dur * sr)))
    t = np.arange(n_samples, dtype=np.float32) / float(sr)

    beat_sec = 60.0 / safe_bpm
    bar_sec = beat_sec * 4.0
    total_bars = int(np.ceil(dur / bar_sec))

    mix = np.zeros(n_samples, dtype=np.float32)
    rng = np.random.default_rng(int(seed))

    # 1. Electric piano chords + subtle pluck + warm sine bass per bar
    for bar in range(total_bars):
        b_start = int(round(bar * bar_sec * sr))
        b_end = min(n_samples, int(round((bar + 1) * bar_sec * sr)))
        if b_start >= n_samples or b_end <= b_start:
            break
        local_t = np.arange(b_end - b_start, dtype=np.float32) / float(sr)
        chord = _CHORDS_HZ[bar % len(_CHORDS_HZ)]
        bass_f = _BASS_HZ[bar % len(_BASS_HZ)]

        # Warm e-piano pad with gentle envelope
        bar_len = float(local_t.size) / float(sr)
        pad_env = np.minimum(1.0, local_t / 0.06) * np.exp(-local_t * 0.45)
        pad_env *= np.clip((bar_len - local_t) / 0.12, 0.0, 1.0)
        ep = np.zeros_like(local_t)
        for freq in chord:
            w = np.sin(2.0 * np.pi * freq * local_t) + 0.18 * np.sin(4.0 * np.pi * freq * local_t)
            ep += w
        ep = (ep / float(len(chord))) * pad_env * 0.28
        mix[b_start:b_end] += ep

        # Gentle bass root note
        bass_env = np.minimum(1.0, local_t / 0.02) * np.exp(-local_t * 0.9)
        mix[b_start:b_end] += np.sin(2.0 * np.pi * bass_f * local_t) * bass_env * 0.24

        # Subtle pluck arpeggio (eighth-note spacing, 4 plucks per bar)
        for step_idx in range(4):
            p_off = b_start + int(round(step_idx * beat_sec * sr))
            p_len = min(n_samples - p_off, int(round(beat_sec * 0.8 * sr)))
            if p_off >= n_samples or p_len <= 0:
                continue
            pt = np.arange(p_len, dtype=np.float32) / float(sr)
            note_f = chord[step_idx % len(chord)] * 2.0
            pluck_env = np.minimum(1.0, pt / 0.008) * np.exp(-pt * 7.5)
            mix[p_off : p_off + p_len] += np.sin(2.0 * np.pi * note_f * pt) * pluck_env * 0.09

        # Soft kick (beat 0 and 2) + quiet filtered hi-hat pulse (every beat)
        for beat_idx in range(4):
            k_off = b_start + int(round(beat_idx * beat_sec * sr))
            if k_off >= n_samples:
                continue
            if beat_idx in (0, 2):
                k_len = min(n_samples - k_off, int(round(0.16 * sr)))
                kt = np.arange(k_len, dtype=np.float32) / float(sr)
                k_phase = 2.0 * np.pi * (48.0 * kt + (62.0 / 28.0) * (1.0 - np.exp(-kt * 28.0)))
                mix[k_off : k_off + k_len] += np.sin(k_phase) * np.exp(-kt * 20.0) * 0.16
            h_len = min(n_samples - k_off, int(round(0.045 * sr)))
            ht = np.arange(h_len, dtype=np.float32) / float(sr)
            noise = rng.standard_normal(h_len).astype(np.float32)
            # Quick high-pass feel via first difference
            hp_noise = np.diff(noise, prepend=0.0)
            mix[k_off : k_off + h_len] += hp_noise * np.exp(-ht * 95.0) * 0.03

    # Intro build (gentle ramp) + 1.8s tail fade-out
    intro_s = min(INTRO_BUILD_SECONDS, dur * 0.25)
    fade_s = min(FADEOUT_SECONDS, dur * 0.35)
    if intro_s > 0.01:
        mix *= np.clip(t / intro_s, 0.15, 1.0)
    if fade_s > 0.01:
        mix *= np.clip((dur - t) / fade_s, 0.0, 1.0)

    # Warm tanh soft clip
    out = np.tanh(mix * 1.15).astype(np.float32)
    peak = float(np.max(np.abs(out))) if out.size else 0.0
    if peak > 1e-6:
        out = (out * (0.75 / peak)).astype(np.float32)
    return np.ascontiguousarray(out, dtype=np.float32)


def generate_bgm_wav(
    output_path: str | Path,
    duration: float,
    bpm: float = DEFAULT_BPM,
    seed: int = 7,
) -> dict[str, Any]:
    """Generate and save a 48 kHz mono 16-bit PCM procedural BGM WAV (non-blocking if numpy missing)."""
    try:
        import numpy as np  # type: ignore[import-not-found]
    except ImportError:
        return {
            "ok": False,
            "path": None,
            "bpm": float(bpm),
            "duration": float(duration),
            "peak": 0.0,
            "warning": "numpy not installed; skipping procedural BGM generation.",
            "blocked": [],
        }

    samples = synthesize_bgm_samples(duration=duration, bpm=bpm, sample_rate=SAMPLE_RATE, seed=seed)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.clip(samples * 32767.0, -32767.0, 32767.0).round().astype(np.int16)
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())
    return {
        "ok": True,
        "path": str(out),
        "bpm": float(bpm),
        "duration": round(float(duration), 3),
        "peak": round(float(np.max(np.abs(samples))) if samples.size else 0.0, 4),
        "warning": "",
        "blocked": [],
    }
