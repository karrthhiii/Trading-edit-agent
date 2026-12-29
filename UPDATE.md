# UPDATE.md

## Step Completed
Completed **Phase 1** integration (strictly ₹0 / $0, CPU-only Ubuntu GitHub Actions, no `openai-whisper`, `torch`, `send2trash`, `numba`, or Remotion/Node): bundled OFL-1.1 fonts, studio `light`/`strong` voice cleanup, 10 ms RMS silence refinement + report-only retake flagger, overlapping 4.0s mixed-language Whisper chunks, hair-safe 2 fps OpenCV face tracking, procedural 48 kHz NumPy BGM + sidechain ducking, expanded 6-SFX bank with `CREDITS.md`, and stricter `CHECK X pass, Y warn, Z fail` QC gate.

## Files Created / Updated
- **Created:**
  - `assets/fonts/` — `InterVariable.ttf` (879,708 B), `InterVariable-Italic.ttf` (910,252 B), `JetBrainsMono-Variable.ttf` (300,144 B), `Inter-LICENSE.txt` (4,380 B), `JetBrainsMono-OFL.txt` (4,399 B) — fetched from official OFL-1.1 upstream releases (`rsms/inter` v4.1 & `JetBrains/JetBrainsMono`) because `antigravity-reel-kit` archive was not present on this VM (`../antigravity-reel-kit`, `/tmp/antigravity-reel-kit`, `/home/antigravity/upload/`).
  - `assets/sfx/click.wav` (4,012 B), `assets/sfx/stamp.wav` (15,920 B), `assets/sfx/tick.wav` (3,130 B), `assets/sfx/CREDITS.md` — original CC0-equivalent 44.1 kHz mono 16-bit PCM WAVs synthesized via Python stdlib (6 SFX total with existing `whoosh`, `pop`, `riser`).
  - `pipeline/audio_clean.py` — `light` EQ/de-esser/compressor/limiter polish chain (`highpass=f=115:p=2`, `afftdn=nr=14:nf=-36:tn=1`, `equalizer=300Hz/-2.5dB`, `equalizer=3000Hz/+2dB`, `highshelf=7500Hz/+1dB`, `deesser=i=0.3`, `acompressor=-20dB/2.5:1/5ms/120ms/makeup=2`, `alimiter=0.89`, `loudnorm=-14 LUFS`), `strong` 48 kHz NumPy+SciPy STFT/ISTFT spectral gate (quietest 15% noise profile, `0.72` decay, `uniform_filter` + NumPy fallback, `0.06` room-tone floor), `resolve_compatible_audio_filter()`, and `create_ab_comparison_wav()`.
  - `pipeline/faces.py` — 2 fps half-res (`540x960`) OpenCV Haar cascade face detector (`0.12*h` top / `1.25*h` height padding, median outlier rejection `0.2`, `>= max(2, len//5)` hits), `HAIR_PAD=0.09` / `HAIR_MIN=0.05` safe crop math, graceful `(0.5, 0.45)` fallback without `cv2`.
  - `pipeline/bgm.py` — Deterministic pure-NumPy 48 kHz mono procedural BGM loop (Am7–Fmaj7–Cmaj7–G6 electric piano, pluck, bass, soft drums, `tanh` soft clip, intro build, `1.8s` fade-out, configurable `--bpm`).
- **Updated:**
  - `requirements.txt` — Slim Phase 1 list: `gdown`, `faster-whisper`, `numpy`, `scipy`, `pillow`, `opencv-python-headless>=4.8,<5`, `av>=11,<19` (`earshot` audited & **skipped** — MIT and no `torch` in base, but pulls `numba>=0.58`/`llvmlite` + `soundfile` + `soxr`).
  - `pipeline/ingest.py` — Added `audio_sample_rate` in `parse_ffprobe_json()`.
  - `pipeline/silence_cut.py` — Wired Phase 1 polish `DENOISE_FILTER`, added 10 ms RMS quiet-frame detector (`floor + 12 dB`), `verify_silences_with_rms_and_words()`, and overlap-deduplicated report-only `detect_retakes()` (`3-word` repeats within `8.0s`).
  - `pipeline/captions.py` — Added `resolve_caption_font()` (bundled `Inter` -> `DejaVu Sans` fallback, `Noto Sans Tamil` for `tamil`), `--whisper-chunks` (`4.0s` / `0.5s` overlap keeping `language=None` per chunk in `tanglish` mode!), overlap deduplication (`ws >= last_end - 0.05s`), and `>3.0s` raw stuck-word warnings.
  - `pipeline/render.py` — Wired `audio_clean` polish chain, expanded `SFX_TYPES` (6 SFX), hair-safe `face_box` zoom crop integration, `48000 Hz` AAC output across all encoders/mixers, `amix normalize=0`, and `sidechaincompress` fallback.
  - `pipeline/qc.py` — Added `build_loudnorm_measure_cmd()`, `parse_loudnorm_json()`, `48000 Hz` AAC / `30 fps` / `duration_delta <= 0.25s` / `-15.0..-13.0 LUFS` / `<= -1.5 dBTP` gates, IG safe-zone & caption/SFX preflight (`SAFE_TOP=270`, `GUIDE_Y=1480`, `ICONS_X=920`, `ICONS_Y=1220`), `PASS`/`WARN`/`FAIL` status, and `CHECK X pass, Y warn, Z fail` summary.
  - `run_batch.py` — Added `--audio-clean-mode`, `--ab-audio`, `--detect-retakes`, `--whisper-chunks`, `--music-bed`, `--bpm`; wired 10 ms RMS verification, `strong` gate, face tracking, procedural BGM, bundled `fonts_dir`, QC preflight, and enriched report sections.
  - `.github/workflows/edit_batch.yml` — Added optional `workflow_dispatch` inputs `audio_clean_mode` (`light`/`strong`), `music_bed` (`off`/`on`), and `whisper_chunks` (`false`).
  - `tests/test_pipeline.py` — Updated polish-chain / 6-SFX assertions and added `TestPhase1ReelKit` (9 new tests, **59 total**).
  - `out/episode_01_REPORT.md`, `STATUS.md`, `PROJECT_STATE.md`, `UPDATE.md` — Synced.

