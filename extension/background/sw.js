// Background service worker (ES module). Event-driven: no busy loops, no setInterval.
// Owns: sign-in (Cognito + PKCE), the API proxy, the guide state machine, verify
// polling, opt-in telemetry. See lib/messages.js for every message it handles.
//
// Storage map (nothing secret beyond the sign-in tokens; never AWS keys):
//   session: accessToken, accessExp, email, guide, catalog, tsession   (cleared when the browser closes)
//   local:   refreshToken (told to the user in Settings), prefs, installId + tq (only if telemetry is on),
//            guide (only if the user chose Save)

import { CONFIG } from "../config.js";
import { validate, senderKind, routeAllowed, SCHEMA_VERSION } from "../lib/messages.js";
import { redact } from "../lib/redact.js";
import "../lib/fill-policy.js"; // sets globalThis.PBFillPolicy (shared with the content script)

const Policy = globalThis.PBFillPolicy;

const S = chrome.storage.session;
const L = chrome.storage.local;
const REGIONS = new Set(["ca-central-1", "us-east-1", "us-east-2", "us-west-2", "eu-west-1", "eu-central-1", "ap-south-1"]);
const DEFAULT_PREFS = { mode: "beginner", telemetry: false, firstRunDone: false };

class UserError extends Error {}

// ---------------------------------------------------------------- lifecycle

chrome.runtime.onInstalled.addListener(async () => {
  chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
  const { prefs } = await L.get("prefs");
  if (!prefs) await L.set({ prefs: DEFAULT_PREFS });
});

// Content scripts must never read session storage (tokens, guide). This is the default; make it explicit.
S.setAccessLevel?.({ accessLevel: "TRUSTED_CONTEXTS" }).catch(() => {});

chrome.runtime.onStartup.addListener(async () => {
  // Session storage is gone after a browser restart. Restore the guide only if the user chose Save.
  const { guide } = await L.get("guide");
  if (guide?.save) await S.set({ guide: { ...guide, tabId: null } });
});

// ---------------------------------------------------------------- side panel port + status line

let panelPort = null;

chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== "panel" || senderKind(port.sender, chrome.runtime.id) !== "panel") {
    port.disconnect();
    return;
  }
  panelPort = port;
  port.onDisconnect.addListener(() => {
    if (panelPort === port) panelPort = null;
    stopPolling();
  });
  schedulePoll(0);
});

function push(type, payload = {}) {
  try {
    panelPort?.postMessage({ ...payload, type });
  } catch {
    panelPort = null;
  }
}

// Privacy rule 6: whenever something happens in the background, say so in one line.
function status(text) {
  push("status", { text });
}

// ---------------------------------------------------------------- auth (Cognito Hosted UI + PKCE)

const b64url = (bytes) =>
  btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

function configured() {
  if (!CONFIG.CLIENT_ID || CONFIG.CLIENT_ID === "REPLACE" || CONFIG.API_URL.includes("REPLACE")) {
    throw new UserError("The extension isn't set up yet. Run scripts/configure_extension.py after deploying.");
  }
}

async function tokenRequest(params) {
  const res = await fetch(`https://${CONFIG.AUTH_DOMAIN}/oauth2/token`, {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ client_id: CONFIG.CLIENT_ID, ...params }),
  });
  if (!res.ok) throw new UserError("Sign-in failed. Try again.");
  return res.json();
}

function emailFromIdToken(idToken) {
  // Display only. The API verifies the access token itself; we never trust this for auth.
  try {
    const part = idToken.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    return String(JSON.parse(atob(part)).email || "").slice(0, 120);
  } catch {
    return "";
  }
}

async function saveTokens(tok) {
  const set = { accessToken: tok.access_token, accessExp: Date.now() + (tok.expires_in || 3600) * 1000 };
  if (tok.id_token) set.email = emailFromIdToken(tok.id_token); // the id token itself is not kept
  await S.set(set);
  if (tok.refresh_token) await L.set({ refreshToken: tok.refresh_token });
}

