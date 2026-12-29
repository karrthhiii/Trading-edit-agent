# GEMINI.md — Permanent Project Rules (`Trading-edit-agent`)

> Synced with `AGENTS.md` (single source of truth). Follow all rules below without exception.

## 1. Context First
- Always read `PROJECT_STATE.md` before making any changes.

## 2. Budget & Stack (Strictly ₹0 / $0)
- Python 3.12 standard library, `ffmpeg`/`ffprobe`, `gdown`, free open-source tools, and GitHub Actions (`ubuntu-latest`) only.
- Never add paid APIs, paid SaaS, or cloud GPUs.

## 3. Trading Compliance
- Educational commentary only.
- Never invent, imply, or fabricate P&L numbers, win rates, returns, or guaranteed profit claims.
- Every rendered output must carry the safe-zone disclaimer:
  `"Educational commentary only. Not financial advice."`

## 4. Non-Blocking Execution
- Never ask questions mid-run or stall waiting for user input.
- Log missing/corrupted files, unsupported URLs, download errors, missing binaries, or missing fonts under `BLOCKED` in `out/<episode_id>_REPORT.md` and keep going.

## 5. Quota-Saving Output Rule (STRICT)
- Do NOT write long explanations or summaries in the chat reply.
- At the end of every task, update `PROJECT_STATE.md` and `UPDATE.md` with these exact 5 sections:
  - **Step Completed**
  - **Files Created / Updated**
  - **What Was Fixed / Verified**
  - **Still Needs Fixing / Pending**
  - **Recommendations for Gemini**
- Print **ONLY** the exact contents of `UPDATE.md` at the very bottom of your reply.

## 6. Verification & Scope
- Keep offline unit tests passing: `python3 -m unittest discover -s tests -v`
- Keep dry-run working without `ffmpeg`: `python3 run_batch.py --spec specs/episode_01.json --dry-run`
- Do NOT build B-roll search or Whisper captions until requested.
