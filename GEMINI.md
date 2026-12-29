# GEMINI.md — Permanent Project Rules (`Trading-edit-agent`)

## Cost & Stack Hard Rule
- **Strictly ₹0 / $0**: Python 3.12 standard library + `ffmpeg` / `ffprobe` + `gdown` on GitHub Actions (`ubuntu-latest`).
- **Zero paid APIs, SaaS, or cloud GPUs.** Do not add third-party paid SDKs or external rendering services.

## Editorial & Compliance Hard Rule
- **Educational trading commentary only.**
- Never invent, imply, or fabricate P&L numbers, win rates, returns, or profit guarantees in titles, hooks, disclaimers, captions, or reports.
- Every rendered output must carry the safe-zone educational disclaimer:
  `"Educational commentary only. Not financial advice."`

## Non-Blocking Execution Rule
- Never stall waiting for user input or ask mid-run questions during automated/batch runs.
- On missing inputs, corrupted files, unsupported URLs, download errors, missing binaries (`ffmpeg`/`ffprobe`/`gdown`), or missing fonts:
  - Record clear, structured entries under `BLOCKED` in `out/<episode_id>_REPORT.md`.
  - Do not crash the batch pipeline unless an unrecoverable syntax/spec error makes reporting impossible.

## Scope & Architecture
- **Implemented (Steps 1–4):**
  - Repository structure, rules, and ignores.
  - Spec schema (`specs/episode_01.json`).
  - `pipeline/ingest.py` (local path, Google Drive via `gdown`, direct URL via `urllib.request`, `ffprobe` metadata).
  - `pipeline/silence_cut.py` (pure-Python interval math + FFmpeg `silencedetect`, `short_form` and `yt_talk` profiles, EDL JSON).
  - `pipeline/render.py` (low-memory segment trimming in `tmp/segments/` + concat demuxer, 9:16 `blur_bg_pad` & `full_frame`, 16:9 `yt_talk`, safe-zone disclaimer `drawtext`, audio `highpass=f=80,loudnorm=I=-14:TP=-1.5:LRA=11` AAC 192k, H.264 `libx264` `-preset veryfast -crf 22 -pix_fmt yuv420p -movflags +faststart`).
  - `run_batch.py` (`--spec`, `--video-url`, `--local-path`, `--dry-run`; writes `out/<episode_id>_REPORT.md` and root `STATUS.md` <20 lines).
  - `.github/workflows/edit_batch.yml` (`workflow_dispatch` with `spec_path`, `video_url`, `dry_run`, `smoke_test`).
  - `tests/test_pipeline.py` (`unittest`).
- **Out of Scope (Do NOT implement yet):**
  - B-roll search / auto-fetching.
  - Whisper / automated transcription & captions.

## Verification Standard
- Keep all unit tests runnable offline with Python 3.12 stdlib only:
  `python3 -m unittest discover -s tests -v`
- Keep dry-run runnable without `ffmpeg` installed:
  `python3 run_batch.py --spec specs/episode_01.json --dry-run`
- Always leave `UPDATE.md` updated at handoff using the standard 5-section format.
