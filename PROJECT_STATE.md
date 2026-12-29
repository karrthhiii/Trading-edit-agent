# PROJECT_STATE.md — Shared Memory (`Trading-edit-agent`)

Last Updated: 2026-12-29
Active Phase: 5 Root-Cause Production Fixes + Built-In WAV SFX + Hook Pill & Progress Bar Complete

## Current Architecture
- **Repo:** `karrthhiii/Trading-edit-agent` (`main` branch)
- **Runtime:** Python 3.12 stdlib + `ffmpeg`/`ffprobe` + `gdown` + `faster-whisper` (`small`, CPU `int8`, auto-detect, NumPy `float32` WAV input) + `numpy` + `av>=11,<19` on GitHub Actions (`ubuntu-latest`) with cached `.venv` (`requirements.txt`) & `~/.cache/huggingface`
- **Budget:** ₹0 / $0 strictly (all optional free-tier secrets: `GEMINI_API_KEY`, `GEMINI_MODEL`, `CF_ACCOUNT_ID`, `CF_API_TOKEN`, `PIXABAY_API_KEY`, `COVERR_API_KEY`; runs cleanly with zero secrets set)

## Completed Components
- [x] Folders & ignores: `inbox/`, `specs/`, `out/`, `pipeline/`, `config/`, `assets/music/{lesson,motivational,emotional,update,conversation}/`, `assets/sfx/{whoosh,pop,riser}.wav`, `requirements.txt` (`gdown`, `faster-whisper`, `numpy`, `av>=11,<19`), `.gitignore` (negates `!assets/sfx/*.wav` & `!assets/sfx/*.mp3`), `.antigravityignore`
- [x] Permanent rules & state: `AGENTS.md`, `GEMINI.md`, `PROJECT_STATE.md`
- [x] Specs: `specs/episode_01.json` (`mode: "trading"`), `specs/podcast_template.json` (`mode: "podcast"`)
- [x] Style presets: `pipeline/styles.py` (`lesson`, `motivational`, `emotional`, `update`, `conversation`)
- [x] Ingest & metadata: `pipeline/ingest.py` (`gdown <file_id> -O <output_path>` without deprecated `--fuzzy`, HTML permission-page check)
- [x] Adaptive denoised silence cutting: `pipeline/silence_cut.py` (`extract_denoised_wav` using `afftdn=nf=-25`, `volumedetect` mean-volume probing, adaptive `noise_db` clamped `[-38, -22]` dB with retry when 0 pauses found, `removed_duration` + `silence_count` logged in EDL & report)
- [x] Bilingual captions engine: `pipeline/captions.py` + `config/trading_glossary.txt` (`load_wav_float32` via stdlib `wave` + `numpy`, never passes file path string to `model.transcribe` to prevent PyAV 19 `metadata_errors` crash; logs installed `faster-whisper` & `av` versions on failure; `small` CPU `int8`, `language=None`, `tanglish`/`english`/`tamil`, kinetic pop-in ASS with `BorderStyle=1` outline and `bottom>=300` safe zones)
- [x] Bilingual AI Director: `pipeline/director.py` (guards empty `GEMINI_MODEL=""` and strips `GEMINI_API_KEY`; redacted HTTP error body logging; automatic `GET /v1beta/models` `ListModels` discovery & single retry on HTTP 404 selecting newest non-preview `flash` `generateContent` model; `hook_text` field; enforces no `fullscreen` overlays in opening `3.0s` hook; dark-slate editorial prompts; deterministic local fallback)
- [x] Zero-cost B-roll & AI visuals: `pipeline/broll.py` + `pipeline/visual_generator.py` (near-black image rejection `<15/255` mean luma or `>85%` near-black pixels via Pillow/FFmpeg/pure-stdlib PNG decoder before `zoompan`; deletes poisoned cache PNGs; dark-slate `#1e293b` prompt guides; `split_top`/`pip`/`fullscreen` 30fps CFR motion clips; clean skip with no blue slate cards)
- [x] Renderer, SFX, Hook Pill & Progress Bar: `pipeline/render.py` (universal `afftdn` voice denoising across all modes/styles; CFR 30 fps `setpts`/`asetpts`; dynamic `zoompan` punch-ins, stacked overlays, compact callouts, 2.5s gold-on-slate top hook pill for `lesson`/`motivational`, animated 4px `#F5B700` bottom progress bar via FFmpeg `overlay` `x`; hardened `.ass` path escaping + `:fontsdir='/usr/share/fonts'`; `assets/sfx/{whoosh,pop,riser}.wav` `-14dB` `adelay` mix; `-22dB` ducked music mix)
- [x] Automated QC & previews: `pipeline/qc.py` (`ffprobe`, `blackdetect`, `freezedetect=d=3`, `volumedetect`, PASS/FAIL table, 4x2 PNG contact sheets)
- [x] Batch orchestrator: `run_batch.py` (`--style`, `--formats` default `reel_9x16`, `--caption-language` default `tanglish`, `--use-spec-broll` flag ignoring stale template `broll_cues` on custom `--video-url`, denoised WAV extraction before `silencedetect`, `## Silence Cutting` report section, `[silence]`/`[captions]`/`[director]`/`[visuals]`/`[sfx]` live single-line stdout logs)
- [x] Cloud workflow: `.github/workflows/edit_batch.yml` (cached `.venv` keyed on `requirements.txt` — auto-rebuilds with `av>=11,<19` & `numpy`; cached HuggingFace `small`; conditional `apt-get` with `fonts-noto-core`; `formats` & `caption_language` dropdowns; 6 optional secrets)
- [x] Unit tests: `tests/test_pipeline.py` (45/45 passing)
- [x] Handoff log: `UPDATE.md` (repo + user-facing artifact)

## Next Recommended Action
1. Re-run `.github/workflows/edit_batch.yml` on the same 42s Tanglish Drive video (`dry_run: false`, `smoke_test: false`, `formats: reel_9x16`, `caption_language: tanglish`, `style: lesson` or `motivational`) to confirm:
   - Cached `.venv` rebuilds automatically with `numpy` + `av>=11,<19`
   - `[captions] ok=True` with non-zero detected Tanglish/Tamil/English lines
   - `[director]` succeeds via configured or auto-discovered Flash model (or logs redacted HTTP details)
   - `[silence]` cuts real pauses (`removed_duration > 0`)
   - `[sfx]` mixes `whoosh.wav` / `pop.wav` / `riser.wav` cleanly
   - Zero near-black fullscreen overlays (`blackdetect: PASS`), crisp 2.5s hook pill, and animated gold progress bar.
