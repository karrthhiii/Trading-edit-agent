# PROJECT_STATE.md — Shared Memory (`Trading-edit-agent`)

Last Updated: 2026-12-29
Active Phase: Steps 1–4 Complete + Artifact-Only `UPDATE.md` Rule

## Current Architecture
- **Repo:** `karrthhiii/Trading-edit-agent` (`main` branch)
- **Runtime:** Python 3.12 stdlib + `ffmpeg`/`ffprobe` + `gdown` on GitHub Actions (`ubuntu-latest`)
- **Budget:** ₹0 / $0 strictly

## Completed Components
- [x] Folders: `inbox/`, `specs/`, `out/`, `pipeline/` (each with `.gitkeep`)
- [x] Ignore rules: `.gitignore`, `.antigravityignore`
- [x] Permanent rules & state: `AGENTS.md`, `GEMINI.md`, `PROJECT_STATE.md` (Rule 5 now enforces user-facing `UPDATE.md` artifact + link-only chat reply across all future chats)
- [x] Sample spec: `specs/episode_01.json`
- [x] Pipeline package: `pipeline/__init__.py`, `pipeline/ingest.py`, `pipeline/silence_cut.py`, `pipeline/render.py`
- [x] Batch orchestrator: `run_batch.py`
- [x] Cloud workflow: `.github/workflows/edit_batch.yml`
- [x] Unit tests: `tests/test_pipeline.py` (12/12 passing)
- [x] Handoff log: `UPDATE.md` (repo + user-facing artifact)

## Intentionally Deferred (Not Built Yet)
- [ ] B-roll search / sourcing
- [ ] Whisper transcription & burned-in captions

## Next Recommended Action
1. Trigger `.github/workflows/edit_batch.yml` manually on GitHub Actions with `smoke_test: true` and `dry_run: false`.
2. Inspect uploaded artifacts (`out/` and `STATUS.md`) to confirm end-to-end synthetic render, silence cutting, audio loudnorm, and disclaimer drawtext.