async function signIn(signUp = false) {
  configured();
  const verifier = b64url(crypto.getRandomValues(new Uint8Array(32)));
  const challenge = b64url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)));
  const state = b64url(crypto.getRandomValues(new Uint8Array(16)));
  const redirect = chrome.identity.getRedirectURL();
  // Same PKCE + state for both; Cognito's /signup page returns the code to the same redirect.
  const url = new URL(`https://${CONFIG.AUTH_DOMAIN}/${signUp ? "signup" : "oauth2/authorize"}`);
  url.search = new URLSearchParams({
    response_type: "code", client_id: CONFIG.CLIENT_ID, redirect_uri: redirect, scope: "openid email",
    state, code_challenge: challenge, code_challenge_method: "S256",
  });
  status("Opening the sign-in page…");
  let back;
  try {
    back = new URL(await chrome.identity.launchWebAuthFlow({ url: url.href, interactive: true }));
  } catch {
    throw new UserError("Sign-in was closed before it finished.");
  }
  if (back.origin + "/" !== redirect || back.searchParams.get("state") !== state) {
    throw new UserError("Sign-in answer didn't match. Try again.");
  }
  const code = back.searchParams.get("code");
  if (!code) throw new UserError("Sign-in was cancelled.");
  await saveTokens(await tokenRequest({ grant_type: "authorization_code", code, redirect_uri: redirect, code_verifier: verifier }));
  status("Signed in.");
  return authState();
}

async function refresh() {
  const { refreshToken } = await L.get("refreshToken");
  if (!refreshToken) throw new UserError("Sign in first.");
  try {
    await saveTokens(await tokenRequest({ grant_type: "refresh_token", refresh_token: refreshToken }));
  } catch {
    await clearAuth();
    throw new UserError("Your sign-in expired. Sign in again.");
  }
}

async function accessToken() {
  const { accessToken: t, accessExp } = await S.get(["accessToken", "accessExp"]);
  if (t && accessExp > Date.now() + 60_000) return t;
  await refresh();
  return (await S.get("accessToken")).accessToken;
}

async function clearAuth() {
  await S.remove(["accessToken", "accessExp", "email"]);
  await L.remove("refreshToken");
}

async function signOut() {
  const { refreshToken } = await L.get("refreshToken");
  if (refreshToken && !CONFIG.AUTH_DOMAIN.includes("REPLACE")) {
    status("Signing out…");
    await fetch(`https://${CONFIG.AUTH_DOMAIN}/oauth2/revoke`, {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ token: refreshToken, client_id: CONFIG.CLIENT_ID }),
    }).catch(() => {});
  }
  await stopGuide(false);
  await clearAuth();
  await S.clear();
  await L.remove("guide");
  status("Signed out. Sign-in tokens deleted from this browser.");
  return { signedIn: false };
}

async function authState() {
  const [{ accessToken: t, email }, { refreshToken }] = await Promise.all([S.get(["accessToken", "email"]), L.get("refreshToken")]);
  return { signedIn: Boolean(t || refreshToken), email: email || undefined };
}

// ---------------------------------------------------------------- API proxy

