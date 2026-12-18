// Message contract: side panel <-> background (service worker) <-> content script.
//
// Every message is a plain object { type, ...payload }. Requests go through
// chrome.runtime.sendMessage (panel -> bg, content -> bg) or chrome.tabs.sendMessage
// (bg -> content). Every request gets exactly one response:
//     { ok: true, data }            on success
//     { ok: false, error: "..." }   on failure (error is a short, user-safe line)
// Pushes (bg -> panel) travel over the long-lived "panel" port and get no response.
//
// SECURITY
// - The background accepts a type only from the sender kind listed in `from`
//   (see senderKind()). The content script runs inside the AWS console page, so it
//   may only send the few "content" types below and can never call the API.
// - Payloads are validated by shape (validate()); unknown types are rejected.
// - All text in payloads is untrusted. Render it with textContent only (never as HTML).
// - No message ever carries AWS keys, passwords or input values.
//
// SIDE PANEL SCREEN CONTRACT (Codex: signin, settings, projects, finish, beaker)
//   export function render(root, state, send)
//     root   an empty <section>; the screen owns its children
//     state  read-only snapshot plus helpers:
//              state.auth     { signedIn, email? }
//              state.prefs    { mode: "beginner"|"pro", telemetry: bool, save: bool,
//                               refreshTokenStored: bool }
//              state.me       GET /me result or null
//              state.guide    guide state (see GUIDE STATE below) or null
//              state.status   last one-line background status
//              state.go(screen, extra?)   navigate: "signin" | "firstrun" | "connect" |
//                             "new" | "questionnaire" | "plan" | "guide" | "finish" |
//                             "projects" | "settings"
//              state.set(patch)           merge patch into app state and re-render
//     send   send(type, payload) -> Promise<data>; rejects with Error(message)
//   Screens must not poll or start timers (CSS animations only).
//
// GUIDE STATE (bg owns it; the panel receives copies via "guide.state")
//   {
//     sessionId,             random UUID per guide session (telemetry only)
//     projectId,             set only when the user chose Save
//     save,                  true if the user chose Save (mirror to local + PUT /projects/{id})
//     region, title,
//     plan,                  normalized plan from POST /analyze
//     answers,               { question_id: value }
//     serviceIdx, substepIdx,
//     completed: [serviceId], skipped: [serviceId], keptAnyway: [checkName],
//     unverified: [serviceId],  completed by the user while no account was connected
//     verify: { [serviceId]: VerifyResult },
//     stepStartedAt,         ISO time the current service started (CloudTrail "since")
//     tabId,                 the console tab being guided (or null)
//     finished               true once every service is completed or skipped
//   }
// Pushes on the "panel" port: { type: "guide.state", state }, { type: "verify.result", result },
// { type: "status", text }, { type: "usage.deletion", pending }. The panel connects with
// chrome.runtime.connect({ name: "panel" }).
// VerifyResult = POST /verify response:
//   { service_id, status: "pass"|"warn"|"fail"|"pending", results: [CheckResult],
//     seen: [{ event, time, resources: [] }], checked_at }

export const SCHEMA_VERSION = 2; // telemetry event schema (see backend/lambdas/pb/telemetry.py)

