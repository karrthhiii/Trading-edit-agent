# UPDATE.md

## Step Completed
Fixed ONLY the 4 core production issues from the latest 42s GitHub Actions run (`v0.6.0`, strictly ₹0 / $0 — no new visual features, Remotion, or AI image generation added):
1. Caption sync, stuck words, broken Tamil dotted-circle glyphs, and 9:16 edge overflow.
2. Overly aggressive short-pause cuts and hard artificial splices.
3. Audible background rumbling/mumbling boosted between words.
4. ~4-minute run time for a 42s clip (replaced talking-head `zoompan`, faster Whisper + CI preset, stage `[timing]` logs).

## Files Created / Updated
- **Updated:**
  - `pipeline/captions.py` —
    - Anti-loop & speed kwargs inspected via `inspect.signature`: `beam_size=2`, `cpu_threads=max(1, os.cpu_count() or 2)`, `condition_on_previous_text=False`, `no_speech_threshold=0.6`, `log_prob_threshold=-1.0`, `compression_ratio_threshold=2.2`.
    - Safely extracts `no_speech_prob` / `avg_logprob` as numeric floats and filters low-confidence hallucination segments (`no_speech_prob > 0.6` and `avg_logprob < -1.0`).
    - Added `clamp_and_sanitize_phrases()` capping single-word duration `<= 0.9s`, phrase duration `<= 2.6s` (and `<= last_word.end + 0.15s`), and enforcing strict non-overlap (`phrase.end <= next_phrase.start`).
    - Added `detect_suspect_repeats()` flagging identical consecutive 1–2 word phrases separated by `> 1.5s`.
    - Added pure-Python `transliterate_tamil_to_tanglish()` + `has_tamil_unicode()` + `sanitize_caption_text()` guaranteeing ZERO Tamil Unicode (`U+0B80–U+0BFF`) reaches `DejaVu Sans` in `tanglish` mode.
    - Fixed 9:16 edge overflow: `WrapStyle: 0`, `MarginL=80`, `MarginR=80`, comfortable `DEFAULT_FONT_SIZE=50`, `2–4` words max per beat, and `<= 22` char hard-wrap (`\N`).
    - Updated `VOICE_DENOISE_FILTER` to `highpass=f=115:p=2,lowpass=f=10000,afftdn=nr=18:nf=-28:tn=1,agate=threshold=0.015:ratio=2.5:attack=15:release=180:range=0.25`.
  - `pipeline/director.py` — Strengthened `SYSTEM_PROMPT` to require Latin/ASCII-only Romanized Tanglish (strictly forbidding Tamil Unicode `U+0B80–U+0BFF`, `2–4` words, `<= 22` chars, `<= 2.6s`, no overlap) and routed `cleaned_captions` through `captions.sanitize_caption_text()` and `captions.clamp_and_sanitize_phrases()`.
  - `pipeline/styles.py` — Relaxed silence pacing across all 5 styles (`lesson`: `0.80`/`0.18`, `conversation`: `0.90`/`0.20`, `emotional`: `1.00`/`0.22`, `update`: `0.65`/`0.16`, `motivational`: `0.55`/`0.15`) and lowered caption font sizes (`lesson`: `50`, `motivational`: `54`, `emotional`: `48`, `update`: `52`, `conversation`: `48`).
  - `pipeline/silence_cut.py` — Upgraded `DENOISE_FILTER` (`highpass=f=115:p=2`, `lowpass=f=10000`, `afftdn=nr=18:nf=-28:tn=1`, `agate=...`) and added natural `>= 0.18s` breath cushion in `silences_to_keep_intervals()` whenever trimming long pauses `> 1.0s`.
  - `pipeline/render.py` —
    - Upgraded `UNIVERSAL_AUDIO_FILTER` to `highpass=f=115:p=2,lowpass=f=10000,afftdn=nr=18:nf=-28:tn=1,agate=threshold=0.015:ratio=2.5:attack=15:release=180:range=0.25,acompressor=threshold=-20dB:ratio=2.2:attack=12:release=150:makeup=1.5,loudnorm=I=-14:TP=-1.5:LRA=11` with cached `resolve_compatible_audio_filter()` checking `ffmpeg -filters`.
    - Switched segment trimming to duration-exact `-ss START -i SOURCE -t DUR`, added `25ms` `afade` micro-fades (`in`/`out`) + `aresample=async=1:first_pts=0` on every kept segment and post-overlay audio.
    - Replaced slow talking-head `zoompan` with fast segment-level static `crop+scale` (`split_timeline_for_zooms`, `build_static_crop_scale_filter`, `build_zoom_segment_cmd`, `apply_segment_zooms`, skipping tiny zoom deltas `< 0.04`).
    - Added `get_x264_preset()` using `superfast` when `CI` is set (`veryfast` locally).
  - `run_batch.py` — Confirmed & enforced Whisper transcribes strictly on silence-cut denoised `base_concat.mp4` (`0.0 -> kept_duration`), passed `caption_language` to `captions.cleaned_captions_to_phrases()`, wired `render.apply_segment_zooms()`, added `format_timing_line()` logging `[timing] silence=Xs captions=Xs director=Xs render=Xs qc=Xs total=Xs` to stdout and `## Timing` in `out/<episode_id>_REPORT.md`, plus `cleaned_captions` count and suspect repeated segments.
  - `tests/test_pipeline.py` — Updated assertions for the upgraded audio filter, `WrapStyle: 0`, `MarginL/R >= 80`, non-`zoompan` overlay, and Tamil `<=22` char wrapping; added `TestCoreFourFixes` (**50/50 tests passing**).
  - `out/episode_01_REPORT.md`, `STATUS.md`, `PROJECT_STATE.md`, `UPDATE.md` — Updated and verified.