async function api(method, path, body, retry = true) {
  configured();
  if (!routeAllowed(method, path)) throw new UserError("That request isn't allowed.");
  const token = await accessToken();
  let res;
  try {
    res = await fetch(CONFIG.API_URL + path, {
      method,
      headers: { authorization: `Bearer ${token}`, ...(body ? { "content-type": "application/json" } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new UserError("Can't reach the server. Check your connection.");
  }
  if (res.status === 401 && retry) {
    await S.remove(["accessToken", "accessExp"]);
    return api(method, path, body, false);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new UserError(typeof data.error === "string" ? data.error.slice(0, 200) : `Request failed (${res.status}).`);
  return data;
}

// Catalog: cached per browser session.
async function getCatalog() {
  const { catalog } = await S.get("catalog");
  if (catalog) return catalog;
  status("Loading step catalog…");
  const data = await api("GET", "/catalog");
  await S.set({ catalog: data.catalog });
  return data.catalog;
}

// ---------------------------------------------------------------- prefs

async function getPrefs() {
  const [{ prefs }, { refreshToken }] = await Promise.all([L.get("prefs"), L.get("refreshToken")]);
  return { ...DEFAULT_PREFS, ...(prefs || {}), save: Boolean((await getGuide())?.save), refreshTokenStored: Boolean(refreshToken) };
}

async function setPrefs(patch) {
  const { prefs } = await L.get("prefs");
  const next = { ...DEFAULT_PREFS, ...(prefs || {}) };
  if (patch.mode) next.mode = patch.mode;
  if (typeof patch.firstRunDone === "boolean") next.firstRunDone = patch.firstRunDone;
  if (typeof patch.telemetry === "boolean" && patch.telemetry !== next.telemetry) {
    next.telemetry = patch.telemetry;
    if (!patch.telemetry) {
      // Opt-out: forget the install ID and drop anything queued, right now.
      await L.remove(["installId", "tq"]);
      await chrome.alarms.clear("pb-telemetry");
      status("Usage data off. Your anonymous ID and queued events were deleted.");
    } else {
      status("Usage data on. Only anonymous, allow-listed events are sent.");
    }
  }
  await L.set({ prefs: next });
  const g = await getGuide();
  if (g && patch.mode) await showStep(g);
  return getPrefs();
}

// ---------------------------------------------------------------- telemetry (opt-in, anonymous)

const TELEMETRY_FIELDS = ["type", "mode", "region", "service_id", "question_id", "answer_value", "check_name",
  "check_ok", "seconds", "app_tags", "plan_services", "final_services"];

async function telemetrySession() {
  const { tsession } = await S.get("tsession");
  if (tsession) return tsession;
  const id = crypto.randomUUID(); // new every session; never linked to the account
  await S.set({ tsession: id });
  return id;
}

async function track(event) {
  const { prefs } = await L.get("prefs");
  if (!prefs?.telemetry) return false;
  const clean = {};
  for (const k of TELEMETRY_FIELDS) if (event[k] !== undefined) clean[k] = event[k];
  clean.schema_version = SCHEMA_VERSION;
  clean.event_id = crypto.randomUUID();
  clean.session_id = await telemetrySession();
  let { installId, tq } = await L.get(["installId", "tq"]);
  if (!installId) {
    installId = crypto.randomUUID();
    await L.set({ installId });
  }
  tq = (tq || []).concat(clean).slice(-200);
  await L.set({ tq });
  // Batched: at most one request a minute.
  if (!(await chrome.alarms.get("pb-telemetry"))) chrome.alarms.create("pb-telemetry", { periodInMinutes: 1 });
  return true;
}

async function flushTelemetry() {
  const [{ prefs }, { installId, tq }] = await Promise.all([L.get("prefs"), L.get(["installId", "tq"])]);
  if (!prefs?.telemetry || !installId || !tq?.length) {
    await chrome.alarms.clear("pb-telemetry");
    return;
  }
  if (CONFIG.API_URL.includes("REPLACE")) return;
  const batch = tq.slice(0, 50);
  try {
    const res = await fetch(CONFIG.API_URL + "/events", { // no auth header: events are anonymous
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ install_id: installId, events: batch }),
    });
    if (!res.ok) return;
  } catch {
    return; // try again next minute
  }
  const now = (await L.get("tq")).tq || [];
  const sent = new Set(batch.map((e) => e.event_id));
  await L.set({ tq: now.filter((e) => !sent.has(e.event_id)) });
  status(`Sent ${batch.length} anonymous usage event${batch.length === 1 ? "" : "s"}.`);
}

// "Delete my usage data": the server adds the ID to the suppression list (training excludes it
// at once; a monthly job purges it from storage). Then the ID and queue are forgotten here.
async function deleteUsageData() {
  const { installId } = await L.get("installId");
  if (installId && !CONFIG.API_URL.includes("REPLACE")) {
    status("Deleting your anonymous usage data…");
    const res = await fetch(`${CONFIG.API_URL}/events/${encodeURIComponent(installId)}`, { method: "DELETE" }).catch(() => null);
    if (!res?.ok) throw new UserError("Couldn't reach the server to delete your usage data. Try again.");
  }
  await L.remove(["installId", "tq"]);
  await chrome.alarms.clear("pb-telemetry");
  const { prefs } = await L.get("prefs");
  await L.set({ prefs: { ...DEFAULT_PREFS, ...(prefs || {}), telemetry: false } });
  status(installId ? "Usage data deleted: excluded from training now, removed from storage within a month." : "No usage data to delete.");
  return { deleted: Boolean(installId) };
}

// ---------------------------------------------------------------- guide state machine

async function getGuide() {
  return (await S.get("guide")).guide || null;
}

async function setGuide(g, { mirror = false } = {}) {
  await S.set({ guide: g });
  if (g?.save) await L.set({ guide: g }); // local mirror only when the user chose Save
  if (g?.save && mirror) await saveRemote(g);
  push("guide.state", { state: g });
  return g;
}

// Returns true only if the server copy was written.
async function saveRemote(g) {
  status("Saving your plan…");
  try {
    await api("PUT", `/projects/${g.projectId}`, {
      title: g.title, plan: g.plan, completed: g.completed, answers: g.answers, region: g.region,
    });
    status("Saved plan.");
    return true;
  } catch (e) {
    status(`Saved on this device only. Couldn't save online: ${e.message}`);
    return false;
  }
}

const cur = (g) => g?.plan?.services?.[g.serviceIdx] || null;

function fillText(s, params) {
  return String(s).replace(/\{(\w+)\}/g, (_, k) => (params[k] === undefined ? "" : String(params[k]).slice(0, 80)));
}

function nextOpenIdx(g, from) {
  const n = g.plan.services.length;
  for (let i = 0; i < n; i++) {
    const idx = (from + i) % n;
    const id = g.plan.services[idx].id;
    if (!g.completed.includes(id) && !g.skipped.includes(id)) return idx;
  }
  return -1;
}

async function startGuide(m, sender) {
  const services = m.plan.services.slice(0, 12);
  const region = REGIONS.has(m.region) ? m.region : CONFIG.REGION;
  const g = {
    sessionId: await telemetrySession(),
    projectId: typeof m.projectId === "string" && /^[a-f0-9-]{36}$/.test(m.projectId) ? m.projectId : null,
    save: Boolean(m.save),
    region,
    title: redact(String(m.title || m.plan.app_summary || "My project").slice(0, 80)).text,
    plan: { ...m.plan, services },
    answers: m.answers && typeof m.answers === "object" ? m.answers : {},
    serviceIdx: 0,
    substepIdx: 0,
    completed: (m.completed || []).filter((x) => typeof x === "string").slice(0, 20),
    skipped: [],
    unverified: [],
    keptAnyway: [],
    verify: {},
    stepStartedAt: new Date(Date.now() - 2 * 60_000).toISOString(),
    finished: false,
    tabId: null,
  };
  if (g.save && !g.projectId) g.projectId = crypto.randomUUID();
  g.serviceIdx = Math.max(0, nextOpenIdx(g, 0));
  await getCatalog().catch(() => null);
  await setGuide(g, { mirror: g.save });
  track({ type: "step_started", service_id: cur(g)?.id, mode: (await getPrefs()).mode, region });
  await openConsole(g);
  status(`Guiding: ${cur(g)?.title || "your plan"}.`);
  return g;
}

async function stopGuide(sendEnd = true) {
  const g = await getGuide();
  stopPolling();
  if (g?.tabId) sendToTab(g.tabId, { type: "overlay.hide" });
  if (g && sendEnd && !g.finished) { // a finished guide already sent its one session_end
    track({ type: "session_end", final_services: g.completed, plan_services: g.plan.services.map((s) => s.id) });
  }
  await S.remove(["guide", "tsession"]);
  if (!g?.save) await L.remove("guide");
  push("guide.state", { state: null });
  return { stopped: true };
}

// Which console tab are we guiding? Reuse the active console tab, otherwise open one.
async function openConsole(g) {
  const svc = cur(g);
  const catalog = (await S.get("catalog")).catalog || {};
  const entry = svc && catalog[svc.id];
  if (!entry) {
    await showStep(g); // custom step: the side panel shows it, no page to open
    return false;
  }
  const url = fillText(entry.console, { region: g.region });
  if (!/^https:\/\/([a-z0-9-]+\.)*console\.aws\.amazon\.com\//.test(url)) return false; // only ever the AWS console
  let tab = g.tabId ? await chrome.tabs.get(g.tabId).catch(() => null) : null;
  if (!tab) {
    const [active] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
    tab = active && /^https:\/\/([a-z0-9-]+\.)*console\.aws\.amazon\.com\//.test(active.url || "") ? active : null;
  }
  if (tab) {
    await chrome.tabs.update(tab.id, { url, active: true });
  } else {
    tab = await chrome.tabs.create({ url, active: true });
  }
  g.tabId = tab.id;
  await setGuide(g);
  status(`Opened ${entry.title} in the AWS console.`);
  return true; // overlay.show is sent when the page finishes loading (tabs.onUpdated)
}

function sendToTab(tabId, msg, options) {
  return chrome.tabs.sendMessage(tabId, msg, options).catch(() => null);
}

async function buildStep(g) {
  const svc = cur(g);
  if (!svc || g.finished) return null;
  const entry = ((await S.get("catalog")).catalog || {})[svc.id];
  if (!entry) return null;
  const { mode } = await getPrefs();
  const subs = entry.substeps || [];
  const sub = subs[Math.min(g.substepIdx, subs.length - 1)];
  const params = { ...(entry.defaults || {}), ...(svc.params || {}) };
  const target = {
    text: (sub.target?.text || []).map((t) => fillText(t, params)),
    label: (sub.target?.label || []).map((t) => fillText(t, params)),
  };
  const v = g.verify[svc.id];
  let warn = null;
  if (v && (v.status === "warn" || v.status === "fail")) {
    const bad = v.results.find((r) => r.ok === false && !g.keptAnyway.includes(r.name));
    if (bad) warn = { check: bad.name, text: `${bad.detail} ${bad.fix}`.trim(), canKeep: bad.level === "advice" };
  }
  return {
    serviceId: svc.id, title: entry.title, index: g.substepIdx, total: subs.length,
    substepId: sub.id, text: fillText(sub[mode] || sub.beginner, params), target,
    urlMatch: entry.url_match, awsHandles: entry.aws_handles, youHandle: entry.you_handle,
    // Only fields the catalog lists for this substep, checked by the policy before they reach the page.
    fill: Policy.resolve(sub.fill || [], params), warn, mode,
  };
}

async function showStep(g) {
  push("guide.state", { state: g });
  if (!g.tabId) return;
  const step = await buildStep(g);
  if (!step) {
    sendToTab(g.tabId, { type: "overlay.hide" });
    return;
  }
  sendToTab(g.tabId, { type: "overlay.show", step });
}

async function completeService(g, how) {
  const svc = cur(g);
  if (!svc) return g;
  if (how === "skipped") {
    if (!g.skipped.includes(svc.id)) g.skipped.push(svc.id);
    track({ type: "step_skipped", service_id: svc.id });
  } else {
    if (!g.completed.includes(svc.id)) g.completed.push(svc.id);
    if (how === "unverified" && !g.unverified.includes(svc.id)) g.unverified.push(svc.id);
    track({ type: "step_done", service_id: svc.id, seconds: Math.round((Date.now() - Date.parse(g.stepStartedAt)) / 1000) });
  }
  poll.pendings = 0;
  const next = nextOpenIdx(g, g.serviceIdx + 1);
  if (next < 0) {
    g.finished = true;
    stopPolling();
    if (g.tabId) sendToTab(g.tabId, { type: "overlay.hide" });
    await setGuide(g, { mirror: true });
    track({ type: "session_end", final_services: g.completed, plan_services: g.plan.services.map((s) => s.id) });
    status("All steps finished.");
    return g;
  }
  g.serviceIdx = next;
  g.substepIdx = 0;
  g.stepStartedAt = new Date(Date.now() - 2 * 60_000).toISOString();
  await setGuide(g, { mirror: true });
  track({ type: "step_started", service_id: cur(g).id });
  await openConsole(g);
  schedulePoll(poll.base);
  return g;
}

async function guideAction(m, sender, kind) {
  const g = await getGuide();
  if (!g) throw new UserError("No guide is running.");
  // A console tab may only drive the guide it belongs to.
  if (kind === "content" && sender.tab?.id !== g.tabId) throw new UserError("Not the guided tab.");
  const svc = cur(g);
  const catalog = (await S.get("catalog")).catalog || {};
  const entry = svc && catalog[svc.id];
  const last = entry ? Math.max(0, entry.substeps.length - 1) : 0;

  switch (m.type) {
    case "guide.next":
      g.substepIdx = Math.max(0, Math.min(last, g.substepIdx + m.dir));
      await setGuide(g);
      await showStep(g);
      return g;
    case "guide.goto":
      if (m.serviceIdx >= g.plan.services.length) throw new UserError("No such step.");
      g.serviceIdx = m.serviceIdx;
      g.substepIdx = 0;
      g.stepStartedAt = new Date(Date.now() - 2 * 60_000).toISOString();
      poll.pendings = 0;
      await setGuide(g);
      await openConsole(g);
      return g;
    case "guide.done":
      if (!entry) return completeService(g, "done"); // custom step: confirmed manually
      if (g.substepIdx < last) {
        g.substepIdx += 1;
        await setGuide(g);
        await showStep(g);
        return g;
      }
      return verifyNow("done");
    case "guide.skip":
      return completeService(g, "skipped");
    case "guide.keepAnyway": {
      if (!g.keptAnyway.includes(m.check)) g.keptAnyway.push(m.check);
      track({ type: "keep_anyway", service_id: svc?.id, check_name: m.check });
      status("Kept as you set it. I won't warn about that again.");
      const v = g.verify[svc?.id];
      if (v?.status === "warn" && v.results.every((r) => r.ok !== false || (r.level === "advice" && g.keptAnyway.includes(r.name)))) {
        return completeService(g, "done");
      }
      await setGuide(g);
      await showStep(g);
      return g;
    }
    default:
      throw new UserError("Unknown action.");
  }
}

async function explain(m) {
  const g = await getGuide();
  const svc = cur(g);
  if (!svc) throw new UserError("No step to explain.");
  const step = await buildStep(g);
  const q = m.question ? redact(String(m.question)).text : undefined; // on-device redaction first
  track({ type: "explain_clicked", service_id: svc.id });
  status("Asking for an explanation…");
  const r = await api("POST", "/explain", {
    service_id: svc.id, substep_id: step?.substepId || "", topic: step?.text || svc.why || svc.title,
    depth: m.depth === "deep" ? "deep" : "short", ...(q ? { question: q } : {}),
  });
  status("");
  return { text: String(r.text || "").slice(0, 1500), redacted: r.redacted || [] };
}

async function saveChoice(save) {
  const g = await getGuide();
  if (!g) throw new UserError("Nothing to save yet.");
  g.save = save;
  if (save) {
    g.projectId = g.projectId || crypto.randomUUID();
    await setGuide(g);
    const remoteSaved = await saveRemote(g);
    return { saved: true, local: true, remoteSaved, projectId: g.projectId };
  }
  await L.remove("guide");
  await setGuide(g);
  status("Not saved. Your plan disappears when you close the browser.");
  return { saved: false, local: false, remoteSaved: false };
}

// ---------------------------------------------------------------- verification polling
// 10 s while a step is active, backing off to 30 s then 60 s after repeated "pending".
// Paused when the side panel is closed or the console tab is hidden. Immediate on Done.

const poll = { timer: null, hidden: false, pendings: 0, base: 10_000, busy: false };

function stopPolling() {
  clearTimeout(poll.timer);
  poll.timer = null;
  chrome.alarms.clear("pb-verify");
}

function pollDelay() {
  return poll.pendings >= 6 ? 60_000 : poll.pendings >= 3 ? 30_000 : poll.base;
}

async function schedulePoll(delay = pollDelay()) {
  clearTimeout(poll.timer);
  poll.timer = null;
  const g = await getGuide();
  const active = g && !g.finished && panelPort && !poll.hidden && cur(g) &&
    ((await S.get("catalog")).catalog || {})[cur(g).id];
  if (!active) {
    chrome.alarms.clear("pb-verify");
    return;
  }
  poll.timer = setTimeout(() => verifyNow("poll"), delay); // one-shot, re-armed after each check
  // Backstop in case the worker is suspended between checks.
  if (!(await chrome.alarms.get("pb-verify"))) chrome.alarms.create("pb-verify", { periodInMinutes: 1 });
}

async function verifyNow(reason) {
  const g = await getGuide();
  const svc = cur(g);
  if (!svc || g.finished || poll.busy) return g;
  poll.busy = true;
  clearTimeout(poll.timer);
  let result;
  try {
    status("Checking CloudTrail and your settings…");
    result = await api("POST", "/verify", { service_id: svc.id, region: g.region, params: svc.params || {}, since: g.stepStartedAt });
  } catch (e) {
    poll.busy = false;
    if (/Connect your AWS account/.test(e.message)) {
      status("Connect your AWS account (read-only) so I can check steps automatically.");
      if (reason === "done") return completeService(g, "unverified");
      stopPolling();
      return g;
    }
    status(`Couldn't check: ${e.message}`);
    poll.pendings += 1;
    schedulePoll();
    return g;
  }
  poll.busy = false;
  const prev = g.verify[svc.id]?.status;
  g.verify[svc.id] = result;
  if (prev !== result.status) {
    for (const r of result.results) if (r.ok !== null) track({ type: "check_result", service_id: svc.id, check_name: r.name, check_ok: r.ok });
  }
  push("verify.result", { result });
  if (g.tabId) sendToTab(g.tabId, { type: "verify.result", result });
  const seen = result.seen?.[0];
  status(seen ? `We saw: ${seen.event}${seen.resources?.[0] ? ` (${seen.resources[0]})` : ""}` : `Checked: ${result.status}.`);

  const advicePending = result.results.some((r) => r.ok === false && r.level === "advice" && !g.keptAnyway.includes(r.name));
  if (result.status === "pass" || (result.status === "warn" && !advicePending)) return completeService(g, "done");
  poll.pendings = result.status === "warn" ? 0 : poll.pendings + 1;
  await setGuide(g);
  await showStep(g); // card shows the warning + Keep anyway
  schedulePoll(); // keep watching: fixing it in the console turns the warning into a pass
  return g;
}

chrome.alarms.onAlarm.addListener((a) => {
  if (a.name === "pb-telemetry") flushTelemetry();
  if (a.name === "pb-verify" && !poll.timer && !poll.busy) schedulePoll(0);
});

// ---------------------------------------------------------------- tabs

chrome.tabs.onUpdated.addListener(async (tabId, info) => {
  if (info.status !== "complete") return;
  const g = await getGuide();
  if (g && g.tabId === tabId && !g.finished) showStep(g);
});

chrome.tabs.onRemoved.addListener(async (tabId) => {
  const g = await getGuide();
  if (g && g.tabId === tabId) {
    g.tabId = null;
    stopPolling();
    await setGuide(g);
    status("Console tab closed. Guide paused.");
  }
});

// ---------------------------------------------------------------- message router

async function handle(m, sender, kind) {
  switch (m.type) {
    case "auth.signIn": return signIn(m.signUp === true);
    case "auth.signOut": return signOut();
    case "auth.state": return authState();
    case "api.call": {
      const data = await api(m.method, m.path, m.body);
      if (m.path === "/me" && m.method === "DELETE") {
        // Account deleted: also suppress this browser's anonymous usage data, then sign out.
        const usage = await deleteUsageData().catch(() => ({ deleted: false, failed: true }));
        await signOut();
        return { ...data, usage_data: usage };
      }
      return data;
    }
    case "guide.start": return startGuide(m, sender);
    case "guide.state": return getGuide();
    case "guide.next":
    case "guide.goto":
    case "guide.done":
    case "guide.skip":
    case "guide.keepAnyway": return guideAction(m, sender, kind);
    case "guide.explain": {
      const g = await getGuide();
      if (kind === "content" && sender.tab?.id !== g?.tabId) throw new UserError("Not the guided tab.");
      return explain(m);
    }
    case "guide.save": return saveChoice(m.save);
    case "guide.stop": return stopGuide(true);
    case "overlay.targetFound": {
      const g = await getGuide();
      if (g?.tabId === sender.tab?.id) sendToTab(g.tabId, { type: "overlay.targetFound", token: m.token });
      return {};
    }
    case "overlay.openPage": {
      const g = await getGuide();
      if (!g || (kind === "content" && sender.tab?.id !== g.tabId)) throw new UserError("No guide is running.");
      return { opened: await openConsole(g) };
    }
    case "page.visibility": {
      const g = await getGuide();
      if (g?.tabId !== sender.tab?.id || sender.frameId !== 0) return {};
      poll.hidden = m.hidden;
      if (m.hidden) stopPolling();
      else schedulePoll(0);
      return {};
    }
    case "fill.preview":
    case "fill.apply":
    case "fill.undo": {
      const g = await getGuide();
      if (!g?.tabId) throw new UserError("Open the console page first.");
      const res = await sendToTab(g.tabId, { type: m.type });
      if (!res) throw new UserError("I can't see the form yet. Wait for the page to load.");
      return res;
    }
    case "fill.result": {
      const g = await getGuide();
      if (g?.tabId !== sender.tab?.id) return {};
      if (m.undone !== undefined) status(`Undid ${Number(m.undone) || 0} field${m.undone === 1 ? "" : "s"} I filled.`);
      else status(`Filled ${m.filled.length} field${m.filled.length === 1 ? "" : "s"}${m.blocked.length ? `, left ${m.blocked.length} to you` : ""}. Review, then click the final button yourself.`);
      return {};
    }
    case "telemetry.track": return { queued: await track(m.event) };
    case "telemetry.deleteMine": return deleteUsageData();
    case "prefs.get": return getPrefs();
    case "prefs.set": return setPrefs(m);
    default: throw new UserError("Unknown message.");
  }
}

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  const kind = senderKind(sender, chrome.runtime.id);
  const err = validate(msg, kind);
  if (err) {
    reply({ ok: false, error: err });
    return false;
  }
  handle(msg, sender, kind).then(
    (data) => reply({ ok: true, data: data ?? null }),
    (e) => reply({ ok: false, error: e instanceof UserError ? e.message : "Something went wrong. Try again." }),
  );
  return true;
});
