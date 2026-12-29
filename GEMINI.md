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

## 5. Artifact-Only Output Rule (STRICT — ALL Chats & Agents)
- Do NOT write explanations, summaries, or paste `UPDATE.md` text directly in chat.
- At the end of every task:
  1. Update `PROJECT_STATE.md` and repo `UPDATE.md` with these exact 5 sections:
     - **Step Completed**
     - **Files Created / Updated**
     - **What Was Fixed / Verified**
     - **Still Needs Fixing / Pending**
     - **Recommendations for Gemini**
  2. Write/update the exact same `UPDATE.md` as a user-facing Artifact (`<appDataDir>/brain/<conversation-id>/UPDATE.md`, `UserFacing: true`, `RequestFeedback: false`) so the UI opens it with Copy / Share / Download actions.
  3. In chat, output **ONLY** the clickable link to the `UPDATE.md` artifact—no other text.

## 6. Verification & Scope
- Keep offline unit tests passing: `python3 -m unittest discover -s tests -v`
- Keep dry-run working without `ffmpeg`: `python3 run_batch.py --spec specs/episode_01.json --dry-run`
- Full pro-editor pipeline (ingest, silence-cut, Whisper captions, zero-cost B-roll, style presets, QC & preview sheets) is active; keep all modules ₹0 / $0 and non-blocking.
