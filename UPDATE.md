# UPDATE.md

## Step Completed
Fixed all 5 root causes discovered in the real 42s GitHub Actions run (`0` captions, Gemini `HTTP 404`, blind black fullscreen chart at `1.0s` failing `blackdetect`, `removed_duration: 0.0`, and skipped SFX), shipped built-in original `.wav` SFX, added a 2.5s top hook pill and animated 4px `#F5B700` bottom progress bar, and added live stdout diagnostics (`v0.5.0`, strictly ₹0 / $0).

## Files Created / Updated
- **Created:**
  - `assets/sfx/whoosh.wav` (28,268 bytes — 44.1 kHz mono 16-bit PCM, ~0.32s filtered noise sweep)
  - `assets/sfx/pop.wav` (7,982 bytes — 44.1 kHz mono 16-bit PCM, ~0.09s tight sine pitch-drop)
  - `assets/sfx/riser.wav` (70,604 bytes — 44.1 kHz mono 16-bit PCM, ~0.80s soft rising harmonic chord + airy sweep)
- **Updated:**
  - `requirements.txt` — Added `numpy` explicitly and pinned `av>=11,<19` (fixes `faster-whisper` 1.2.1 vs. PyAV 19 `metadata_errors` incompatibility and triggers automatic `.venv` cache rebuild in GitHub Actions).
  - `.gitignore` — Added `!assets/sfx/*.wav` and `!assets/sfx/*.mp3` so committed SFX files stay tracked in Git.
  - `pipeline/captions.py` — Added `load_wav_float32()` (stdlib `wave` + `numpy`, scaled to `[-1.0, 1.0]`, mono mixdown + resample guard) and passed the 1D `float32` NumPy array directly to `model.transcribe(...)` instead of a file path string (completely bypasses PyAV's `av.open(..., metadata_errors=...)` crash); added `get_installed_versions()` logging `faster-whisper` and `av` versions in warnings/`BLOCKED` details on failure; added optional `wav_input_path`.
  - `pipeline/director.py` — Guarded against empty `GEMINI_MODEL=""` env vars (`(environ.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL`) and stripped `GEMINI_API_KEY`; added redacted HTTP error body logging (`[REDACTED]` guarantees API key never leaks); on `HTTP 404`, calls `GET /v1beta/models` once, filters `generateContent` non-preview `flash` models (skipping embedding/tts/image/thinking/exp/audio/live/vision), retries once, and records whichever model succeeded in `edit_plan.json`; added `hook_text` field; instructed Gemini and enforced in Python sanitization that the first `3.0s` hook stays clear of `fullscreen` overlays (`fullscreen` -> `split_top`) and prefers dark-slate `#1e293b` editorial visuals over pure black `#000000`.
  - `pipeline/visual_generator.py` — Updated `STYLE_VISUAL_GUIDES` to dark-slate/charcoal editorial palettes (no pure black backgrounds or AI-drawn candlestick numbers); added `check_image_brightness()` (Pillow, FFmpeg `rawvideo gray`, and pure-stdlib PNG luminance decoder) rejecting images with `mean_luma < 15.0/255` or `>85%` near-black pixels, unlinking poisoned cache files and skipping cleanly; added defense-in-depth `3.0s` hook `fullscreen` guard.
  - `pipeline/broll.py` — Wired `visual_generator.check_image_brightness()` into the Cloudflare FLUX branch so near-black images are rejected & unlinked before Ken Burns `zoompan`.
  - `pipeline/silence_cut.py` — Added `build_denoise_wav_cmd()` / `extract_denoised_wav()` (`highpass=f=85,lowpass=f=12000,afftdn=nf=-25`), `build_volumedetect_cmd()` / `parse_mean_volume_db()`, and `compute_adaptive_noise_db()` (clamped safely within `[-38.0, -22.0]` dB); `detect_silences()` probes mean volume on denoised audio, tightens threshold upward on noisy floors, and performs an adaptive retry if pass 1 returns 0 silences; records `mean_volume_db`, `effective_noise_db`, `adaptive_retry`, and `silence_count` in EDL and return payload.
  - `pipeline/render.py` — Added `build_hook_badge_filter()` (compact 2.5s gold-on-slate top pill at `y=205` on 9:16, `y=48` on 16:9) and animated 4px `#F5B700` bottom progress bar via `color` + `overlay=x='-w+w*min(t/DUR,1)':y=H-20` (safe across all FFmpeg versions, unlike `drawbox w=t`) inside `build_post_overlay_cmd()` / `apply_post_overlays()`.
  - `run_batch.py` — Added `--use-spec-broll` CLI flag and `resolve_spec_broll_cues()` so custom `--video-url` runs automatically ignore stale hardcoded template `broll_cues`; extracts denoised WAV *before* `silencedetect`; passes `hook_text` (when style is `lesson`/`motivational`) and `duration_seconds=kept_duration` to post-overlay pass; added `## Silence Cutting` + package versions to `out/<episode_id>_REPORT.md`; added single-line live stdout logs for `[silence]`, `[captions]`, `[director]`, `[visuals]`, and `[sfx]`.
  - `tests/test_pipeline.py` — Added `TestRootCauseRegressions` (7 new regression tests; **45/45 passing** total).
  - `out/episode_01_REPORT.md`, `STATUS.md`, `PROJECT_STATE.md`, `UPDATE.md` — Updated and verified via dry-run.

## What Was Fixed / Verified
- `python3 -m py_compile run_batch.py pipeline/*.py tests/test_pipeline.py`: **Exit 0**.
- `python3 -m unittest discover -s tests -v`: **Ran 45 tests in 0.142s — OK**, including:
  - `test_whisper_loads_wav_to_float32_array_never_passes_path` (verifies `float32` array passed to `model.transcribe`, never path string, and `faster-whisper`/`av` versions logged on failure)
  - `test_director_empty_model_404_redaction_and_list_models_fallback` (verifies `GEMINI_MODEL=""` -> `gemini-2.5-flash`, secret redaction, `ListModels` selecting `gemini-3.8-flash` over preview/tts/embedding/thinking/lite models, `3.0s` hook `fullscreen` -> `split_top`)
  - `test_run_batch_skips_template_broll_on_custom_video_url` (ignores template cues on `--video-url`, keeps with `--use-spec-broll`)
  - `test_visual_generator_rejects_near_black_png` (rejects solid near-black PNG and accepts slate-lit PNG; unlinks poisoned file)
  - `test_silence_cut_adaptive_threshold_and_removed_duration` (verifies `afftdn`, `[-38, -22]` dB clamping, adaptive retry finding 1.5s pause, and `removed_duration > 1.0`)
  - `test_committed_sfx_wavs_valid_and_loaded` (verifies all 3 WAVs are valid 44.1 kHz mono 16-bit PCM and loaded by `find_sfx_map`)
  - `test_hook_badge_progress_bar_and_requirements_pin` (verifies `#F5B700` progress bar overlay, 2.5s hook pill, `numpy`, and `av>=11,<19`).
- `python3 run_batch.py --spec specs/episode_01.json --style lesson --formats reel_9x16 --caption-language tanglish --dry-run`: **Exit 0**, `DRY_RUN`, `SFX Mixing: Available: pop, riser, whoosh (-14dB via adelay)`, `0` blocked.
- Committed and pushed cleanly to `origin/main`.

## Still Needs Fixing / Pending
- Real end-to-end verification on GitHub Actions (`ffmpeg`, `ffprobe`, `numpy`, and `faster-whisper` are absent in this local VM), specifically confirming:
  1. Cached `.venv` rebuilds automatically on `requirements.txt` change (`av>=11,<19` + `numpy`).
  2. Whisper `small` transcribes the 42s Tanglish/Tamil/English clip cleanly with zero `metadata_errors` crash.
  3. Gemini API succeeds via configured or auto-discovered `flash` model (or logs the exact redacted HTTP error body).
  4. Adaptive denoised `silencedetect` cuts real pauses (`removed_duration > 0`).
  5. `blackdetect: PASS`, 2.5s hook pill, animated `#F5B700` progress bar, and `-14dB` WAV SFX mix cleanly on the rendered MP4.

## Recommendations for Gemini
1. Re-run `.github/workflows/edit_batch.yml` on the same 42s Google Drive video with `dry_run: false`, `smoke_test: false`, `style: lesson` (or `motivational`), `formats: reel_9x16`, and `caption_language: tanglish`, then check the live `[silence]`, `[captions]`, `[director]`, `[visuals]`, and `[sfx]` lines in the Actions log.
2. If Gemini reports `HTTP 404` even after `ListModels` discovery (e.g., project-level routing), paste only the model ID from the redacted log note into the `GEMINI_MODEL` GitHub Actions secret (e.g., `gemini-3.5-flash-lite` or `gemini-3.8-flash`).
3. Once `words.json` and `edit_plan.json` come back clean from the real clip, inspect `*_preview.png` to confirm hook pill (`y=205`), disclaimer (`y=150`), progress bar (`y=H-20`), and bottom safe-zone Tanglish pop-in captions (`bottom>=300`) have zero visual overlap—then we are ready for Remotion templates or two-pass `retake_cuts` auto-trimming.
