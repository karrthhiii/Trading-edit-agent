# UPDATE.md

## Step Completed
Fixed the GitHub Actions `workflow_dispatch` / `run_batch.py` mismatch where unquoted YAML 1.1 `off`/`on` options caused `--music-bed` to receive `'false'` (exit code 2), hardened CLI argument normalization in `run_batch.py`, normalized workflow shell bindings, and added stdlib regression guard tests in `tests/test_pipeline.py`.

## Files Created / Updated
- **Updated:**
  - `.github/workflows/edit_batch.yml` — Quoted `music_bed` choice options (`"off"`, `"on"`) to prevent YAML 1.1 boolean coercion (`false`/`true`) in GitHub Actions, and hardened shell bindings (`SPEC_ARG`, `STYLE_ARG`, `FORMATS_ARG`, `LANG_ARG`, `AUDIO_ARG`, `MUSIC_ARG`, `WHISPER_RAW`, `SMOKE_RAW`, `DRY_RAW`) with case/whitespace trimming, safe defaults (`${MUSIC_BED:-off}`), and `false|0|no|"" -> off` / `true|1|yes -> on` mapping.
  - `run_batch.py` — Added `MUSIC_BED_CHOICES`, `DEFAULT_MUSIC_BED`, `DEFAULT_STYLE_ARG`, `normalize_music_bed()`, `_argparse_music_bed()`, `normalize_style_arg()`, and `_argparse_style()`; reused `normalize_music_bed()` inside `run_batch()`; wired `type=_argparse_music_bed` on `--music-bed` (rejecting invalid strings loudly with exit code 2); removed `""` from `--style` choices (`default=None`, `type=_argparse_style`) so usage cleanly shows `{lesson,motivational,emotional,update,conversation}`, explicit `--style ""` normalizes to `"lesson"`, and omitted `--style` preserves `podcast -> conversation` in `main()`.
  - `tests/test_pipeline.py` — Added `test_music_bed_and_style_normalization` (verifying `off`/`on`/`false`/`0`/`no`/`""`/`true`/`1`/`yes`, invalid-value rejection, and `--style` usage/normalization) and `test_workflow_inputs_aligned_with_run_batch_parser` (stdlib YAML guard verifying `music_bed`, `audio_clean_mode`, `style`, `formats`, and `caption_language` defaults and options are accepted by `run_batch.build_parser()` and flagging any unquoted YAML 1.1 boolean options).
  - `PROJECT_STATE.md`, `UPDATE.md` — Synced state and handoff summary.

## What Was Fixed / Verified
- **Root cause identified & fixed:** In `.github/workflows/edit_batch.yml`, `music_bed.options` had unquoted `- off` and `- on`, which YAML 1.1 parses as booleans `false` and `true`, causing GitHub Actions to pass `--music-bed false`. Both the workflow YAML (now quoted `"off"`/`"on"` + normalized shell fallback) and `run_batch.py` (normalizing boolean-style aliases before validating `("off", "on")`) now handle this cleanly while rejecting invalid strings loudly.
- **Secondary CLI cleanup:** Removed `""` from `--style` `choices` so CLI usage no longer shows `{,lesson,motivational,emotional,update,conversation}` while keeping explicit `--style ""` normalized to `"lesson"` and omitted `--style` preserving `podcast` spec defaults.
- `python3 -m unittest discover -s tests -v`: **Ran 61 tests — OK**.
- `CI=true python3 -m unittest discover -s tests -v`: **Ran 61 tests in 0.103s — OK**.
- `python3 run_batch.py --spec specs/episode_01.json --style lesson --formats reel_9x16 --caption-language tanglish --music-bed false --dry-run`: **Exit 0**, `DRY_RUN`, `Style Preset: lesson`, `Audio Clean Mode: light (48 kHz AAC)`, `Background Music: Skipped — no MP3/WAV found in assets/music/lesson/ (pass --music-bed on for procedural)` (confirming `false` mapped to `off`).
- Bash shell mapping check verified `""`, `off`, `OFF`, `false`, `FALSE`, `0`, `no` -> `off` and `on`, `ON`, `true`, `TRUE`, `1`, `yes` -> `on`.
- Committed and pushed directly to `origin/main` with commit message: `fix: align workflow music_bed input with run_batch CLI`.

## Still Needs Fixing / Pending
- Re-run `.github/workflows/edit_batch.yml` on the real 42s Tanglish Drive clip on GitHub Actions to verify end-to-end Phase 1 rendering (`ffmpeg`, `faster-whisper`, `scipy`, `cv2`, `numpy`, `InterVariable.ttf` via `libass`, `CHECK X pass, Y warn, Z fail`, and `loudnorm` 48 kHz AAC output).
- `antigravity-reel-kit` archive remains unavailable on this VM (noted previously in `PROJECT_STATE.md`).

## Recommendations for Gemini
1. Re-dispatch `.github/workflows/edit_batch.yml` on the real 42s Tanglish clip with `style: lesson`, `formats: reel_9x16`, `caption_language: tanglish`, `audio_clean_mode: light`, `music_bed: off`, `whisper_chunks: true` (verify dropdown now renders string options `off` and `on`, not `false`/`true`).
2. Inspect `CHECK X pass, Y warn, Z fail`, `loudnorm` LUFS / true-peak, `*_preview.png` (`InterVariable.ttf` rendering), and `[faces]` tracking stats from the uploaded run artifact.
3. Optionally test a second run with `audio_clean_mode: strong` + `music_bed: on` before starting Phase 2 (sparse-interval Remotion overlays).
