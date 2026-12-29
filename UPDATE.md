# UPDATE.md

## Step Completed
Complete Tamil / English / Tanglish AI Director + AI Visuals + Audio Denoising / CFR / SFX + Workflow Caching + Bug-Fix upgrade (`v0.4.0`), strictly ₹0 / $0 (Python 3.12 stdlib + open-source tools + optional free-tier secrets).

## Files Created / Updated
- **Created:**
  - `pipeline/director.py` — Bilingual Tamil/English/Tanglish AI Director calling Gemini REST API via stdlib `urllib.request` (`GEMINI_API_KEY`, default `GEMINI_MODEL=gemini-2.5-flash`), saving Remotion-ready `out/<episode_id>/<episode_id>_edit_plan.json` (`cleaned_captions`, `retake_cuts`, `zooms` clamped `1.08–1.15`, `visual_cues`, `callouts`, `sfx_cues`, `viral_clips` for >90s videos), with non-blocking deterministic local fallback on missing key or HTTP 429.
  - `pipeline/visual_generator.py` — Cloudflare Workers AI FLUX/SDXL generator (`CF_ACCOUNT_ID` + `CF_API_TOKEN`) with dark-mode style-matched prompts, 24h disk cache, `split_top`/`pip`/`fullscreen` dimension sizing, smooth 3s 30 fps CFR `zoompan` motion clips (`push_in`, `pan_right`, `pan_left`), and clean skip when keys are absent.
  - `requirements.txt` — `gdown`, `faster-whisper` for cached `.venv` builds.
  - `assets/sfx/.gitkeep` — Drop-in folder for optional `whoosh.mp3`, `pop.mp3`, `riser.mp3`.
