# PROJECT_STATE.md — Shared Memory (`Trading-edit-agent`)

Last Updated: 2026-12-29
Active Phase: Phase 1 Complete (Branded OFL Fonts, Studio Audio Clean, 10 ms RMS Silence & Retakes, Whisper Chunks, Hair-Safe Face Tracking, Procedural NumPy BGM + Sidechain, Expanded 6-SFX Bank, Stricter QC Gate)

## Current Architecture
- **Repo:** `karrthhiii/Trading-edit-agent` (`main` branch)
- **Runtime:** Python 3.12 stdlib + `ffmpeg`/`ffprobe` + `gdown` + `faster-whisper` (`small`, CPU `int8`, `beam_size=2`, `cpu_threads`, anti-loop kwargs, NumPy `float32` WAV loading) + `numpy` + `scipy` + `pillow` + `opencv-python-headless>=4.8,<5` + `av>=11,<19` on GitHub Actions (`ubuntu-latest`) with cached `.venv` & `~/.cache/huggingface`
- **No Heavy ML / Node in Phase 1:** No `openai-whisper`, `torch`, `send2trash`, `numba`/`earshot`, `yt-dlp`, or Remotion/Node (Remotion reserved for Phase 2).
- **Budget:** ₹0 / $0 strictly (all optional free-tier secrets: `GEMINI_API_KEY`, `GEMINI_MODEL`, `CF_ACCOUNT_ID`, `CF_API_TOKEN`, `PIXABAY_API_KEY`, `COVERR_API_KEY`; runs cleanly with zero secrets set)