## What Was Fixed / Verified
- `earshot` metadata audit (read-only via `gh api`): `Leonxlnx/earshot` is MIT and excludes `torch` from base deps, **but** pulls `numba>=0.58` (`llvmlite`), `soundfile>=0.12`, and `soxr>=0.3` — **skipped** in favor of 3 new lightweight original WAV SFX + `assets/sfx/CREDITS.md`.
- Caught & fixed 2 real issues during verification: (1) missing `)` in `render.build_sfx_mix_cmd`, (2) shifted overlapping 3-gram duplicates in `silence_cut.detect_retakes` (deduplicated with `last_repeat_end`).
- `python3 -m py_compile run_batch.py pipeline/*.py tests/test_pipeline.py`: **Exit 0**.
- `python3 -m unittest discover -s tests -v`: **59/59 OK**.
- `CI=true python3 -m unittest discover -s tests -v`: **Ran 59 tests in 0.111s — OK**.
- `python3 run_batch.py --spec specs/episode_01.json --style lesson --formats reel_9x16 --caption-language tanglish --dry-run`: **Exit 0**, `DRY_RUN`, `font: Inter`, `Audio Clean Mode: light (48 kHz AAC)`, `6` SFX available, `BLOCKED: None`.
- Committed and pushed directly to `origin/main` with commit message: `feat: port phase 1 reel-kit audio, framing, chunking, bgm, and qc`.

## Still Needs Fixing / Pending
- `antigravity-reel-kit` zip/folder was not present on this remote VM (`BLOCKED` note recorded honestly); if the kit contains any custom visual presets, `Inter` static weights, or extra scripts beyond the prompt spec, share the extracted path or upload it so we can diff in a follow-up.
- Real GitHub Actions run needed (`ffmpeg`, `scipy`, `cv2`, `numpy`, and `faster-whisper` are not installed in this sandbox VM) to verify:
  1. Variable font `InterVariable.ttf` rendering cleanly via `libass` (`fontsdir=assets/fonts`) on Ubuntu `ubuntu-latest`.
  2. `CHECK X pass, Y warn, Z fail` with real `loudnorm` JSON (`-14.0 LUFS`, `<= -1.5 dBTP`, `48000 Hz` AAC).
  3. `whisper_chunks=true` mixed Tamil/English accuracy, `faces.py` Haar hit rate, and `audio_clean_mode=strong` STFT gate sound quality.

## Recommendations for Gemini
1. Run `.github/workflows/edit_batch.yml` on the 42s Tanglish clip with `audio_clean_mode: light`, `music_bed: off`, `whisper_chunks: true`, `style: lesson`, `formats: reel_9x16`, `caption_language: tanglish`. Note cold-build time once for the new cached `.venv` (`scipy` + `opencv-python-headless` + `pillow`).
2. Inspect `*_preview.png` closely to confirm `libass` renders `InterVariable.ttf` crisply (no thin/wrong weight or missing glyphs). If Ubuntu `libass` misbehaves with variable font axes, add static `Inter-Bold.ttf` or flip `prefer_bundled=False` to fall back cleanly to `DejaVu Sans`.
3. Optionally run a second pass with `audio_clean_mode: strong` and `music_bed: on` to compare room-noise reduction and sidechain ducking before starting **Phase 2 (Remotion sparse-interval overlays)**.
