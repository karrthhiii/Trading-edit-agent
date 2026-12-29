# UPDATE.md

- **Step Completed:** Artifact-Only `UPDATE.md` Rule (All Future Chats & Agents)
- **Files Created / Updated:**
  - `AGENTS.md` (updated Rule 5 to mandate user-facing `UPDATE.md` artifact + link-only chat reply)
  - `GEMINI.md` (synced with `AGENTS.md`)
  - `PROJECT_STATE.md` (updated status)
  - `UPDATE.md` (updated in repo root and saved as a user-facing Artifact for one-click Copy / Share / Download)
- **What Was Fixed / Verified:**
  - Every future chat/agent will read `AGENTS.md` / `GEMINI.md`, save `UPDATE.md` as an openable user-facing Artifact, and output only the clickable link in chat (no pasted text or long summaries).
  - Changes staged, committed, and pushed to `origin/main`.
- **Still Needs Fixing / Pending:**
  - None. (B-roll search and Whisper captions remain intentionally deferred.)
- **Recommendations for Gemini:**
  - Run `.github/workflows/edit_batch.yml` manually on GitHub Actions with `smoke_test: true` and `dry_run: false`, then inspect `out/episode_01_REPORT.md` and `STATUS.md` from the uploaded artifact to confirm `reel_9x16`, `yt_short`, and `yt_talk` all report `rendered` with `Blocked: 0`.
