# PROJECT_STATE.md — Shared Memory (`Trading-edit-agent`)

Last Updated: 2026-12-29
Active Phase: Bilingual AI Director (Tamil/English/Tanglish) + AI Visuals + Denoising/CFR/SFX Complete

## Current Architecture
- **Repo:** `karrthhiii/Trading-edit-agent` (`main` branch)
- **Runtime:** Python 3.12 stdlib + `ffmpeg`/`ffprobe` + `gdown` + `faster-whisper` (`small`, CPU `int8`, auto-detect) on GitHub Actions (`ubuntu-latest`) with cached `.venv` (`requirements.txt`) & `~/.cache/huggingface`
- **Budget:** ₹0 / $0 strictly (all optional free-tier secrets: `GEMINI_API_KEY`, `GEMINI_MODEL`, `CF_ACCOUNT_ID`, `CF_API_TOKEN`, `PIXABAY_API_KEY`, `COVERR_API_KEY`; runs cleanly with zero secrets set)

## Completed Components
- [x] Folders & ignores: `inbox/`, `specs/`, `out/`, `pipeline/`, `config/`, `assets/music/{lesson,motivational,emotional,update,conversation}/`, `assets/sfx/`, `requirements.txt`, `.gitignore`, `.antigravityignore`
- [x] Permanent rules & state: `AGENTS.md`, `GEMINI.md`, `PROJECT_STATE.md`
- [x] Specs: `specs/episode_01.json` (`mode: "trading"`), `specs/podcast_template.json` (`mode: "podcast"`)
- [x] Style presets: `pipeline/styles.py` (`lesson`, `motivational`, `emotional`, `update`, `conversation`: silence pacing, caption style, video color grade, disclaimer rule, music dir, B-roll mood suffix)
- [x] Ingest & metadata: `pipeline/ingest.py` (`gdown <file_id> -O <output_path>` without deprecated `--fuzzy`, HTML permission-page check)
- [x] Silence cutting: `pipeline/silence_cut.py` (`short_form`, `yt_talk`, `podcast` profiles + `profile_override` for styles)
- [x] Bilingual captions engine: `pipeline/captions.py` + expanded `config/trading_glossary.txt` (`faster-whisper` `small` CPU `int8`, `language=None` auto-detect, `vad_filter=True`, `word_timestamps=True`, noise-reduced trimmed audio, saves `out/<episode_id>/<episode_id>_words.json`, supports `tanglish`/`english`/`tamil`, kinetic word-by-word pop-in `\t(\fscx112\fscy112)` ASS with `BorderStyle=1` bold dark outline, `DejaVu Sans` / `Noto Sans Tamil`, strict safe zones `bottom>=300`, `top>=180`, `sides>=70`)
- [x] Bilingual AI Director: `pipeline/director.py` (Gemini REST via stdlib `urllib.request`, default `gemini-2.5-flash`, Tamil/English/Tanglish code-switching understanding, Remotion-ready `out/<episode_id>/<episode_id>_edit_plan.json` with `cleaned_captions`, `retake_cuts`, `zooms` `1.08–1.15`, `visual_cues`, `callouts`, `sfx_cues`, `viral_clips` >90s; deterministic local fallback on missing key or HTTP 429)
- [x] Zero-cost B-roll & AI visuals: `pipeline/broll.py` (removed ugly full-screen blue slate card fallback; clean skip when unconfigured; 30fps CFR Ken Burns) + `pipeline/visual_generator.py` (Cloudflare Workers AI FLUX/SDXL via stdlib, dark-mode style-matched prompts, `split_top`/`pip`/`fullscreen` 30fps CFR `zoompan` motion clips, clean skip without CF creds)
- [x] Renderer & SFX: `pipeline/render.py` (universal `highpass=f=85,lowpass=f=12000,afftdn=nf=-25,acompressor=threshold=-18dB:ratio=3:attack=10:release=120,loudnorm=I=-14:TP=-1.5:LRA=11` across ALL modes/styles; `-fps_mode cfr -r 30`, `setpts=PTS-STARTPTS`, `asetpts=PTS-STARTPTS`; dynamic `zoompan` punch-ins, `split_top`/`pip`/`fullscreen` overlays, compact upper-middle callout badges, hardened `.ass` filter path escaping with `:fontsdir='/usr/share/fonts'`, disclaimer burned once in post-pass after zooms/overlays; `assets/sfx/` `whoosh`/`pop`/`riser` `-14dB` `adelay` mixing; `-22dB` sidechain-ducked background music mix)
- [x] Automated QC & previews: `pipeline/qc.py` (`ffprobe`, `blackdetect`, `freezedetect=d=3`, `volumedetect`, PASS/FAIL table, 4x2 PNG contact sheets)
- [x] Batch orchestrator: `run_batch.py` (`--style`, `--formats` default `reel_9x16`, `--caption-language` default `tanglish`, `--dry-run`, rebuilds `.srt`/`.ass` from AI Director `cleaned_captions`, logs detected language, caption line count, font, AI Director summary, SFX/music status, B-roll/AI visuals, QC table, YouTube chapters, concise `STATUS.md`)
- [x] Cloud workflow: `.github/workflows/edit_batch.yml` (cached `.venv` keyed on `requirements.txt`, cached HuggingFace `small`, conditional `apt-get` with `fonts-noto-core`, `formats` & `caption_language` dropdowns, 6 optional secrets passed as env vars)
- [x] Unit tests: `tests/test_pipeline.py` (38/38 passing)
- [x] Handoff log: `UPDATE.md` (repo + user-facing artifact)

## Next Recommended Action
1. Trigger `.github/workflows/edit_batch.yml` on GitHub Actions with `smoke_test: true` (and then a real Tanglish/Tamil/English Drive video) using `formats: reel_9x16` and `caption_language: tanglish` (or `tamil` / `english`).
2. Add optional free-tier repo secrets (`GEMINI_API_KEY`, `CF_ACCOUNT_ID`, `CF_API_TOKEN`) to unlock live Gemini Tanglish cleanup + visual cues + Cloudflare FLUX/SDXL visuals.
3. Optionally drop royalty-free `.mp3`/`.wav` clips into `assets/sfx/` (`whoosh.mp3`, `pop.mp3`, `riser.mp3`) and `assets/music/<style>/`.
4. Review the **Top 5 ₹0 Pro-Editor Upgrades** inside `UPDATE.md` before starting the Remotion/second-pass phase.