// type -> { from: allowed sender kinds, desc, payload, response }
// Sender kinds: "panel" (side panel page), "content" (content script in a console tab),
// "bg" (background -> content / panel; never accepted from outside).
export const TYPES = {
  // ---------- auth ----------
  "auth.signIn": {
    from: ["panel"],
    desc: "Cognito Hosted UI sign-in with PKCE (chrome.identity.launchWebAuthFlow).",
    payload: {},  // invite only: there is no sign-up page (testers are added in Cognito by hand)
    response: { signedIn: "boolean", email: "string?" },
  },
  "auth.signOut": {
    from: ["panel"],
    desc: "Revokes the refresh token, clears all tokens and the guide state.",
    payload: {},
    response: { signedIn: "false" },
  },
  "auth.state": {
    from: ["panel"],
    desc: "Is the user signed in? Never returns tokens.",
    payload: {},
    response: { signedIn: "boolean", email: "string?" },
  },

  // ---------- API proxy ----------
  "api.call": {
    from: ["panel"],
    desc: "Calls the backend with the access token (refreshes once on 401). Only routes in API_ROUTES.",
    payload: { method: "GET|POST|PUT|DELETE", path: "string, e.g. /projects/<uuid>", body: "object?" },
    response: "the API's JSON body",
  },

  // ---------- guide ----------
  "guide.start": {
    from: ["panel"],
    desc: "Starts guiding a plan. Opens the first service's console page and shows the overlay.",
    payload: { plan: "object", answers: "object?", region: "string", title: "string?",
               projectId: "uuid?", completed: "string[]?", save: "boolean?" },
    response: "GuideState",
  },
  "guide.state": {
    from: ["panel", "bg"],
    desc: "panel -> bg: get the current state. bg -> panel (push): state changed.",
    payload: {},
    response: "GuideState | null",
  },
  "guide.next": {
    from: ["panel", "content"],
    desc: "Move to the next (dir=1) or previous (dir=-1) substep without claiming it's done.",
    payload: { dir: "1|-1" },
    response: "GuideState",
  },
  "guide.goto": {
    from: ["panel"],
    desc: "Jump to a service (e.g. the user picks one in the plan list).",
    payload: { serviceIdx: "number" },
    response: "GuideState",
  },
  "guide.done": {
    from: ["panel", "content"],
    desc: "User clicked Done. On the last substep (or a manual/custom step) verifies right away.",
    payload: {},
    response: "GuideState",
  },
  "guide.skip": {
    from: ["panel", "content"],
    desc: "Skip the current service and move on.",
    payload: {},
    response: "GuideState",
  },
  "guide.keepAnyway": {
    from: ["panel", "content"],
    desc: "Accept a warning once (risk + cost already shown). No more nagging for that check.",
    payload: { check: "string, check name" },
    response: "GuideState",
  },
  "guide.explain": {
    from: ["panel", "content"],
    desc: "Explain the current step (POST /explain). Model text: render with textContent only.",
    payload: { depth: "short|deep", question: "string? (redacted on device before sending)" },
    response: { text: "string", redacted: "string[]" },
  },
  "guide.save": {
    from: ["panel"],
    desc: "User agreed to save (plan + steps, no keys/data). Mirrors to local + PUT /projects/{id}.",
    payload: { save: "boolean" },
    response: { saved: "boolean", local: "boolean (kept in this browser)",
                remoteSaved: "boolean (PUT /projects succeeded)", projectId: "uuid?" },
  },
  "guide.stop": {
    from: ["panel"],
    desc: "End guiding: hides the overlay, stops polling, sends session_end if opted in.",
    payload: {},
    response: { stopped: "true" },
  },

  // ---------- autofill ("Fill it for me") ----------
  "fill.preview": {
    from: ["panel", "bg"],
    desc: "panel -> bg -> content: show the Fill preview card for the current substep.",
    payload: { entries: "FillEntry[] (bg adds them; panel sends {})" },
    response: { shown: "boolean" },
  },
  "fill.apply": {
    from: ["panel", "bg"],
    desc: "panel -> bg -> content: fill after the user confirmed the preview. Never clicks Create.",
    payload: {},
    response: { filled: "string[] field labels", blocked: "[{label, reason}]" },
  },
  "fill.undo": {
    from: ["panel", "bg"],
    desc: "panel -> bg -> content: clear what WE typed (we never read the field's previous value).",
    payload: {},
    response: { undone: "number" },
  },
  "fill.result": {
    from: ["content"],
    desc: "content -> bg: what was filled / blocked (labels only, never values the user typed).",
    payload: { filled: "string[]", blocked: "[{label, reason}]", undone: "number?" },
    response: {},
  },

  // ---------- overlay ----------
  "overlay.show": {
    from: ["bg"],
    desc: "bg -> every frame of the console tab: show this step (Shadow DOM is created now).",
    payload: { step: "OverlayStep (see below)" },
    response: { frame: "top|sub" },
  },
  "overlay.hide": {
    from: ["bg"],
    desc: "bg -> every frame: remove the overlay, observers and listeners. Back to idle.",
    payload: {},
    response: {},
  },
  "overlay.targetFound": {
    from: ["content", "bg"],
    desc: "content -> bg: this frame found the target. bg -> all frames: the winning token (others hide).",
    payload: { token: "string, random per frame (a content script can't know its own frameId)" },
    response: {},
  },
  "overlay.openPage": {
    from: ["content", "panel"],
    desc: "Open the current service's console page. bg builds the URL from the catalog, never from the message.",
    payload: {},
    response: { opened: "boolean" },
  },
  "page.visibility": {
    from: ["content"],
    desc: "Top frame only, while guiding: tab hidden/visible. bg pauses verify polling while hidden.",
    payload: { hidden: "boolean" },
    response: {},
  },

  // ---------- verification ----------
  "verify.result": {
    from: ["bg"],
    desc: "bg -> panel (push) and -> content: latest VerifyResult for the current service.",
    payload: { result: "VerifyResult" },
    response: {},
  },

  // ---------- status ----------
  "status": {
    from: ["bg"],
    desc: "bg -> panel (push): one-line status, e.g. 'Checking CloudTrail…'. Always shown.",
    payload: { text: "string" },
    response: {},
  },

  // ---------- telemetry (opt-in only) ----------
  "telemetry.track": {
    from: ["panel"],
    desc: "Queue one anonymous event. Dropped unless the user opted in. bg adds schema_version, event_id, session_id.",
    payload: { event: "{ type, ...allow-listed fields from telemetry.py }" },
    response: { queued: "boolean" },
  },

  "telemetry.deleteMine": {
    from: ["panel"],
    desc: "Delete my usage data. Before any network call: telemetry off, queue + upload alarm cleared, install ID kept " +
      "only as pending deletion. Then DELETE /events/{install_id} retried with backoff (chrome.alarms) until it succeeds.",
    payload: {},
    response: { stopped: "true", deleted: "boolean", pending: "boolean (true while retrying)" },
  },

  // ---------- preferences ----------
  "prefs.get": {
    from: ["panel"],
    desc: "Read preferences.",
    payload: {},
    response: { mode: "beginner|pro", telemetry: "boolean", save: "boolean", refreshTokenStored: "boolean", firstRunDone: "boolean",
                usageDeletionPending: "boolean" },
  },
  "prefs.set": {
    from: ["panel"],
    desc: "Change preferences. telemetry=false runs the same stop-then-delete flow as telemetry.deleteMine.",
    payload: { mode: "beginner|pro?", telemetry: "boolean?", firstRunDone: "boolean?" },
    response: "the new prefs",
  },
};

