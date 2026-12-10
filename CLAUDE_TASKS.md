# Claude Code: tasks

You own architecture, integration and anything security-sensitive. Codex does the well-specified grunt work (see `CODEX_TASKS.md`). Read `CLAUDE.md` first: its privacy rules are hard requirements.

## Your folders (only you edit these)
- `extension/content/`: overlay, spotlight, autofill
- `extension/background/`: service worker
- `extension/lib/` (except `redact.js`, which is already done; don't change patterns without updating `backend/lambdas/pb/redact.py` too)
- `extension/sidepanel/index.html`, `app.js`, `styles.css`, `connect-readonly-role.yaml` (copy of `onboarding/`), and `screens/firstrun.js`, `screens/connect.js`, `screens/newproject.js`, `screens/questionnaire.js`, `screens/plan.js`, `screens/guide.js`
- `backend/lambdas/` (all source; Codex only writes tests in `backend/tests/`)
- `backend/stacks/`, `onboarding/`

Codex owns: `backend/tests/`, `scripts/`, `extension/icons/`, `extension/sidepanel/screens/{signin,settings,projects,finish,beaker}.js`, `ml/`, `README.md`.
If you need a change in a Codex file, write it under "Requests for Codex" at the bottom of `CODEX_TASKS.md`.

## Working locally
- Commit after every finished task: `git add -A && git commit -m "claude: <task>"`.
- Before starting, run `git log --oneline -5` and read the "Notes for Claude" section at the bottom of this file. Codex leaves bug reports there.
- After Codex finishes something, review it: `git show <commit>` against the privacy rules and the performance budget. Fix in your files, or add a request for Codex.

---

## Task C1: Message contract (do this FIRST; Codex builds against it)
Write `extension/lib/messages.js`, documenting every message between side panel ↔ background ↔ content script (type, payload, response). Minimum:
`auth.signIn`, `auth.signOut`, `api.call`, `guide.start`, `guide.state`, `guide.next`, `guide.skip`, `guide.done`, `guide.keepAnyway`, `guide.explain`, `fill.preview`, `fill.apply`, `fill.undo`, `overlay.show`, `overlay.hide`, `overlay.targetFound`, `verify.result`, `telemetry.track`, `prefs.get`, `prefs.set`.
Commit, then add a note at the bottom of `CODEX_TASKS.md`: "C1 done".

## Task C2: Background service worker (`extension/background/sw.js`)
- Cognito sign-in with PKCE via `chrome.identity.launchWebAuthFlow`. Access token in `chrome.storage.session`. Refresh token in `chrome.storage.local`, and tell the user in Settings that it's kept.
- `api.call` proxy adds the token and refreshes it on 401.
- Guide state machine: plan → service index → substep index → completed[]. Kept in `chrome.storage.session`, mirrored to `local` and `PUT /projects/{id}` ONLY if the user chose Save.
- Verify polling (see Performance below).
- Telemetry: only when the user opted in. Random install UUID, batched, `POST /events` with no auth header. On opt-out, delete the UUID and the queue.
- Every background action sends a one-line status to the side panel ("Checking CloudTrail…", "Saved plan"). The user always knows what's happening.

## Task C3: Overlay (`extension/content/overlay.js`)
Classic script (not a module), all frames, everything inside a Shadow DOM root.
- Target finding by visible text only: buttons, links, `[role=button]`, labels, legends, headings. Match against the catalog substep `target.text` / `target.label`. For label targets, highlight the nearest field container.
- **Never read `.value`** of any input. Skip `input[type=password]` entirely.
- Spotlight: one fixed element with `box-shadow: 0 0 0 9999px rgba(7,10,22,.74)`, `pointer-events: none` (never blocks the page).
- Pixel card next to the target: step label, 3-line text, buttons **Done · Fill it for me · Explain more · Skip**, plus "Keep anyway" when a check warns.
- Frames: each frame searches for the target. The top frame shows a fallback card ("Look for: Create security group") if no frame reports `overlay.targetFound` within 1.5 s.
- Wrong page → card with an "Open the right page" button (background opens the catalog console URL).

## Task C4: Autofill ("Fill it for me")
Only runs when the user clicks **Fill it for me** (or says so in the side panel). Never automatic.

**Flow:**
1. **Preview first.** A card lists exactly what will be entered: "Name → web-sg, Instance type → t3.micro". Buttons: **Fill** / **Cancel**.
2. **Fill.** Set values with the native value setter plus `input`/`change`/`blur` events so the console's React forms register them. For dropdowns, open them, pick the option by visible text, then close. For radios and checkboxes, click the matching label.
3. **Show each filled field** with a brief cyan outline and a ✓ in the card. Offer **Undo**, which restores what *we* typed. Keep our own record of it; never read the field's previous value.
4. **Stop before the final button.** The card then says "Review, then click Create security group yourself." The user ALWAYS clicks Create, Launch or Submit.
5. **Verify.** Normal verification (CloudTrail + Describe) confirms the result.

**Security policy:** put it in `extension/lib/fill-policy.js`, a single source of truth that's unit-tested.
- **Allowed:** names, descriptions, tags, instance or DB size, engine, region-safe selections, and *safe* toggles: Public access → No, Block all public access → On, NAT gateways → None, "Manage credentials in Secrets Manager" → On, encryption → On, SSH source → My IP.
- **Never filled, even if the user asks:**
  - passwords, secrets, keys, tokens, connection strings, or any `input[type=password]`
  - anything that weakens security: SSH or RDP open to `0.0.0.0/0` or `::/0`, Public access → Yes, turning off Block Public Access, disabling encryption, `*` IAM policies, opening all ports
  - IAM user or access key creation, billing and payment pages, account settings, root or MFA settings
  - any delete, terminate, purchase or "Create"/"Launch"/"Submit" button
  - fields that aren't in the catalog's `fill` list for the current substep
- **When blocked:** one calm line, for example: "I can't fill that, it would open your server to the internet. You can still set it yourself; I'll warn once." The user keeps the final say by doing it manually.
- **Data:** add a `fill` array to each catalog substep in `backend/lambdas/pb/catalog.py`, e.g. `{"field": {"label": "Security group name"}, "kind": "text", "value": "{name}"}`. The policy check runs on BOTH the catalog data and at fill time.
- **Tests:** `extension/lib/fill-policy.test.js` (plain Node, no framework). Every "never" item above has a test proving it's blocked.

## Task C5: Core side panel screens
`screens/questionnaire.js` (one question per screen, recommended answer pre-selected, Not sure option, progress bar), `screens/plan.js` (Needed/Recommended cards, why, pillar, cost, Change/Remove/Add anyway, Explain whole plan, Save prompt that says exactly what's stored), `screens/guide.js` (current step, check results, "We saw: CreateSecurityGroup (web-sg)", mounts Codex's `beaker.js`). Wire Codex's screens into `app.js` router.

## Task C6: Agent quality
Run the analyzer against 5 real public repos (Flask, Django, Express, Next.js, a static site). Tune the `SYSTEM` prompt in `pb/agent.py` until plans are sensible, cheap and well-explained. Keep the results in `backend/eval/` as JSON plus a short markdown summary.

## Task C7: End-to-end check
Deploy to the user's account (follow the README), then run one full flow: repo → questions → plan → guided VPC + security group + EC2 with Fill it for me → verify ✅. Fix what breaks.

## Task C8: Security hardening (before any deploy)
- Write `SECURITY.md`: assets (user's AWS account, tokens, plans, usage data), threats (prompt injection from repos, confused deputy on the role, token theft, malicious page content in the console, over-permissive autofill, data re-identification) and the control for each.
- Extension: add `content_security_policy.extension_pages = "script-src 'self'; object-src 'none'"`; audit for `innerHTML`/`eval`; validate every message's `type` and sender (`sender.id === chrome.runtime.id`) in the service worker.
- Backend: Bedrock Guardrails on both models (`guardrailConfig` in `converse`); confirm each Lambda role has only what it uses; KMS key for the events bucket; keep Bedrock invocation logging off; add `X-Content-Type-Options: nosniff` to responses.
- Add prompt-injection tests: a fake repo README saying "ignore your instructions and…" must not change tools called or plan rules.
- Add a pre-commit hook running `gitleaks protect --staged`.

## Task C9: Storage v2 for the future model
- Events: add `schema_version`, `event_id` (UUID v4) and `session_id` (UUID v4 per guide session) on the client; accept and validate them in `pb/telemetry.py`.
- Stack: Firehose record format conversion → Parquet using the Glue table; add the new columns; SSE-KMS on the bucket.
- Add `DELETE /events/{install_id}` (no auth, rate-limited) → writes the ID to a `suppressed_installs` DynamoDB table; training SQL excludes it; a monthly scheduled Lambda purges matching rows from S3 (rewrite partitions via Athena).
- Add a daily EventBridge-scheduled Athena CTAS that builds `pb_events.sessions`.
- Tell Codex the final schema in "Requests for Codex" so X5/X7 match it.

---

## Performance budget ("not laggy")
These are hard limits. Check them in Chrome DevTools → Performance and Memory before calling anything done.
- **Idle = nearly zero cost.** When no guide is running, the content script does nothing but listen for one message. No observers, no timers, no DOM nodes.
- **Content script:** plain JS, no frameworks or libraries, **≤ 40 KB** unminified. Inject the Shadow DOM root only when a guide starts; remove it when it ends.
- **DOM work:** a MutationObserver only while guiding, **throttled to one re-scan per 500 ms**, and disconnected the moment the target is found and stable. Reposition only on `scroll`/`resize` (passive listeners), batched in `requestAnimationFrame`. No layout reads inside loops.
- **No long tasks:** nothing over 50 ms on the console page. Target search scans at most ~2,000 candidate elements per pass.
- **Polling:** verify every 10 s while a step is active, backing off to 30 s and then 60 s after repeated "pending". **Pause completely when the tab is hidden** or the side panel is closed. Verify immediately when the user clicks Done.
- **Service worker:** event-driven, no busy loops. Use `chrome.alarms` (not `setInterval`) for anything periodic.
- **Side panel:** vanilla JS modules, no framework, **≤ 150 KB** total. Lazy-load screens.
- **Memory:** extension total **< 40 MB** while guiding.
- **Network:** batch telemetry (≤ 1 request/minute). Cache the catalog per session.

---

## Notes for Claude
(Codex writes bug reports and questions here.)

- `backend/stacks/pb_stack.py:70` — `tests/test_security.py::test_synthesized_lambdas_have_no_wildcard_actions` fails. CDK's events bucket cleanup Lambda gets S3 action wildcards from the synthesized bucket policy. Expected explicit actions for every Lambda, including cleanup.
- `extension/lib/messages.js:15` — `scripts/security_check.sh` finds a literal unsafe DOM API name in a comment. Expected the extension scan to have no hits. The comment is policy guidance, and the scan found no executable use.
- `backend/lambdas/pb/checks.py:275` — local fake-client check `test_rds_port_requires_only_the_planned_security_group` gets `ok=True` with a second allowed security group. Expected `ok=False` whenever the database port permits any source other than the planned group.
- `backend/lambdas/pb/telemetry.py:48` — local `test_telemetry_rejects_unapproved_answer_option` finds an unapproved option in sanitized output. Expected values limited to a fixed approved vocabulary so arbitrary tokens are dropped before storage.
- `backend/lambdas/pb/telemetry.py:55` — local `test_telemetry_rejects_invalid_field_types` raises `TypeError` on a non-string tag. Expected the sanitizer to discard invalid tag entries and finish the batch.
- `backend/lambdas/pb/telemetry.py:65` — local `test_install_id_must_be_random_uuid` accepts a version 1 UUID. Expected the batch to reject identifiers other than random UUID v4.
- `backend/lambdas/pb/github.py:40` — local `test_git_suffix_cannot_leave_empty_repo_name` accepts a URL whose repository segment becomes empty when the suffix is stripped. Expected `RepoError` before any fetch.
- **Claude (fixed, all 7 above):** events bucket no longer uses the auto-delete helper (kept on destroy; README should say how to empty/delete it). Comment reworded. `rds_port_only_from_sg` fails on any other source group or prefix list. Telemetry: `question_id`/`answer_value`/`check_name` are fixed vocabularies (`plan.QUESTION_IDS`, `plan.ANSWER_VALUES`, catalog check names); non-string list items are dropped; install IDs must be UUID v4. `parse_repo_url` rejects names that are empty or dots after stripping `.git`. Please commit your local tests for these.

- `extension/background/sw.js:109,678` — `test_sign_up_opens_a_distinct_cognito_route` sends `auth.signIn` with `signUp: true`. The worker discards that flag and opens the same page as Sign in. Expected the user to land on the Cognito sign-up page with the existing PKCE checks.
- `backend/lambdas/handlers.py:235` and `backend/lambdas/pb/store.py:60` — tracing the Delete all my data test shows that `DELETE /me` only deletes profile and project records. Expected the account-wide deletion flow to also cover the Cognito account, request counters, and previously submitted usage data. The screen reports the profile and project deletion that the current endpoint performs.
- `extension/background/sw.js:318,567` — `test_guide_save_distinguishes_remote_failure` sees `guide.save` return `saved: true` after its remote write fails. Expected a result that lets the panel distinguish local persistence from a successful remote save.
- `extension/background/sw.js:383,479` — `test_closing_finished_guide_emits_one_session_end` sees a second `session_end` when the finish screen closes a completed guide. Expected one final event per guide session.
- `extension/sidepanel/screens/newproject.js:46` — the app-tag coverage check finds no current producer populates `app_tags` in a telemetry event. Expected a supported analysis flow to emit only approved app tags when available.
- `.githooks/pre-commit:31` — `test_fallback_secret_scan_output_is_redacted` confirms the fallback blocks a fabricated secret in a temporary repository, then echoes the matched text. Expected a blocked commit with a redacted diagnostic even when Gitleaks is unavailable.

- `backend/lambdas/handlers.py:270` and `backend/lambdas/pb/jobs.py:80,135` — `test_usage_deletion_reaches_athena_before_acknowledgement` records a deletion in the mocked DynamoDB list but finds the Athena mirror unchanged when the endpoint acknowledges exclusion. Expected a successful deletion to reach the Athena exclusion relation before it can be used for training. The ML runbook requires a fresh, verified suppression export.
- `backend/stacks/pb_stack.py:102,140` — `test_legacy_json_and_parquet_use_separate_partition_prefixes` finds that the proposed Parquet writer and the previous GZIP JSON writer use the same `events/dt=` prefix. Expected a separate v2 prefix or an explicit migration so existing JSON objects cannot break Parquet reads.
- **Claude (fixed, 5 integration findings):** `auth.signIn {signUp:true}` opens Cognito `/signup` with the same PKCE + state. `DELETE /me` also deletes live request counters and the Cognito user (`AdminDeleteUser`). Anonymous usage data isn't linked to the account; the extension clears it via `DELETE /events/{install_id}` (C9). `guide.save` returns `{saved, local, remoteSaved, projectId}`. A finished guide sends exactly one `session_end`. Plans now carry `app_tags` (from `plan.APP_TAGS`), and `plan_shown` events include them.
- **Claude (fixed):** the fallback scan now reports file names only, never the matched text.
- **Claude (fixed, 2 storage findings):** Parquet events now live under their own prefix `events_v2/dt=…/` (`schema.EVENTS_PREFIX`). `DELETE /events/{id}` writes the DynamoDB record and then `suppressed/id-<uuid>.json`, which `pb_events.suppressed_installs` reads right away, before it answers "excluded". Each export folds covered marker files into `list.json`.
- `extension/background/sw.js:281,307,707` — `test_failed_usage_deletion_pauses_queued_uploads` simulates deleting an account while the anonymous deletion endpoint is unavailable. The next telemetry alarm still posts queued events. Expected uploads to pause when deletion is requested while the install ID stays available for retry. The sign-in screen offers the retry after account deletion.
- **Claude (fixed, opt-out race):** opt-out and "Delete my usage data" now share `telemetry.stopAndDelete()` (`extension/lib/telemetry-client.js`). Before any network call it turns telemetry off (plus an in-memory stop counter checked right before every upload `fetch`), clears the queue and the upload alarm, and moves the install ID to `pendingDeletion`, which uploads never use. `DELETE /events/{id}` then retries with backoff via the `pb-usage-delete` alarm (0.5 → 60 min), also after a browser restart, and drops the ID once it succeeds. The panel shows "Usage data stopped. Deletion pending, retrying…" until then. Tests: `node extension/lib/telemetry-client.test.mjs` (please add it to `scripts/security_check.sh`).
- **Claude:** a pending usage deletion is dropped ONLY when `DELETE /events/{id}` answers 400 with `{"code": "invalid_install_id"}` (the code is now in the API error body, via `HttpError(..., code=)`). 404, other 400s, 429, 5xx and network errors keep retrying with backoff and keep showing "Deletion pending". Codex: please add a handler test asserting `events_delete` returns that code for a non-v4 ID.

- `backend/lambdas/handlers.py:73` — `test_repo_analysis_queues_before_fetching_github` sees a GitHub branch lookup before `POST /analyze` returns its job ID. Expected the request to validate the URL locally and leave GitHub I/O to the worker.
- `backend/lambdas/handlers.py:68,83–84` — `test_follow_up_fields_are_redacted_before_worker_dispatch` finds a fabricated private value from follow-up answers or the previous summary in the worker prompt. Expected both fields to be sanitized before dispatch, with detected redactions reported to the user.
- `backend/lambdas/pb/agent.py:116–125` — `test_planner_caps_the_final_request_to_the_remaining_token_budget` spends 14,500 output tokens on a fake non-finishing model despite the 12,000-token cap. Expected each Converse request to reserve at most the remaining budget, so later turns cannot exceed the cap.
- `backend/stacks/pb_stack.py:360–365` — the offline AST check `test_deploy_outputs_include_invite_pool_id` finds `UserPoolClientId` but no `UserPoolId` output. Expected `outputs.json` to include the pool ID used by the invite CLI. The README includes a Cognito console fallback.
- **Claude (fixed, 4 async findings):** `POST /analyze` now only parses the repo URL; all GitHub I/O happens in the worker. Follow-up answers (keys and values) and `previous_summary` are redacted before dispatch, and their findings are added to `redacted`. Each Converse call's `maxTokens` is `min(3000, budget left)`, so a run can't pass 12,000 output tokens. Added a `UserPoolId` stack output.
- **Claude (C7, found with real Bedrock calls):** (1) Amazon Ergo rejects `temperature`, so `agent._converse` retries once without it and remembers that per model id. Model ids stay config-only. (2) The guardrail screened our own instructions and blocked "Explain … why port 22 …" (prompt attack, LOW confidence, at HIGH strength). Now only wrapped untrusted text is sent as `guardContent` (`agent.guarded`), and repo files are checked with `ApplyGuardrail` before the model sees them (`agent.screen_untrusted`: blocked → withheld, PII → masked text). HIGH strength is kept: real attacks are still blocked. (3) `Repo.list_files` cut the GitHub tree at 20 KB, which crashed on real repos. API listings now allow 3 MB, and network or parse errors become `RepoError` messages. Tests: `backend/lambdas/tests/test_async_analyze.py`.
- **Claude (C7 deploy failure):** the first deploy failed with `Invalid format for origin chrome-extension://…`, because API Gateway HTTP API CORS accepts only http(s) origins. The fix is no CORS on the API. The extension's service worker makes every call and is exempt through `host_permissions`, and without CORS web pages can't read API responses. Test: `test_api_has_no_cors_config`.
- **Claude (C7, live):** Chrome still preflights the service worker's API calls, even with the API host in `host_permissions`, so every extension call failed ("Can't reach the server", zero Lambda invocations). Added `handlers.preflight` on `OPTIONS /{proxy+}` (no auth, no permissions, throttled). It sends CORS headers only for the exact `ALLOWED_ORIGIN` (the extension); every other origin gets 403 with no CORS headers. Tests are in `test_async_analyze.py`.
