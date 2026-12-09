# Progress

Last updated: 2026-12-08. Nothing has been deployed and no AWS calls have been made.

## Done (Claude)

| Task | What | Where |
|---|---|---|
| C1 | Message contract: every message's type, payload and response; sender and shape validation; API route allow-list; side panel screen contract | `extension/lib/messages.js` |
| C2 | Service worker: Cognito PKCE sign-in, API proxy with refresh on 401, guide state machine, verify polling (10/30/60 s, paused when hidden or panel closed), opt-in batched telemetry, a one-line status for everything | `extension/background/sw.js` |
| C3 | Overlay: closed Shadow DOM, visible-text targeting (≤2,000 candidates), spotlight, pixel card, frame handshake + 1.5 s fallback, wrong-page card, throttled observer only while guiding | `extension/content/overlay.js` |
| C4 | Fill it for me: preview → fill → undo, never clicks the final button; one policy file, checked in the worker and again in the page; 29 Node tests (every "never" rule); catalog `fill` lists + import-time check | `extension/lib/fill-policy.js`, `fill-policy.test.js`, `extension/content/fill.js`, `pb/catalog.py` |
| C5 | Side panel: router with lazy screens; first run, connect, new project (live redaction notice), questionnaire, plan (warn once, then accept), guide (beaker, checks, "We saw: …") | `extension/sidepanel/` |
| C8 | `SECURITY.md` threat model; extension CSP; Bedrock Guardrails on both models; injection-proof wrappers; plan rules enforced in code; per-Lambda least privilege; one named connector role; tighter trust policy and more explicit denies; KMS; `nosniff`; secret-scan pre-commit hook (gitleaks or built-in fallback) | see `SECURITY.md` |
| C9 | Schema v2 (`schema_version`, `event_id`, `session_id`); Firehose → Parquet under `events_v2/`; SSE-KMS; `DELETE /events/{install_id}` (visible to Athena before the reply); daily `sessions` CTAS; monthly purge job | `pb/schema.py`, `pb/jobs.py`, `pb/telemetry.py`, `stacks/pb_stack.py` |

Also fixed: all 15 bugs Codex reported (7 backend/scan, 5 integration, 1 hook output, 2 storage). Details are under "Notes for Claude" in `CLAUDE_TASKS.md`.

**Checks run locally:** 128 pytest tests pass (Codex's suite, including CDK synth security checks); 29 fill-policy tests pass. Scratch checks (not committed) confirmed the prompt-injection behaviour and the jobs against fake AWS clients. Budgets: content scripts 34.7 KB (≤40 KB), side panel 73.6 KB (≤150 KB). No `innerHTML`, `eval`, `new Function` or `setInterval` in `extension/`.

## Review of Codex's commits (X1–X7 + follow-ups)
- Every commit stayed inside Codex's folders.
- **Security:** screens render text only (via `lib/dom.js`), use no timers, and put deletions behind a confirm step. `configure_extension.py` validates every output and adds only the two exact hosts, never wildcards. The ML query drops `install_id` from its output, requires ≥20 distinct installs per cohort, and excludes suppressed installs. The README covers MFA, gitleaks + the hook, invocation logging OFF, and emptying the retained bucket.
- **Performance:** each screen is under 15 KB; the beaker animation is CSS-only (320 ms) and respects reduced motion.
- **Gaps (sent to Codex):** Settings has no separate "Delete my usage data" button yet (`telemetry.deleteMine`). README teardown should mention the retained KMS key.

## Left
1. **C6** Agent quality eval on 5 real repos, plus Guardrail tuning (needs your AWS account).
2. **C7** Deploy + one end-to-end run. Expect to tune console selectors for the overlay and autofill, and to confirm Cognito `/signup` with PKCE (needs your AWS account).
3. Check the DevTools Performance/Memory budget (<40 MB, no long tasks) in a real Chrome profile. Nothing has been run in a browser yet; JS was only syntax-checked and unit-tested.
4. Codex: the follow-ups above, plus the test requests in `CODEX_TASKS.md` (jobs, v2 envelope, `events_delete`).
5. Install gitleaks (`winget install gitleaks`). Until then the hook uses its built-in pattern scan.
6. Website (later).

## Open questions
See `QUESTIONS.md` (11 items). The ones that most need you: #2 (autofill reads switch state), #5 (data kept after teardown), #7 (account deletion is immediate).
