# PROJECT_STATE.md — Shared Memory (`Trading-edit-agent`)

Last Updated: 2026-12-29
Active Phase: Core Pro-Editor Modules Complete (Steps 1–4 + Captions, B-Roll, Podcast Mode, QC)

## Current Architecture
- **Repo:** `karrthhiii/Trading-edit-agent` (`main` branch)
- **Runtime:** Python 3.12 stdlib + `ffmpeg`/`ffprobe` + `gdown` + `faster-whisper` (CPU `int8`) on GitHub Actions (`ubuntu-latest`)
- **Budget:** ₹0 / $0 strictly (optional free-tier secrets only: `PIXABAY_API_KEY`, `COVERR_API_KEY`, `CF_ACCOUNT_ID`, `CF_API_TOKEN`)

## Completed Components
- [x] Folders & ignores: `inbox/`, `specs/`, `out/`, `pipeline/`, `config/`, `.gitignore`, `.antigravityignore`
- [x] Permanent rules & state: `AGENTS.md`, `GEMINI.md`, `PROJECT_STATE.md`
- [x] Specs: `specs/episode_01.json` (`mode: "trading"`), `specs/podcast_template.json` (`mode: "podcast"`)
- [x] Ingest & metadata: `pipeline/ingest.py` (`gdown <file_id> -O <output_path>` without deprecated `--fuzzy`, HTML permission-page check)
- [x] Silence cutting: `pipeline/silence_cut.py` (`short_form`, `yt_talk`, `podcast` profiles)
- [x] Auto-captions: `pipeline/captions.py` + `config/trading_glossary.txt` (post-cut `faster-whisper` CPU `int8`, `.srt` + mobile-safe 9:16 `.ass`)
- [x] Zero-cost B-roll: `pipeline/broll.py` (local `inbox/` -> Pixabay -> Coverr -> Cloudflare FLUX Ken Burns `zoompan` -> FFmpeg slate card; 24h cache in `tmp/cache/`)
- [x] Renderer: `pipeline/render.py` (trading & podcast audio mastering, blank disclaimer support, post-concat B-roll overlay + `.ass` burn-in for `reel_9x16`/`yt_short`)
- [x] Automated QC & previews: `pipeline/qc.py` (`ffprobe`, `blackdetect`, `freezedetect`, `volumedetect`, PASS/FAIL table, 4x2 PNG contact sheets)
- [x] Batch orchestrator: `run_batch.py` (report includes QC table, B-roll licenses, YouTube chapters in podcast mode, concise `STATUS.md`)
- [x] Cloud workflow: `.github/workflows/edit_batch.yml` (`faster-whisper`, `actions/cache@v4` for pip & HuggingFace, optional B-roll secrets)
- [x] Unit tests: `tests/test_pipeline.py` (25/25 passing)
- [x] Handoff log: `UPDATE.md` (repo + user-facing artifact)

## Next Recommended Action
1. Trigger `.github/workflows/edit_batch.yml` manually on GitHub Actions with `smoke_test: true` and `dry_run: false` (no secrets required to verify fallback slate card, Whisper CPU `int8`, QC table, and 4x2 preview PNGs).
2. Download the artifact (`out/` and `STATUS.md`) and inspect `out/episode_01_REPORT.md` plus `*_preview.png` sheets on mobile.
3. Optionally test `spec_path: specs/podcast_template.json` and add free-tier API secrets (`PIXABAY_API_KEY`, `COVERR_API_KEY`, `CF_ACCOUNT_ID`/`CF_API_TOKEN`) when ready.
