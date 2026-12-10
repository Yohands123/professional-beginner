// Side panel router. Vanilla ES modules; screens are lazy-loaded.
// Screen contract: export function render(root, state, send)  (see lib/messages.js).

import { send } from "../lib/messages.js";
import { screenRoot } from "../lib/dom.js";

const SCREENS = {
  signin: () => import("./screens/signin.js"),
  firstrun: () => import("./screens/firstrun.js"),
  connect: () => import("./screens/connect.js"),
  new: () => import("./screens/newproject.js"),
  questionnaire: () => import("./screens/questionnaire.js"),
  plan: () => import("./screens/plan.js"),
  guide: () => import("./screens/guide.js"),
  finish: () => import("./screens/finish.js"),
  projects: () => import("./screens/projects.js"),
  settings: () => import("./screens/settings.js"),
};
const SIGNED_OUT_OK = new Set(["signin"]);

const main = document.getElementById("screen");
const statusEl = document.getElementById("status");

// App state. Screens get a frozen snapshot plus go() and set().
const app = {
  screen: "",
  auth: { signedIn: false },
  prefs: { mode: "beginner", telemetry: false, save: false, refreshTokenStored: false, firstRunDone: false },
  me: null,
  guide: null,
  status: "",
  catalog: null,     // GET /catalog, cached for this panel session
  draft: null,       // { repo_url, description, region, title } for the current new project
  plan: null,        // latest plan from POST /analyze
  answers: {},
  redacted: [],
  extra: null,       // data passed with go()
};

function snapshot() {
  const { screen, ...rest } = app;
  return Object.freeze({ ...rest, screen, go, set, catalogFor });
}

let renderSeq = 0;
async function render() {
  const seq = ++renderSeq;
  const name = app.screen;
  let mod;
  try {
    mod = await SCREENS[name]();
  } catch {
    if (seq !== renderSeq) return;
    main.replaceChildren(document.createTextNode("This screen isn't built yet."));
    return;
  }
  if (seq !== renderSeq) return;
  const root = screenRoot("section"); // drops null/undefined children: no "undefined" on screen
  root.className = `screen-${name}`;
  main.replaceChildren(root);
  try {
    await mod.render(root, snapshot(), send);
  } catch (e) {
    root.append(document.createTextNode(e?.message || "Something went wrong."));
  }
}

export function go(screen, extra = null) {
  if (!SCREENS[screen]) return;
  if (!app.auth.signedIn && !SIGNED_OUT_OK.has(screen)) screen = "signin";
  app.screen = screen;
  app.extra = extra;
  main.scrollTop = 0;
  render();
  main.focus({ preventScroll: true });
}

export function set(patch) {
  Object.assign(app, patch || {});
  render();
}

// Catalog for the guide screen (public, cached for this panel session).
async function catalogFor() {
  if (app.catalog) return app.catalog;
  const data = await send("api.call", { method: "GET", path: "/catalog" });
  app.catalog = data.catalog || {};
  return app.catalog;
}

function showStatus(text) {
  app.status = String(text || "").slice(0, 200);
  statusEl.textContent = app.status;
}

// Sticky line while the background keeps retrying "Delete my usage data".
const PENDING_TEXT = "Usage data stopped. Deletion pending, retrying…";
const deletionEl = document.createElement("p");
deletionEl.className = "notice";
deletionEl.setAttribute("role", "status");
deletionEl.hidden = true;
deletionEl.style.cssText = "margin:0;padding:6px 14px;background:var(--panel)";
statusEl.before(deletionEl);
function showDeletionPending(pending) {
  deletionEl.hidden = !pending;
  deletionEl.textContent = pending ? PENDING_TEXT : "";
}

// ------------------------------------------------------------ background port (status, guide pushes)

function connect() {
  const port = chrome.runtime.connect({ name: "panel" });
  port.onMessage.addListener((msg) => {
    if (!msg || typeof msg.type !== "string") return;
    if (msg.type === "status") {
      if (msg.text) showStatus(msg.text);
    } else if (msg.type === "usage.deletion") {
      showDeletionPending(msg.pending === true);
    } else if (msg.type === "guide.state") {
      app.guide = msg.state || null;
      if (app.guide?.finished && app.screen === "guide") go("finish");
      else if (app.screen === "guide") render();
    } else if (msg.type === "verify.result") {
      if (app.screen === "guide") render();
    }
  });
  port.onDisconnect.addListener(() => setTimeout(connect, 500)); // worker restarted: reconnect
}

// ------------------------------------------------------------ boot

async function boot() {
  connect();
  document.getElementById("home").addEventListener("click", () => go(app.guide && !app.guide.finished ? "guide" : "new"));
  document.getElementById("nav-projects").addEventListener("click", () => go("projects"));
  document.getElementById("nav-settings").addEventListener("click", () => go("settings"));

  try {
    app.auth = await send("auth.state");
    app.prefs = await send("prefs.get");
    showDeletionPending(app.prefs.usageDeletionPending === true);
  } catch (e) {
    showStatus(e.message);
  }
  if (!app.auth.signedIn) return go("signin");
  if (!app.prefs.firstRunDone) return go("firstrun");
  app.guide = await send("guide.state").catch(() => null);
  if (app.guide && !app.guide.finished) return go("guide");
  try {
    app.me = await send("api.call", { method: "GET", path: "/me" });
    if (app.me.catalog) app.catalog = app.me.catalog;
  } catch (e) {
    showStatus(e.message);
  }
  go(app.me && !app.me.connected ? "connect" : "new");
}

// Called by the sign-in screen after auth.signIn succeeds.
export async function afterSignIn() {
  app.auth = await send("auth.state");
  app.prefs = await send("prefs.get");
  boot2();
}
async function boot2() {
  if (!app.prefs.firstRunDone) return go("firstrun");
  try {
    app.me = await send("api.call", { method: "GET", path: "/me" });
  } catch (e) {
    showStatus(e.message);
  }
  go(app.me && !app.me.connected ? "connect" : "new");
}

// Sign-in / sign-out from any screen: keep auth state in sync with the background.
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && "refreshToken" in changes) {
    const signedIn = Boolean(changes.refreshToken.newValue);
    if (signedIn !== app.auth.signedIn) {
      app.auth = { signedIn };
      if (signedIn) afterSignIn();
      else {
        Object.assign(app, { me: null, guide: null, plan: null, draft: null, answers: {} });
        go("signin");
      }
    }
  }
});

boot();
