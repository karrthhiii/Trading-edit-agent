# PROJECT_STATE.md — Shared Memory (`Trading-edit-agent`)

Last Updated: 2026-12-29
Active Phase: QA Fixes + 5 One-Tap Video Style Presets Complete

## Current Architecture
- **Repo:** `karrthhiii/Trading-edit-agent` (`main` branch)
- **Runtime:** Python 3.12 stdlib + `ffmpeg`/`ffprobe` + `gdown` + `faster-whisper` (CPU `int8`) on GitHub Actions (`ubuntu-latest`)
- **Budget:** ₹0 / $0 strictly (optional free-tier secrets only: `PIXABAY_API_KEY`, `COVERR_API_KEY`, `CF_ACCOUNT_ID`, `CF_API_TOKEN`)

## Completed Components
- [x] Folders & ignores: `inbox/`, `specs/`, `out/`, `pipeline/`, `config/`, `assets/music/{lesson,motivational,emotional,update,conversation}/`, `.gitignore`, `.antigravityignore`
- [x] Permanent rules & state: `AGENTS.md`, `GEMINI.md`, `PROJECT_STATE.md` (Rule 6 updated to reflect active full pro-editor pipeline)
- [x] Specs: `specs/episode_01.json` (`mode: "trading"`), `specs/podcast_template.json` (`mode: "podcast"`)
- [x] Style presets: `pipeline/styles.py` (`lesson`, `motivational`, `emotional`, `update`, `conversation`: silence pacing, caption style, video color grade, disclaimer rule, music dir, B-roll mood suffix)
- [x] Ingest & metadata: `pipeline/ingest.py` (`gdown <file_id> -O <output_path>` without deprecated `--fuzzy`, HTML permission-page check)
- [x] Silence cutting: `pipeline/silence_cut.py` (`short_form`, `yt_talk`, `podcast` profiles + `profile_override` for styles)
- [x] Auto-captions: `pipeline/captions.py` + `config/trading_glossary.txt` (post-cut `faster-whisper` CPU `int8`, `.srt` + mobile-safe 9:16 `.ass` with style `uppercase`, `font_size`, `highlight_color`)
- [x] Zero-cost B-roll: `pipeline/broll.py` (local `inbox/` -> Pixabay -> Coverr -> Cloudflare FLUX Ken Burns `zoompan` -> FFmpeg slate card; 24h cache in `tmp/cache/`; mood keyword suffix from style)
- [x] Renderer: `pipeline/render.py` (9:16 top-zone disclaimer `y=150`, 16:9 bottom `h-th-60`, optional `video_grade`, trading & podcast audio mastering, post-concat B-roll + `.ass` burn-in, optional `-22dB` sidechain-ducked background music mix)
- [x] Automated QC & previews: `pipeline/qc.py` (`ffprobe`, `blackdetect`, `freezedetect=d=3`, `volumedetect`, PASS/FAIL table, 4x2 PNG contact sheets)
- [x] Batch orchestrator: `run_batch.py` (`--style` CLI flag, report includes style preset, music status, QC table, B-roll licenses, YouTube chapters in podcast mode, concise `STATUS.md`)
- [x] Cloud workflow: `.github/workflows/edit_batch.yml` (`style` dropdown input, `faster-whisper`, `actions/cache@v4` for pip & HuggingFace, optional B-roll secrets)
- [x] Unit tests: `tests/test_pipeline.py` (29/29 passing)
- [x] Handoff log: `UPDATE.md` (repo + user-facing artifact)

## Next Recommended Action
1. Trigger `.github/workflows/edit_batch.yml` manually on GitHub Actions using the new `style` dropdown (e.g., `lesson` or `motivational`) with your public Google Drive link (`dry_run: false`, `smoke_test: false`) or `smoke_test: true`.
2. Inspect `out/<episode_id>_REPORT.md` and `*_preview.png` sheets to verify top-zone `y=150` disclaimer on `lesson`, no false freeze failure on 2s slate cards, and clean style grade/captions.
3. Optionally drop royalty-free `.mp3`/`.wav` tracks into `assets/music/<style>/` to activate automatic `-22dB` sidechain-ducked background music.
