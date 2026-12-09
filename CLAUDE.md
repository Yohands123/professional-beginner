# ProfessionalBeginner: build brief for Claude Code

A Chrome extension + AWS backend that guides people through setting up AWS for their app, one step at a time, on their live AWS console. Built for ADHD focus. Pixel-art style.

## Product decisions (final)
- **Input:** public GitHub link and/or a written prompt (private repos → prompt only; never ask for GitHub tokens).
- **Agent:** Claude on Amazon Bedrock (Converse API + tool use) decides NEEDED vs RECOMMENDED services, with reasons, Well-Architected pillar and cost. Asks follow-up questions (questionnaire) only when an answer would change the plan, max 6, one per screen, recommended answer pre-selected, "Not sure, pick for me" always present.
- **Explanations:** short by default; "Explain more" for depth. Beginner/Pro toggle changes depth.
- **User has final say:** warn once (risk + cost), then accept "Keep anyway". No nagging.
- **Fill it for me (on request):** if the user asks, the extension types the planned values into the console form for them (names, sizes, engine, safe toggles). It never fills secrets, never makes an insecure choice, and never clicks the final Create/Launch button. Full policy in `CLAUDE_TASKS.md` → Autofill.
- **Fast and light:** strict performance budget, see `CLAUDE_TASKS.md` → Performance.
- **Task split:** Claude Code → `CLAUDE_TASKS.md`, Codex → `CODEX_TASKS.md`. Folder ownership is listed in both; never edit the other agent's files.
- **Guided setup:** by default the user does the clicking. Overlay blacks out the page except the next button/field (spotlight) with a 3-line card: Done / Explain more / Skip / Keep anyway. Shared-responsibility one-liner on each step ("AWS handles … · You handle …").
- **Progress beaker:** pixel bottle; first service = bottom layer, last = top. Fills as steps verify.
- **Verification:** deterministic code, never the AI. Read-only cross-account IAM role (external ID). CloudTrail `LookupEvents` shows what the user just did; `Describe*` calls check settings.
- **Sessions:** aim to finish in one session; save progress ONLY if the user agrees, after telling them exactly what is stored (plan + steps, no keys/data). Delete anytime.
- **Website + extension:** website = home base / past projects (NOT built yet); extension = live guide.
- **ML (later):** anonymous, opt-in, allow-listed usage events → Firehose → S3 → Glue → Athena → SageMaker recommender. Never infer anything about the user (e.g. ADHD), never collect IDs, ARNs, IPs, repo contents.

## Privacy rules (hard requirements)
1. No field anywhere for AWS keys. Account access = read-only role in the user's account.
2. Secret-looking text (AWS keys, tokens, API keys, private keys, passwords, connection strings) is removed ON DEVICE before sending (`extension/lib/redact.js`) and again server-side (`backend/lambdas/pb/redact.py`). Tell the user when it happens.
3. Overlay never reads input values; skips password fields entirely.
4. Passwords go to AWS Secrets Manager in the user's account; the role explicitly DENIES reading secret values, objects, logs, table items.
5. Backend never logs request bodies, tokens or headers.
6. Always tell the user, in one short line, whenever something happens in the background.

## Security is paramount (applies to every task)
If a feature conflicts with security, security wins. Stop and leave a note rather than weaken it.
- **Least privilege everywhere:** each Lambda gets only the permissions it uses; the user's role is read-only with explicit denies; the extension requests only the permissions in `manifest.json` (add nothing without a written reason in `CLAUDE_TASKS.md`).
- **No remote code:** extension CSP `script-src 'self'; object-src 'none'`; no `eval`, no `new Function`, no remote scripts.
- **Untrusted text is never HTML:** model output, repo content and console text are rendered with `textContent`, never `innerHTML`.
- **Prompt injection:** repo files, user text and answers are wrapped as data; Bedrock Guardrails on both models; the model can only call our tools, which are read-only or pure functions.
- **Secrets:** none in code, config, logs, storage or telemetry. Secret-scan the repo before every commit (`gitleaks`). Bedrock model-invocation logging stays OFF, so prompts aren't stored.
- **Encryption:** DynamoDB and S3 encrypted at rest (KMS key for the events bucket); TLS only (`enforce_ssl`).
- **Auth:** short-lived access tokens (1 h), PKCE, API throttling and per-user daily limits.
- **Your own AWS account:** root locked away with MFA, deploy with a non-root MFA user, CloudTrail on.
- **Threat model:** kept in `SECURITY.md` (what we protect, from whom, how). Update it whenever a feature changes what data moves where.

