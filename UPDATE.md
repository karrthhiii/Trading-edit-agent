# UPDATE.md

## Step Completed
Configured all 10 requested video-editing agent skills inside `~/.gemini/config/skills/` (strictly ₹0 / $0, CPU-only Ubuntu GitHub Actions compatible — FFmpeg 8.0.1 + `faster-whisper` `small` int8 + Python 3.12 + optional future Remotion) and documented the full inventory and roadmap in `SKILLS_AUDIT.md`, without modifying `pipeline/`, `tests/`, or `requirements.txt`.

## Files Created / Updated
- **Created (global, NOT committed to repo):** `~/.gemini/config/skills/`
  1. `remotion-best-practices/SKILL.md` (3,843 B) + `sub-skills/` (**13 files**: `01-compositions.md` through `13-fast-ci-rendering.md`)
  2. `ffmpeg/SKILL.md` (4,398 B)
  3. `openai-whisper/SKILL.md` (4,085 B — targets `faster-whisper` `small` CPU `int8`, NOT PyTorch `openai-whisper`)
  4. `earshot/SKILL.md` (4,256 B)
  5. `real-sound/SKILL.md` (3,657 B)
  6. `openverse-sfx/SKILL.md` (3,459 B)
  7. `captions-overlay/SKILL.md` (3,868 B)
  8. `motion-educator/SKILL.md` (3,613 B)
  9. `changelog-video/SKILL.md` (3,744 B)
  10. `yt-dlp/SKILL.md` (3,029 B)
- **Created / Updated (repo):**
  - `SKILLS_AUDIT.md` — Full table of all 10 skills (path, size/lines, `custom_local` source, inspected MIT/Apache-2.0/`NONE` upstream repos, key rules, skipped/unsafe dependencies), all 13 Remotion sub-skills, and the prioritized **Top 5 Concrete Upgrades**.
  - `PROJECT_STATE.md` — Added `SKILLS_AUDIT.md` / global skills audit line.
  - `UPDATE.md` — Synced handoff log (repo + user-facing artifact).

## What Was Fixed / Verified
- Confirmed `~/.gemini/config/skills/` started empty (zero existing user skills overwritten).
- Checked licenses and contents read-only via `gh api` before authoring (`Leonxlnx/earshot` MIT, `Varnan-Tech/opendirectory` MIT, `heygen-com/hyperframes` Apache-2.0, `kajisho5/ffmpeg-skill` MIT, `feiskyer/video-skills` MIT, `remotion-dev/skills` NONE per `#31`, `Clipwing/skills` NONE); zero remote shell scripts executed and zero extra pip/npm packages installed.
- Validated every skill folder contains a readable `SKILL.md` with valid YAML frontmatter (`name` + `description`), plus all `13` `*.md` files inside `remotion-best-practices/sub-skills/`.
- Confirmed `pipeline/`, `tests/`, and `requirements.txt` remain untouched at `v0.6.0` (`d4c9269`); restored timestamp-only dry-run changes in `STATUS.md` and `out/episode_01_REPORT.md`.
- Verified `python3 -m unittest discover -s tests -v`: **Ran 50 tests in 0.109s — OK**.
- Verified `python3 run_batch.py --spec specs/episode_01.json --style lesson --formats reel_9x16 --caption-language tanglish --dry-run`: **Exit 0**, `DRY_RUN`, `1` planned output (`reel_9x16`).

## Still Needs Fixing / Pending
- Real GitHub Actions 42s Tanglish clip re-run on `main` (`d4c9269`) is still pending to verify the `v0.6.0` fixes end-to-end (`[timing]`, caption sync/wrapping/transliteration, relaxed breath cuts, and `agate`/`afftdn` noise cleanup).
- Personal global skills live in `~/.gemini/config/skills/` on this VM (deliberately excluded from git commit per instructions).

## Recommendations for Gemini
1. Run `.github/workflows/edit_batch.yml` on the 42s Tanglish clip first so we have measured `[timing]`, `ebur128`/`volumedetect`, and caption-sync data from `v0.6.0` before implementing any upgrade.
2. Execute the **Top 5 Concrete Upgrades** from `SKILLS_AUDIT.md` in order:
   1. Programmatic dark-slate `#1e293b` + `#F5B700` SVG/vector SMC & ICT chart cards (`split_top`/`pip`, zero AI candlestick gibberish).
   2. `ebur128` integrated LUFS (`-14.0 ± 1.5`) + true-peak (`<= -1.5 dBTP`) QC gate + `amix normalize=0` headroom check.
   3. FFmpeg `sidechaincompress` music ducking + offline-curated CC0 real SFX (`assets/sfx/CREDITS.md`).
   4. Automated caption preflight checks (zero `U+0B80–U+0BFF` in `tanglish`, ASS BGR hex check, `<= 22` chars, optional `yt_talk` `.srt`).
   5. Optional cached sparse-interval Remotion WebM VP9 alpha overlay track with automatic FFmpeg fallback.
