# PROJECT_STATE.md — Shared Memory (`Trading-edit-agent`)

Last Updated: 2026-12-29
Active Phase: Core 4 Fixes (Caption Sync/Glyphs/Wrapping, Natural Pause Cuts, Rumble/Mumble Cleanup, ~2x Render Speed) Complete

## Current Architecture
- **Repo:** `karrthhiii/Trading-edit-agent` (`main` branch)
- **Runtime:** Python 3.12 stdlib + `ffmpeg`/`ffprobe` + `gdown` + `faster-whisper` (`small`, CPU `int8`, `beam_size=2`, `cpu_threads`, anti-loop kwargs, NumPy `float32` WAV input) + `numpy` + `av>=11,<19` on GitHub Actions (`ubuntu-latest`) with cached `.venv` & `~/.cache/huggingface`
- **Budget:** ₹0 / $0 strictly (all optional free-tier secrets: `GEMINI_API_KEY`, `GEMINI_MODEL`, `CF_ACCOUNT_ID`, `CF_API_TOKEN`, `PIXABAY_API_KEY`, `COVERR_API_KEY`; runs cleanly with zero secrets set)

## Completed Components
- [x] Folders & ignores: `inbox/`, `specs/`, `out/`, `pipeline/`, `config/`, `assets/music/{lesson,motivational,emotional,update,conversation}/`, `assets/sfx/{whoosh,pop,riser}.wav`, `requirements.txt` (`gdown`, `faster-whisper`, `numpy`, `av>=11,<19`), `.gitignore`, `.antigravityignore`
- [x] Permanent rules & state: `AGENTS.md`, `GEMINI.md`, `PROJECT_STATE.md`
- [x] Specs: `specs/episode_01.json` (`mode: "trading"`), `specs/podcast_template.json` (`mode: "podcast"`)
- [x] Style presets (relaxed natural pacing & comfortable fonts): `pipeline/styles.py` (`lesson`: `0.80s`/`0.18s`/`50px`, `motivational`: `0.55s`/`0.15s`/`54px`, `emotional`: `1.00s`/`0.22s`/`48px`, `update`: `0.65s`/`0.16s`/`52px`, `conversation`: `0.90s`/`0.20s`/`48px`)
- [x] Ingest & metadata: `pipeline/ingest.py` (`gdown <file_id> -O <output_path>` without deprecated `--fuzzy`, HTML permission-page check)
- [x] Adaptive denoised silence cutting: `pipeline/silence_cut.py` (2-pole `115Hz` highpass + `afftdn=nr=18:nf=-28:tn=1` + gentle `agate` denoised WAV extraction, `volumedetect` adaptive threshold `[-38, -22]` dB, `>=0.18s` breath cushion on long pauses `>1.0s`)
- [x] Bilingual captions engine (anti-loop, clamped, transliterated, wrapped): `pipeline/captions.py` (`base_target` silence-cut timeline; `beam_size=2`, `cpu_threads`, `condition_on_previous_text=False`, `no_speech_threshold=0.6`, `log_prob_threshold=-1.0`, `compression_ratio_threshold=2.2` via `inspect.signature`; word `<=0.9s`, phrase `<=2.6s`, tail `<=0.15s`, strict non-overlap; `detect_suspect_repeats`; pure-Python `transliterate_tamil_to_tanglish` eliminating all `U+0B80–U+0BFF` in `tanglish` mode; ASS `WrapStyle=0`, `MarginL/R>=80`, `2–4` words, `<=22` char `\N` hard-wrap)
- [x] Bilingual AI Director: `pipeline/director.py` (guards empty `GEMINI_MODEL=""`, redacted HTTP error body, `ListModels` 404 retry, strict ASCII/Latin-only Tanglish prompt rule, runs `clamp_and_sanitize_phrases` + Tamil transliteration on `cleaned_captions`, `3.0s` hook fullscreen guard)
- [x] Zero-cost B-roll & AI visuals: `pipeline/broll.py` + `pipeline/visual_generator.py` (unchanged scope; near-black PNG rejection, no blue slate cards)
- [x] Renderer, cleanup, micro-fades & fast zooms: `pipeline/render.py` (`highpass=f=115:p=2,lowpass=f=10000,afftdn=nr=18:nf=-28:tn=1,agate=threshold=0.015:ratio=2.5:attack=15:release=180:range=0.25,acompressor=threshold=-20dB:ratio=2.2:attack=12:release=150:makeup=1.5,loudnorm=I=-14:TP=-1.5:LRA=11` with `ffmpeg -filters` guard; `-ss/-t` duration-exact seek; `25ms` `afade` micro-fades + `aresample=async=1:first_pts=0`; replaced slow talking-head `zoompan` with fast segment-level static `crop+scale` `apply_segment_zooms`; `superfast` preset on CI / `veryfast` locally; 2.5s hook pill, `#F5B700` progress bar, `assets/sfx/*.wav` `-14dB` mix, `-22dB` ducked music mix)
- [x] Automated QC & previews: `pipeline/qc.py` (`ffprobe`, `blackdetect`, `freezedetect=d=3`, `volumedetect`, PASS/FAIL table, 4x2 PNG contact sheets)
- [x] Batch orchestrator: `run_batch.py` (strictly transcribes silence-cut `base_target`, runs fast `apply_segment_zooms`, passes `caption_language` to `cleaned_captions_to_phrases`, logs `[timing] silence=... captions=... director=... render=... qc=... total=...`, `cleaned_captions` count, and suspect repeated segments in `out/<episode_id>_REPORT.md`)
- [x] Cloud workflow: `.github/workflows/edit_batch.yml`
- [x] Unit tests: `tests/test_pipeline.py` (50/50 passing locally and under `CI=true`; `yt_talk` render builder test matches `render.get_x264_preset()`)
- [x] Global agent skills audit: `SKILLS_AUDIT.md` (10 video-editing skills configured in `~/.gemini/config/skills/` incl. `remotion-best-practices/sub-skills/` 13 docs; `pipeline/`, `tests/`, `requirements.txt` untouched)
- [x] Handoff log: `UPDATE.md` (repo + user-facing artifact)

## Next Recommended Action
1. Re-run `.github/workflows/edit_batch.yml` on the same 42s Tanglish Drive clip (`dry_run: false`, `smoke_test: false`, `style: lesson`, `formats: reel_9x16`, `caption_language: tanglish`) and check:
   - `[timing]` total wall time (target ~2x faster without talking-head `zoompan`, with `beam_size=2` and CI `superfast`).
   - `[captions]` sync (`last_end` vs `silence_cut` duration), zero dotted-circle Tamil glyphs, zero edge overflow, and no stuck words.
   - `[silence]` natural breathing room without awkward cuts on short pauses + zero clicks from `25ms` micro-fades.
   - Audio rumble/mumble cleanup between spoken phrases without pumping.