## Storage built for a future model
The usage data must be clean, consistent and privacy-safe *now*, so a recommender can be trained later without cleanup.
- **Versioned events:** every event carries `schema_version`, a unique `event_id` (for dedupe), and a random per-session `session_id` (new each session, never linked to the account).
- **Columnar and partitioned:** Firehose converts JSON to **Parquet** (using the Glue table schema), partitioned by `dt`. Athena queries stay fast and cheap.
- **Training labels are explicit:** `plan_shown` (what the AI recommended) and `session_end.final_services` (what the user actually kept) are the core label pair; `check_result`, `step_done`, `step_skipped` and `keep_anyway` record where people struggle.
- **Data dictionary:** `ml/DATA_DICTIONARY.md` documents every field: type, allowed values, why it's collected. A field that isn't in the dictionary must not exist in the pipeline.
- **Privacy by construction:** allow-list sanitizer on the server; minimum group size of 20 before any pattern is used; 12-month retention; opt-out deletes the install ID on the device, and "Delete my usage data" adds the install ID to a suppression list that training queries exclude and a monthly job purges from S3.
- **Derived tables:** a scheduled Athena CTAS query builds `sessions` (one row per session) from raw events, so the model trains on a tidy table.

## What's already built (tested only by `cdk synth`; no unit tests yet)
- `backend/lambdas/pb/catalog.py`: guided-step catalog (vpc, security_group, ec2, rds, cloudwatch_alarm, s3_bucket, budget): console URL, URL regex, substeps with spotlight targets + beginner/pro text, checks, CloudTrail event names.
- `backend/lambdas/pb/checks.py`: deterministic checks registry + `run_checks`, `summarize`, `cloudtrail_seen`.
- `backend/lambdas/pb/plan.py`: plan JSON schema (the `submit_plan` tool) + `normalize_plan`.
- `backend/lambdas/pb/agent.py`: Bedrock tool-use loop (`list_repo_files`, `read_repo_file`, `get_price`, `submit_plan`) + `write_card` on a smaller model.
- `backend/lambdas/pb/github.py` (public repos only), `pricing.py` (Price List API for EC2/RDS + fallback table), `redact.py`, `telemetry.py` (allow-list sanitizer), `store.py` (DynamoDB single table, usage limits), `http.py`.
- `backend/lambdas/handlers.py`: routes analyze, explain, connect_info, connect, verify, projects, me, events, catalog.
- `backend/stacks/pb_stack.py` + `app.py` + `cdk.json`: Cognito (PKCE, extension redirect), HTTP API (JWT auth, throttling), 9 Lambdas (Python 3.12, arm64), DynamoDB, Firehose → S3 → Glue table (partition projection), budget alarm. `cdk synth` passes.
- `onboarding/connect-readonly-role.yaml`: the user's read-only role (least privilege + explicit denies).
- `extension/manifest.json`, `extension/config.js` (placeholders), `extension/lib/redact.js`.

## What's left (in order)
1. **Backend unit tests** (pytest): checks with stubbed boto3 clients, `normalize_plan`, telemetry sanitizer, redact patterns, agent loop with a fake Bedrock client.
2. **Extension**
   - `background/sw.js` (module): Cognito PKCE sign-in via `chrome.identity.launchWebAuthFlow` (use access token for the API); API proxy; guide state in `chrome.storage.session` (mirror to local only if the user chose Save); verify polling every ~10 s while guiding; opt-in telemetry queue (random install UUID, POST /events without auth).
   - `content/overlay.js` (classic script, all frames, Shadow DOM): find targets by visible button/label text only, spotlight via `box-shadow: 0 0 0 9999px`, pixel card, reposition on scroll/resize, MutationObserver (throttled) for SPA changes, fallback card ("Look for: …") when no target found.
   - `sidepanel/` (index.html, app.js, styles.css): screens: sign in → first run (experience level, telemetry opt-in, off by default) → connect account (download template, paste RoleArn) → new project (repo/prompt with live redaction notice) → questionnaire → plan (change/remove/add anyway, explain whole plan, save prompt) → guide (beaker, current step, check results, "We saw: CreateSecurityGroup…") → finish → projects → settings (mode, telemetry, delete all data).
   - Pixel icons 16/48/128.
3. `scripts/configure_extension.py`: read `cdk deploy --outputs-file` JSON, write `extension/config.js`, add exact API + Cognito hosts to manifest `host_permissions`.
4. `ml/`: Athena query for training data + recommender training script (deferred until there's data).
5. `README.md`: deploy guide (new AWS account on Free plan, Bedrock model access, `cdk bootstrap`, deploy, load unpacked extension, set extension ID, redeploy).
6. Website (home base for past projects): later.

## Design reference
Pixel style, navy `#0F1626` / panel `#141B2D`, cyan `#5EC8E5`, blue `#3B6FD8`, cork `#E89A6B`, warn `#F2A33A`, ok `#5BD18B`. Fonts: Press Start 2P (labels only), Inter (body). Cards: square corners, 3 px cyan border, `6px 6px 0` hard shadow.

## Notes
- CloudTrail event history is on by default (90 days of management events), so no trail is needed for `LookupEvents`. Events can lag; also run checks directly when the user clicks Done.
- Bedrock model IDs go in `cdk.json` context (`analyzer_model_id`, `writer_model_id`); pick ones enabled in the deploy region.
- Free plan accounts restrict some services; confirm Bedrock is available before deploying. Don't join an AWS Organization (Free Tier credits expire).
