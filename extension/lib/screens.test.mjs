// Renders every side panel screen in a fake DOM and fails if any visible text says "undefined", "null",
// "NaN" or "[object …]" (a missing value leaking into the UI). Run: node extension/lib/screens.test.mjs
import assert from "node:assert";
import { readFileSync, readdirSync } from "node:fs";
import { installDom, visibleText } from "./fake-dom.mjs";
import { screenRoot } from "./dom.js";

const document = installDom();
const CATALOG = JSON.parse(readFileSync(new URL("./fixtures/catalog.json", import.meta.url), "utf8"));
globalThis.chrome = {
  runtime: { getURL: (p) => `chrome-extension://test/${p}`, id: "test" },
  tabs: { create: async () => ({}) },
  storage: { onChanged: { addListener() {} } },
};

const BAD = /\bundefined\b|\bnull\b|\bNaN\b|\[object [A-Za-z]+\]/;
let passed = 0;
const failures = [];
async function test(name, fn) {
  try { await fn(); passed++; } catch (e) { failures.push(`${name}: ${e.stack || e}`); }
}
const settle = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0)); };

// ---------- realistic fixtures (and sparse ones: optional fields missing) ----------
const PLAN = {
  app_summary: "A Flask blog with Postgres.", app_tags: ["flask", "postgres"], confidence: 0.55, est_minutes: 30,
  est_monthly_usd: 22.87,
  questions: [
    { id: "traffic", text: "How many visitors a day?", why: "Sizes the server.", recommended: "under_10",
      recommended_reason: "Small to start.", changes: ["ec2"],
      options: [{ value: "under_10", label: "Under 10" }, { value: "10_50", label: "10 to 50" }] },
    { id: "uptime", text: "How much downtime is OK?", recommended: "best_effort", changes: [],
      options: [{ value: "best_effort", label: "Some is fine" }] },
  ],
  services: [
    { id: "vpc", title: "Network", status: "needed", why: "Everything lives in it.", pillar: "security", est_monthly_usd: 0, params: { name: "blog-vpc" }, guided: true },
    { id: "security_group", title: "Firewall", status: "needed", why: "Only web traffic in.", pillar: "security", est_monthly_usd: 0, params: { name: "web-sg" }, guided: true },
    { id: "ec2", title: "App server", status: "needed", why: "Runs Flask.", pillar: "performance", est_monthly_usd: 7.59, params: { name: "blog", instance_type: "t3.micro" }, guided: true },
    { id: "custom-route53", title: "Domain", status: "recommended", why: "A nice URL.", pillar: "operational", est_monthly_usd: 0.5, params: {}, guided: false, custom_steps: ["Register a domain"] },
    { id: "budget", title: "Budget alert", status: "recommended", why: "So AWS emails you.", pillar: "cost", est_monthly_usd: 0, params: {}, guided: true },
  ],
  left_out: [
    { title: "Amazon Lightsail", why: "One box fits.", est_monthly_usd: 10, cost_note: "about $12/month less than EC2 + RDS" },
    { title: "NAT Gateway", why: "Not needed." }, // no cost fields: must not print "undefined"
  ],
};
const SPARSE_PLAN = { app_summary: "", confidence: 0.9, questions: [], left_out: [],
  services: [{ id: "budget", title: "Budget alert", status: "recommended", why: "", pillar: "cost", est_monthly_usd: 0, guided: true }] };

const GUIDE = {
  sessionId: "11111111-2222-4333-8444-555555555555", projectId: null, save: false, region: "us-east-2", title: "blog",
  plan: PLAN, answers: {}, serviceIdx: 1, substepIdx: 0, completed: ["vpc"], skipped: [], keptAnyway: [],
  unverified: [], stepStartedAt: "2026-12-10T00:00:00Z", tabId: null, finished: false,
  verify: { security_group: { service_id: "security_group", status: "warn", checked_at: "2026-12-10T00:01:00Z",
    results: [{ name: "sg_no_world_ssh", ok: false, msg: "SSH is open to the world.", fix: "Limit it to your IP." }],
    seen: [{ event: "CreateSecurityGroup", time: "2026-12-10T00:00:30Z", resources: ["web-sg"] }] } },
};

function fakeSend(over = {}) {
  const calls = [];
  const send = async (type, m = {}) => {
    calls.push([type, m]);
    if (type in over) return typeof over[type] === "function" ? over[type](m) : over[type];
    if (type === "api.call") {
      const key = `${m.method} ${m.path}`;
      if (key === "GET /connect") return { external_id: "ext-123", trusted_account_id: "123456789012", role_name: "ProfessionalBeginnerReadOnly", connected: false };
      if (key === "GET /projects") return { projects: [{ id: "a".repeat(8) + "-0000-4000-8000-" + "0".repeat(12), title: "blog", updated_at: "2026-12-10T00:00:00Z", done: 1, total: 3 }, { id: "b".repeat(8) + "-0000-4000-8000-" + "0".repeat(12), title: "", done: 0, total: 0 }] };
      if (key === "GET /me") return { mode: "beginner", telemetry: false, connected: true, account_hint: "5477", catalog: CATALOG };
      if (key === "GET /catalog") return { catalog: CATALOG };
      return {};
    }
    if (type === "prefs.get") return { mode: "beginner", telemetry: false, save: false, refreshTokenStored: true, firstRunDone: true };
    if (type === "guide.state") return GUIDE;
    if (type === "auth.state") return { signedIn: true };
    return {};
  };
  return { send, calls };
}