## What Was Fixed / Verified
- `python3 -m py_compile run_batch.py pipeline/*.py tests/test_pipeline.py`: **Exit 0**.
- `python3 -m unittest discover -s tests -v`: **Ran 50 tests in 0.099s — OK**, including:
  - `test_whisper_transcribes_silence_cut_timeline_with_anti_loop_kwargs` (asserts `base_concat.mp4` is passed, never raw uncut media/WAV; verifies `beam_size=2`, `condition_on_previous_text=False`, `no_speech_threshold=0.6`, `log_prob_threshold=-1.0`, `compression_ratio_threshold=2.2`, `cpu_threads >= 1`, `## Timing`, and `Cleaned Captions Count`).
  - `test_stuck_word_phrase_clamping_non_overlap_and_repeat_detection` (verifies `<=0.9s` words, `<=2.6s` phrases, `<=last_word.end+0.15s`, strict non-overlap, and `detect_suspect_repeats`).
  - `test_tamil_to_tanglish_transliteration_and_wrapping` (verifies zero `U+0B80–U+0BFF` characters remain in `tanglish` mode, `<=22` char lines, `WrapStyle: 0`, and `MarginL/R=80`).
  - `test_relaxed_style_pauses_breath_cushion_and_micro_fades` (verifies all 5 styles' exact `min_silence`/`pad`, `>=0.18s` long-pause breath cushion, `25ms` `afade`, and upgraded `115Hz:p=2` + `tn=1` + `agate` + `2.2:1` compressor chain).
  - `test_fast_non_zoompan_punch_in_and_ci_preset` (verifies zero `zoompan`, static `crop+scale` `fast_bilinear` CFR 30 fps, `CI=true -> superfast`, `afftdn`/`agate` filter fallback, and `[timing]` formatting).
- `python3 run_batch.py --spec specs/episode_01.json --style lesson --formats reel_9x16 --caption-language tanglish --dry-run`: **Exit 0**, `DRY_RUN`, `0` blocked.
- Committed and pushed cleanly to `origin/main`.

## Still Needs Fixing / Pending
- End-to-end measurement on GitHub Actions (`ffmpeg`, `ffprobe`, `numpy`, and `faster-whisper` are not installed in this local sandbox VM) to verify:
  1. Exact `[timing]` wall-clock speedup on the real 42s clip.
  2. Real-world `agate` threshold (`0.015`) & `afftdn=nr=18:nf=-28:tn=1` sound quality (making sure quiet syllable tails aren't gated too sharply).
  3. Tanglish caption readability, sync (`last_end` vs `kept_duration`), and zero dotted-circle glyphs on the rendered MP4.

## Recommendations for Gemini
1. Re-run `.github/workflows/edit_batch.yml` on the exact same 42s Drive clip (`dry_run: false`, `style: lesson`, `formats: reel_9x16`, `caption_language: tanglish`) and compare the new `[timing]` line, `[silence]`, `[captions]`, `[director]` (`cleaned_captions` count), and `*_preview.png` against the previous 4-minute run.
2. Listen specifically for: (a) smooth breath transitions across pauses >1s with zero clicks, (b) reduced rumble/mumbling between sentences (if quiet word endings dip too much, relax `agate` `threshold` from `0.015` to `0.010` or `range` from `0.25` to `0.35`), and (c) tight caption timing with zero lingering or overflowing words.
3. Keep any further work focused on tuning those real-audio thresholds before moving on to optional visual upgrades or Remotion.