// OverlayStep (bg -> content in overlay.show):
// {
//   serviceId, title, index, total,          // e.g. "Security groups", substep 2 of 4
//   substepId, text,                          // card text (catalog text, params filled in)
//   target: { text: [..], label: [..] },      // visible text to look for
//   hint,                                     // "" or a plain-words tip shown when the target isn't found
//   urlMatch,                                 // regex source: are we on the right page?
//   awsHandles, youHandle,                    // shared-responsibility one-liner
//   fill: [FillEntry],                        // already policy-checked by bg; may be []
//   warn: { check, text } | null,             // shows "Keep anyway"
//   mode: "beginner"|"pro"
// }
// FillEntry: { field: { label: [..] }, kind: "text"|"textarea"|"select"|"radio"|"checkbox"|"toggle",
//              value: "resolved value", display: "Name → web-sg" }

// Backend routes the side panel may call through api.call. Anything else is refused.
export const API_ROUTES = [
  ["POST", /^\/analyze$/],                                  // starts a planning job -> {job_id}
  ["GET", /^\/analyze\/[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/],    // poll it
  ["DELETE", /^\/analyze\/[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/], // cancel it
  ["POST", /^\/explain$/],
  ["GET", /^\/connect$/],
  ["POST", /^\/connect$/],
  ["POST", /^\/verify$/],
  ["GET", /^\/projects$/],
  ["GET", /^\/projects\/[a-f0-9-]{36}$/],
  ["PUT", /^\/projects\/[a-f0-9-]{36}$/],
  ["DELETE", /^\/projects\/[a-f0-9-]{36}$/],
  ["GET", /^\/me$/],
  ["PUT", /^\/me$/],
  ["DELETE", /^\/me$/],
  ["GET", /^\/catalog$/],
];

export function routeAllowed(method, path) {
  return typeof method === "string" && typeof path === "string" && path.length <= 80 &&
    API_ROUTES.some(([m, re]) => m === method && re.test(path));
}

// Which kind of extension context sent a message (used by the background only).
export function senderKind(sender, extensionId) {
  if (!sender || sender.id !== extensionId) return null; // other extensions / web pages: never
  if (sender.tab) {
    // content scripts only run in console frames (see manifest); double-check the URL
    return /^https:\/\/([a-z0-9-]+\.)*console\.aws\.amazon\.com\//.test(sender.url || "") ? "content" : null;
  }
  if ((sender.url || "").startsWith(`chrome-extension://${extensionId}/sidepanel/`)) return "panel";
  return null;
}

// Shape checks for incoming messages. Returns an error string, or "" if OK.
const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const CHECKS = {
  "api.call": (m) => (routeAllowed(m.method, m.path) && (m.body === undefined || isObj(m.body)) ? "" : "That request isn't allowed."),
  "guide.start": (m) => (isObj(m.plan) && Array.isArray(m.plan.services) && typeof m.region === "string" ? "" : "Bad plan."),
  "guide.next": (m) => (m.dir === 1 || m.dir === -1 ? "" : "Bad direction."),
  "guide.goto": (m) => (Number.isInteger(m.serviceIdx) && m.serviceIdx >= 0 ? "" : "Bad step."),
  "guide.keepAnyway": (m) => (typeof m.check === "string" && m.check.length <= 40 ? "" : "Bad check."),
  "guide.explain": (m) => ((m.question === undefined || (typeof m.question === "string" && m.question.length <= 500)) ? "" : "Question too long."),
  "guide.save": (m) => (typeof m.save === "boolean" ? "" : "Bad choice."),
  "auth.signIn": (m) => (m.signUp === undefined || m.signUp === false ? "" : "Sign-up is invite only."),
  "page.visibility": (m) => (typeof m.hidden === "boolean" ? "" : "Bad visibility."),
  "overlay.targetFound": (m) => (typeof m.token === "string" && /^[a-z0-9]{8,40}$/.test(m.token) ? "" : "Bad token."),
  "telemetry.track": (m) => (isObj(m.event) && typeof m.event.type === "string" ? "" : "Bad event."),
  "prefs.set": (m) => ((m.mode === undefined || m.mode === "beginner" || m.mode === "pro") &&
    (m.telemetry === undefined || typeof m.telemetry === "boolean") &&
    (m.firstRunDone === undefined || typeof m.firstRunDone === "boolean") ? "" : "Bad preference."),
  "fill.result": (m) => (Array.isArray(m.filled) && Array.isArray(m.blocked) ? "" : "Bad fill result."),
};

export function validate(msg, kind) {
  if (!isObj(msg) || typeof msg.type !== "string") return "Bad message.";
  const spec = TYPES[msg.type];
  if (!spec) return "Unknown message.";
  if (!kind || !spec.from.includes(kind)) return "Not allowed from here.";
  const check = CHECKS[msg.type];
  return check ? check(msg) : "";
}

// Helper for the side panel: send(type, payload) -> Promise<data>.
export async function send(type, payload = {}) {
  const res = await chrome.runtime.sendMessage({ ...payload, type });
  if (!res) throw new Error("The extension didn't answer. Try again.");
  if (!res.ok) throw new Error(res.error || "Something went wrong.");
  return res.data;
}