function makeState(extra = {}) {
  const st = {
    screen: "", auth: { signedIn: true }, prefs: { mode: "beginner", telemetry: false, save: false, refreshTokenStored: true, firstRunDone: true },
    me: { mode: "beginner", connected: true, account_hint: "5477", catalog: CATALOG }, guide: null, status: "",
    catalog: CATALOG, draft: { repo_url: "", description: "A blog", region: "us-east-2", title: "blog" },
    plan: null, answers: {}, redacted: [], extra: null, ...extra,
  };
  st.go = () => {};
  st.set = () => {};
  st.catalogFor = async () => CATALOG;
  return Object.freeze(st);
}

async function renderScreen(name, stateExtra = {}, sendOver = {}) {
  const mod = await import(`../sidepanel/screens/${name}.js`);
  const root = screenRoot("section"); // the same root the router (sidepanel/app.js) uses
  document.body.replaceChildren(root);
  const { send } = fakeSend(sendOver);
  await mod.render(root, makeState(stateExtra), send);
  await settle();
  return root;
}

function assertClean(root, label) {
  const bad = visibleText(root).filter((t) => BAD.test(t));
  assert.deepStrictEqual(bad, [], `${label} shows a missing value: ${JSON.stringify(bad)}`);
  assert.ok(root.textContent.trim().length > 0, `${label} rendered nothing`);
}

await test("screen roots drop null/undefined/false children like h() does", () => {
  const root = screenRoot("section");
  root.append("a", undefined, null, false, ["b", undefined]);
  root.prepend(null, "z");
  assert.strictEqual(root.textContent, "zab");
  root.replaceChildren(undefined, "c");
  assert.strictEqual(root.textContent, "c");
});

// ---------- every screen, with full and with sparse/missing optional state ----------
const CASES = {
  signin: [{}, { accountNotice: "Your account was deleted." }, { usageDeletionPending: true }],
  firstrun: [{}, { me: null }],
  connect: [{}],
  newproject: [{}, { draft: null }],
  questionnaire: [{ plan: PLAN }, { plan: PLAN, extra: { index: 1 } }],
  plan: [{ plan: PLAN, redacted: ["Password"] }, { plan: SPARSE_PLAN }],
  guide: [{ guide: GUIDE, plan: PLAN }, { guide: { ...GUIDE, verify: {}, completed: [], serviceIdx: 3 }, plan: PLAN }],
  finish: [{ guide: { ...GUIDE, finished: true, completed: ["vpc", "security_group", "ec2", "custom-route53", "budget"] } },
    { guide: { ...GUIDE, finished: true }, extra: { savedProject: true } }],
  projects: [{}],
  settings: [{}, { usageNotice: "Excluded from training now." }],
};

const screenFiles = readdirSync(new URL("../sidepanel/screens/", import.meta.url)).filter((f) => f.endsWith(".js") && f !== "beaker.js");
await test("every screen file has render cases", () => {
  assert.deepStrictEqual(screenFiles.map((f) => f.replace(/\.js$/, "")).sort(), Object.keys(CASES).sort());
});

for (const [name, states] of Object.entries(CASES)) {
  for (const [i, extra] of states.entries()) {
    await test(`${name} #${i + 1} shows no undefined/null`, async () => assertClean(await renderScreen(name, extra), `${name} #${i + 1}`));
  }
}

await test("signin without a notice has no stray text (the reported bug)", async () => {
  const root = await renderScreen("signin", { accountNotice: undefined });
  assert.ok(!root.childNodes.some((n) => n.data === "undefined" || n.data === "false" || n.data === ""));
  assert.match(root.textContent, /Invite only/);
  assert.doesNotMatch(root.textContent, /Create account/);
});

await test("plan: Add anyway on a left-out item without cost shows no undefined", async () => {
  const root = await renderScreen("plan", { plan: PLAN });
  const add = root.querySelectorAll("button").filter((b) => b.textContent === "Add anyway");
  assert.strictEqual(add.length, 2);
  add[1].click();
  await settle();
  assertClean(root, "plan after Add anyway");
  assert.match(root.textContent, /about \$12\/month less than EC2 \+ RDS/);
});

await test("newproject: a planning error leaves no undefined status line", async () => {
  const root = await renderScreen("newproject", {}, { "api.call": async () => { throw new Error("The planner couldn't start. Try again in a minute."); } });
  root.querySelectorAll("button").find((b) => b.textContent === "Make my plan").click();
  await settle();
  assertClean(root, "newproject after error");
  assert.match(root.textContent, /couldn't start/);
});

console.log(`${passed} passed, ${failures.length} failed`);
if (failures.length) {
  for (const f of failures) console.log("FAIL " + f);
  process.exit(1);
}