- **Updated:**
  - `config/trading_glossary.txt` — Expanded with ICT/SMC terms (`BOS`, `CHoCH`, `MSS`, `Inducement`, `Displacement`, `Killzone`, etc.) and Tanglish/Tamil-English code-switching phrases (`Market open aagumbothu`, `liquidity sweep paarunga`, `order block react aaguthu`, etc.).
  - `pipeline/captions.py` — Upgraded default `faster-whisper` model to `small` (CPU `int8`, `language=None` auto-detect, `vad_filter=True`, `word_timestamps=True`), added denoised WAV extraction helper (`afftdn=nf=-25`), saves `out/<episode_id>/<episode_id>_words.json`, added `--caption-language` support (`tanglish`/`english` -> `DejaVu Sans`, `tamil` -> `Noto Sans Tamil`), kinetic word-by-word pop-in ASS (`BorderStyle=1` bold dark outline, `\t(\fscx112\fscy112)` with `{\r}` isolation), strict mobile safe zones (`bottom>=300`, `top>=180`, `sides>=70`), `cleaned_captions_to_phrases`, and `count_ass_dialogue_lines`.
  - `pipeline/broll.py` — Removed `build_slate_card_cmd` and the full-screen blue slate-card fallback completely (skips cleanly so speaker is never covered); enforced 30 fps CFR (`-fps_mode cfr -r 30`, `setpts=PTS-STARTPTS`) on Ken Burns clips.
  - `pipeline/render.py` — Applied universal voice denoising (`highpass=f=85,lowpass=f=12000,afftdn=nf=-25,acompressor=threshold=-18dB:ratio=3:attack=10:release=120,loudnorm=I=-14:TP=-1.5:LRA=11`) across ALL modes and styles; forced CFR 30 fps (`-fps_mode cfr -r 30`, `setpts=PTS-STARTPTS`, `asetpts=PTS-STARTPTS`) on every segment and post-overlay export; added `build_zoom_filter` (`zoompan` `d=1` using `on/30`), stacked `split_top`/`pip`/`fullscreen` overlay placement, compact upper-middle callout badges, hardened `escape_filter_path` (escaping `\`, `:`, `[`, `]`, `,`, `;`, `'`) + optional `:fontsdir='/usr/share/fonts'`, and `find_sfx_map` / `build_sfx_mix_cmd` / `mix_sfx_cues` (`adelay` at `-14dB`).
  - `pipeline/__init__.py` — Exported `director` and `visual_generator`; bumped version to `0.4.0`.
  - `run_batch.py` — Added `--formats` (`reel_9x16`, `yt_short`, `yt_talk`, `all`; default `reel_9x16`) and `--caption-language` (`tanglish`, `english`, `tamil`; default `tanglish`), integrated Whisper `small` -> `*_words.json` -> AI Director -> `*_edit_plan.json` -> rebuilt `.srt`/`.ass` from `cleaned_captions` -> AI visual generator -> dynamic post-overlay pass (disclaimer burned once cleanly after zooms/overlays) -> SFX mix -> music mix -> QC; expanded `out/<episode_id>_REPORT.md` (detected language, caption line count, font, AI Director summary, SFX status) and `STATUS.md`.
  - `.github/workflows/edit_batch.yml` — Added cached Python `.venv` (`hashFiles('requirements.txt')`), updated HuggingFace cache key to `hf-whisper-small-`, conditional `apt-get` checking `ffmpeg` + `DejaVuSans.ttf` + `NotoSansTamil` (installs `fonts-noto-core` if missing), `formats` and `caption_language` `workflow_dispatch` dropdowns, and all 6 optional secrets (`GEMINI_API_KEY`, `GEMINI_MODEL`, `CF_ACCOUNT_ID`, `CF_API_TOKEN`, `PIXABAY_API_KEY`, `COVERR_API_KEY`).
  - `tests/test_pipeline.py` — Expanded from 29 to **38 tests** covering every upgraded requirement.
  - `out/episode_01_REPORT.md`, `STATUS.md`, `PROJECT_STATE.md`, `UPDATE.md` — Updated and verified via dry-run.

## What Was Fixed / Verified
- `git status` clean-start check confirmed repo was clean on `origin/main` (`a6e813d`).
- `python3 -m unittest discover -s tests -v`: **Ran 38 tests in 0.046s — OK** (covering no blue slate-card fallback, universal `afftdn` denoising across trading/podcast, CFR 30 fps flags + `setpts`/`asetpts`, `small` model default + Tanglish glossary, `tanglish`/`english`/`tamil` fonts + `\t(\fscx112\fscy112)` pop-in + `bottom>=300` safe zones, hardened `.ass` filter escaping with `fontsdir`, AI Director Tanglish cleanup/clamping + missing-key & HTTP 429 fallback, Cloudflare visual generator + stacked layout dimensions + clean skip, `split_top`/`pip`/`fullscreen` + zooms + callouts builders, `--formats` filtering & CLI flags, SFX `adelay` `-14dB` mixing & empty-folder skip, and workflow YAML config checks).
- `python3 -m py_compile run_batch.py pipeline/*.py tests/test_pipeline.py`: **Exit 0**.
- `python3 run_batch.py --spec specs/episode_01.json --dry-run`: **Exit 0**, `DRY_RUN (trading/lesson/tanglish)`, 1 planned output (`reel_9x16`).
- `python3 run_batch.py --spec specs/episode_01.json --style motivational --formats reel_9x16 --caption-language tanglish --dry-run`: **Exit 0**, `DRY_RUN (trading/motivational/tanglish)`, 1 planned output (`reel_9x16`), AI Director local preview (3 zooms, 3 sfx_cues), B-roll cleanly `skipped` (no blue slate card), SFX & music cleanly skipped, `0` blocked.
- Committed and pushed cleanly to `origin/main`.

## Still Needs Fixing / Pending
- End-to-end cloud render verification on GitHub Actions (`ffmpeg`/`ffprobe`/`faster-whisper` are not preinstalled in this local sandbox VM, so real MP4 rendering, Whisper `small` accuracy on Tamil/Tanglish speech, `Noto Sans Tamil` glyph shaping in `libass`, and `zoompan`/`overlay`/`adelay` runtime timings should be confirmed in a real workflow run).
- `GEMINI_API_KEY`, `CF_ACCOUNT_ID`, `CF_API_TOKEN` are optional free-tier secrets not yet populated; until added, runs operate cleanly using local deterministic zooms + raw Whisper captions and skip AI visuals without error.
- `assets/sfx/` (`whoosh.mp3`, `pop.mp3`, `riser.mp3`) and `assets/music/<style>/` are empty by default until royalty-free files are added.
- `retake_cuts` are currently exported in `*_edit_plan.json` (non-destructive) so Whisper and `.ass` caption timestamps stay perfectly locked; wiring an optional second-pass retake trim is ready for the next phase.

## Recommendations for Gemini

### Top 5 ₹0 Pro-Editor Upgrades (Ranked by Visual Impact vs. GitHub Actions Render Speed)
1. **Interactive Hook Banner + Smooth Animated Progress Bar (FFmpeg `drawbox` / `t/duration`, +<2% CPU render time):**
   Adding a crisp 2-second top hook title pill (sourced from `edit_plan.json` or `spec["hook"]`) and a subtle 4px bottom accent progress bar directly in `build_post_overlay_cmd` gives instant retention polish comparable to top finance reels with virtually zero render overhead.
2. **Pre-rendered CC0 SFX + Subtle Ambient Beds in Repo (`assets/sfx/` & `assets/music/`, +~1% render time):**
   Committing 3 tiny (<30 KB) CC0 `.mp3` files (`whoosh.mp3`, `pop.mp3`, `riser.mp3`) and lightweight loopable beds unlocks the already-wired `-14dB` SFX mixing and `-22dB` sidechain-ducked music immediately—huge perceived production-value jump for almost zero CPU cost.
3. **Remotion Headless Templates Consuming `*_edit_plan.json` (Chart Callouts & Kinetic Tamil Typography, +20–35% render time):**
   Since `edit_plan.json` is now Remotion-ready, rendering transparent WebM/PNG motion-graphic overlays (candlestick breakdown SVG diagrams, smooth spring-eased Tamil/Tanglish lower thirds, animated risk-reward calculators) on free GitHub Actions Chromium replaces static text boxes with true studio-grade motion design—use selectively only on `visual_cues` windows to keep CI runs fast.
4. **Two-Pass `retake_cuts` Auto-Trim with Word-Timestamp Remapping (+~5–8% render time):**
   Automatically apply Gemini's `retake_cuts` (false starts, stutters, filler clusters) to the EDL and deterministically shift `cleaned_captions` timestamps so dead air and verbal slips vanish completely while keeping captions frame-accurate.
5. **Single-Pass Multi-Format Filtergraph or `whisper.cpp` Quantized Runner (Speed multiplier: ~1.5x–2.5x faster CI):**
   When `formats: all` is chosen, sharing one Whisper `small` transcription + one denoised audio pass and using OpenVINO/int8 CPU threads (`cpu_threads=os.cpu_count()`) or `faster-whisper` `base`/`small` caching drops total GitHub Actions wall time drastically—letting you reserve CPU headroom for higher-quality `visual_cues` and `split_top` chart animations.

### Immediate Next Run Checklist
- Trigger `.github/workflows/edit_batch.yml` with `smoke_test: true`, `style: motivational`, `formats: reel_9x16`, `caption_language: tanglish` first to verify cached `.venv`, `fonts-noto-core`, `afftdn`, CFR 30 fps, `zoompan` punch-ins, and `QC PASS`.
- Next, run on a real 30–60s Tamil/Tanglish Drive clip with `GEMINI_API_KEY` (and optional `CF_ACCOUNT_ID` + `CF_API_TOKEN`) set in GitHub Secrets, and inspect `*_edit_plan.json`, `*_words.json`, `*_REPORT.md`, and `*_preview.png`.