## Completed Components
- [x] Bundled OFL-1.1 fonts: `assets/fonts/{InterVariable.ttf,InterVariable-Italic.ttf,JetBrainsMono-Variable.ttf,Inter-LICENSE.txt,JetBrainsMono-OFL.txt}` (fetched from official `rsms/inter` v4.1 & `JetBrains/JetBrainsMono` upstreams because `antigravity-reel-kit` zip was not present on VM; auto-fallback to `DejaVu Sans` if absent; `Noto Sans Tamil` kept for `tamil`)
- [x] Expanded original SFX bank (6 WAVs, 44.1 kHz mono 16-bit PCM): `assets/sfx/{whoosh,pop,riser,click,stamp,tick}.wav` + `assets/sfx/CREDITS.md` (`earshot` skipped — MIT & no `torch` in base, but pulls `numba>=0.58`/`llvmlite` + `soundfile` + `soxr`)
- [x] Slim dependencies: `requirements.txt` (`gdown`, `faster-whisper`, `numpy`, `scipy`, `pillow`, `opencv-python-headless>=4.8,<5`, `av>=11,<19`)
- [x] Studio voice cleanup: `pipeline/audio_clean.py` (`--audio-clean-mode light|strong`, default `light`; EQ/de-esser/compressor/limiter polish chain guarded by `resolve_compatible_audio_filter()`; `strong` adds 48 kHz NumPy+SciPy STFT/ISTFT spectral gate using quietest 15% frames, `0.72` decay, `uniform_filter`, `0.06` room-tone floor; `--ab-audio` snippet WAV helper)
- [x] Style presets (relaxed natural pacing & comfortable fonts): `pipeline/styles.py` (`lesson`: `0.80s`/`0.18s`/`50px`, `motivational`: `0.55s`/`0.15s`/`54px`, `emotional`: `1.00s`/`0.22s`/`48px`, `update`: `0.65s`/`0.16s`/`52px`, `conversation`: `0.90s`/`0.20s`/`48px`)
- [x] Ingest & metadata: `pipeline/ingest.py` (`gdown <file_id> -O <output_path>`, HTML check, `audio_sample_rate` exposed for 48 kHz AAC QC)
- [x] Silence cutting & retakes: `pipeline/silence_cut.py` (Phase 1 polish WAV extraction, adaptive `[-38, -22]` dB `silencedetect`, `>=0.18s` long-pause breath cushion, NumPy 10 ms RMS quiet-frame detector `floor + 12 dB`, word-interval overlap protection, report-only `--detect-retakes` repeated 3-word phrase flagger within `8.0s` with overlap deduplication)
- [x] Bilingual captions engine: `pipeline/captions.py` (silence-cut `base_target` timeline; `resolve_caption_font()` bundled `Inter` -> `DejaVu Sans` fallback / `Noto Sans Tamil`; optional `--whisper-chunks` `4.0s`/`0.5s` overlap mode keeping `language=None` per chunk in `tanglish`; `>3.0s` raw stuck-word warnings; anti-loop kwargs; word `<=0.9s`, phrase `<=2.6s`, non-overlap; Tamil-to-Tanglish transliteration; `WrapStyle=0`, `MarginL/R>=80`, `<=22` char wrap)
- [x] Bilingual AI Director: `pipeline/director.py` (guards empty `GEMINI_MODEL=""`, redacted HTTP error body, `ListModels` 404 retry, ASCII-only Tanglish prompt rule, `3.0s` hook fullscreen guard)
- [x] Hair-safe 2 fps face tracking: `pipeline/faces.py` (OpenCV Haar cascade, half-res `540x960`, 2 fps, `0.12*h` top / `1.25*h` height padding, median outlier rejection `0.2`, `>= max(2, len//5)` hits, `HAIR_PAD=0.09` / `HAIR_MIN=0.05`, graceful fallback without `cv2`)
- [x] Procedural NumPy BGM: `pipeline/bgm.py` (48 kHz mono electric-piano/pluck/bass/soft-drum loop, `tanh` soft clip, intro build + `1.8s` fade-out, configurable `--bpm` & `--music-bed on|off` default `off`)
- [x] Zero-cost B-roll & AI visuals: `pipeline/broll.py` + `pipeline/visual_generator.py` (near-black PNG rejection, no blue slate cards)
- [x] Renderer: `pipeline/render.py` (Phase 1 polish chain, `48000 Hz` AAC output everywhere, `amix normalize=0`, `sidechaincompress` ducking with fallback, hair-safe static `crop+scale` zooms wired to `faces.py`, `25ms` `afade`, CFR 30 fps, CI `superfast` / local `veryfast`, bundled `fontsdir`, 2.5s hook pill, `#F5B700` progress bar, 6-SFX `adelay` mix)
- [x] Automated QC & preflight: `pipeline/qc.py` (`ffprobe` `h264`/`1080x1920`/`30fps`/`aac`/`48000 Hz`, `duration_delta <= 0.25s`, `loudnorm` JSON `-15.0..-13.0 LUFS` & `<= -1.5 dBTP`, `blackdetect`, `freezedetect`, IG Reels safe zones `SAFE_TOP=270`/`GUIDE_Y=1480`/`ICONS_X=920`/`ICONS_Y=1220`, caption overlaps/read-time/`tanglish` Tamil-leak/line-wrap, SFX proximity `0.4s`, `CHECK X pass, Y warn, Z fail` summary, 4x2 PNG contact sheets)
- [x] Batch orchestrator & workflow: `run_batch.py` + `.github/workflows/edit_batch.yml` (quoted `"off"`/`"on"` YAML 1.1 `music_bed` options, normalized shell input bindings, `normalize_music_bed()` accepting `off`/`on` plus `false`/`0`/`no`/`""`/`true`/`1`/`yes`, `normalize_style_arg()` removing empty `""` from `--style` usage while keeping omitted `None` for podcast specs; `--ab-audio`, `--detect-retakes`, `--bpm` CLI flags)
- [x] Global agent skills audit: `SKILLS_AUDIT.md` (10 video-editing skills in `~/.gemini/config/skills/` incl. 13 Remotion sub-skills)
- [x] Unit tests: `tests/test_pipeline.py` (61/61 passing locally and under `CI=true`, incl. workflow-to-CLI alignment guard test)
- [x] Handoff log: `UPDATE.md` (repo + user-facing artifact)

## Next Recommended Action
1. Re-run `.github/workflows/edit_batch.yml` on the real 42s Tanglish Drive clip with default clean flags (`style: lesson`, `formats: reel_9x16`, `caption_language: tanglish`, `audio_clean_mode: light`, `music_bed: off`, `whisper_chunks: true` to test mixed-language chunking) and inspect:
   - `CHECK X pass, Y warn, Z fail` summary, `loudnorm` LUFS / true-peak, and `48000 Hz` AAC output.
   - `InterVariable.ttf` rendering cleanly in `libass` on Ubuntu (`fontsdir=assets/fonts`) — verify zero fallback/spacing glitches on `*_preview.png`.
   - `[faces]` detection stats and hair-safe punch-in headroom.
   - Optional second test run with `audio_clean_mode: strong` + `music_bed: on` if room noise remains noticeable.
2. Once Phase 1 real-clip QC is green, proceed to Phase 2 (optional cached sparse-interval Remotion WebM VP9 alpha overlay track).
