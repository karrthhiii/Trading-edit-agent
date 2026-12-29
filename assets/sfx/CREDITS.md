# SFX Credits & Provenance (`assets/sfx/`)

All sound effects in this directory are **100% original, CC0-equivalent, royalty-free procedural audio** synthesized deterministically with Python 3.12 standard library (`wave`, `math`, `random`, `struct`) at `44.1 kHz`, mono, `16-bit PCM` WAV. Zero third-party samples or copyrighted recordings are included.

| File | Approx. Duration | Character / Cue Usage | License | Source |
| --- | --- | --- | --- | --- |
| `whoosh.wav` | ~0.32s | Filtered noise sweep for punch-in zooms & `split_top` reveals | CC0-1.0 (original) | `Trading-edit-agent` stdlib synth |
| `pop.wav` | ~0.09s | Tight sine pitch-drop for callout badge pop-ins | CC0-1.0 (original) | `Trading-edit-agent` stdlib synth |
| `riser.wav` | ~0.80s | Soft rising harmonic sweep before key takeaways | CC0-1.0 (original) | `Trading-edit-agent` stdlib synth |
| `click.wav` | ~0.045s | Crisp tactile UI click for chart/list highlights | CC0-1.0 (original) | `Trading-edit-agent` stdlib synth |
| `stamp.wav` | ~0.18s | Punchy damped low-mid thud for key rules & warnings | CC0-1.0 (original) | `Trading-edit-agent` stdlib synth |
| `tick.wav` | ~0.035s | Subtle crisp tick for counters, steps, and levels | CC0-1.0 (original) | `Trading-edit-agent` stdlib synth |

## Why `earshot` Was Not Added to `requirements.txt`
- Inspected `Leonxlnx/earshot` `pyproject.toml` (read-only via `gh api`):
  - **License:** MIT.
  - **Base dependencies:** `numpy>=1.26`, `scipy>=1.11`, `soundfile>=0.12`, `soxr>=0.3`, **`numba>=0.58`** (note: `torch`, `transformers`, and `librosa` are optional under `[listen]` / `[measure]`).
  - **Decision:** **Skipped** from `requirements.txt` to keep the GitHub Actions CPU virtualenv slim and fast (`numba` pulls `llvmlite` LLVM binaries plus `soundfile`/`soxr`).
