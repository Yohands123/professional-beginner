// Plain Node tests for opt-out / "Delete my usage data". Run: node extension/lib/telemetry-client.test.mjs
// Proves: nothing is uploaded after opt-out even when deletion fails, the steps happen before any
// network call, and the backoff retry eventually clears the pending install ID.
import assert from "node:assert";
import { createTelemetry, backoffMinutes, UPLOAD_ALARM, DELETE_ALARM, PENDING_TEXT, DONE_TEXT } from "./telemetry-client.js";

const API = "https://abc123.execute-api.ca-central-1.amazonaws.com";
let uuidN = 0;
const uuid = () => `00000000-0000-4000-8000-${String(++uuidN).padStart(12, "0")}`;

function setup({ deleteResults = [] } = {}) {
  const data = { prefs: { mode: "beginner", telemetry: true } };
  const local = {
    async get(keys) {
      await Promise.resolve(); // async like chrome.storage
      const out = {};
      for (const k of [].concat(keys)) if (k in data) out[k] = structuredClone(data[k]);
      return out;
    },
    async set(obj) { await Promise.resolve(); Object.assign(data, structuredClone(obj)); },
    async remove(keys) { await Promise.resolve(); for (const k of [].concat(keys)) delete data[k]; },
  };
  const alarmMap = new Map();
  const created = [];
  const alarms = {
    async get(name) { return alarmMap.get(name); },
    create(name, info) { alarmMap.set(name, info); created.push([name, info]); },
    async clear(name) { return alarmMap.delete(name); },
  };
  const calls = [];
  const results = [...deleteResults];
  const fetch = async (url, init) => {
    // Snapshot of local state at the instant of the network call.
    calls.push({ url, method: init.method, body: init.body, state: structuredClone(data), alarms: [...alarmMap.keys()] });
    if (init.method === "DELETE") {
      // A result is "ok", "network", a status number, or { status, body }.
      const r = results.length ? results.shift() : "ok";
      if (r === "network") throw new Error("offline");
      const status = r === "ok" ? 200 : typeof r === "number" ? r : r.status;
      const body = typeof r === "object" ? r.body : { error: "x" };
      return { ok: status >= 200 && status < 300, status, json: async () => body };
    }
    return { ok: true, status: 200 };
  };
  const statuses = [];
  const pendingPushes = [];
  const t = createTelemetry({
    local, alarms, fetch, apiUrl: API, schemaVersion: 2, sessionId: async () => "s-1", randomUUID: uuid,
    status: (s) => statuses.push(s), onPending: (p) => pendingPushes.push(p),
  });
  return { t, data, alarmMap, created, calls, statuses, pendingPushes };
}

const posts = (calls) => calls.filter((c) => c.method === "POST");
const deletes = (calls) => calls.filter((c) => c.method === "DELETE");

let passed = 0;
const failures = [];
async function test(name, fn) {
  try {
    await fn();
    passed++;
  } catch (e) {
    failures.push(`${name}: ${e.message}`);
  }
}

await test("opted in: events queue and upload with the install ID", async () => {
  const { t, data, calls } = setup();
  assert.strictEqual(await t.track({ type: "plan_shown" }), true);
  assert.strictEqual(await t.flush(), true);
  assert.strictEqual(posts(calls).length, 1);
  assert.strictEqual(JSON.parse(posts(calls)[0].body).install_id, data.installId);
});

await test("steps 1-3 are done before ANY network call", async () => {
  const { t, calls } = setup({ deleteResults: [503] });
  await t.track({ type: "plan_shown" });
  assert.strictEqual(calls.length, 0);
  await t.stopAndDelete();
  const first = calls[0];
  assert.strictEqual(first.method, "DELETE");
  assert.strictEqual(first.state.prefs.telemetry, false, "1. telemetry off");
  assert.ok(!("tq" in first.state), "2. queue cleared");
  assert.ok(!first.alarms.includes(UPLOAD_ALARM), "2. upload alarm cancelled");
  assert.ok(!("installId" in first.state), "3. install ID no longer usable for uploads");
  assert.strictEqual(first.state.pendingDeletion.length, 1, "3. kept only as pending deletion");
});

await test("no upload after opt-out when the delete call keeps failing", async () => {
  const { t, data, calls, statuses } = setup({ deleteResults: ["network", 503, 500, 429, "network"] });
  for (let i = 0; i < 5; i++) await t.track({ type: "step_done", service_id: "vpc" });
  const r = await t.stopAndDelete();
  assert.deepStrictEqual(r, { stopped: true, deleted: false, pending: true });
  // Everything that could trigger an upload: the old alarm firing, new events, more retries.
  for (let i = 0; i < 4; i++) {
    await t.flush();
    assert.strictEqual(await t.track({ type: "step_done" }), false);
    await t.retryDeletion();
  }
  assert.strictEqual(posts(calls).length, 0, "no event may be sent after opt-out");
  assert.ok(!("tq" in data) && !("installId" in data));
  assert.strictEqual(data.pendingDeletion.length, 1);
  assert.strictEqual(statuses.at(-1), PENDING_TEXT);
});

await test("an upload already in progress can't send after opt-out starts", async () => {
  const { t, calls } = setup({ deleteResults: [503] });
  await t.track({ type: "plan_shown" });
  const flushing = t.flush();        // starts reading storage…
  const stopping = t.stopAndDelete(); // …opt-out begins before it reaches fetch
  await Promise.all([flushing, stopping]);
  assert.strictEqual(posts(calls).length, 0);
});

await test("a track() racing the opt-out is dropped", async () => {
  const { t, data } = setup({ deleteResults: [503] });
  const tracking = t.track({ type: "plan_shown" });
  await t.stopAndDelete();
  assert.strictEqual(await tracking, false);
  assert.ok(!("tq" in data) && !("installId" in data));
});

await test("retry with backoff eventually clears the pending ID", async () => {
  const { t, data, alarmMap, created, calls, statuses, pendingPushes } = setup({ deleteResults: ["network", 503, 429] });
  await t.track({ type: "plan_shown" });
  const id = data.installId;
  await t.stopAndDelete();                       // attempt 1 fails
  await t.retryDeletion();                       // attempt 2 fails (alarm fired)
  await t.retryDeletion();                       // attempt 3 fails
  const delays = created.filter(([n]) => n === DELETE_ALARM).map(([, i]) => i.delayInMinutes);
  assert.deepStrictEqual(delays, [0.5, 1, 2], "exponential backoff via chrome.alarms");
  assert.strictEqual(await t.deletionPending(), true);
  const r = await t.retryDeletion();             // attempt 4 succeeds
  assert.deepStrictEqual(r, { stopped: true, deleted: true, pending: false });
  assert.ok(!("pendingDeletion" in data) && !("deleteAttempts" in data), "pending ID deleted locally");
  assert.ok(!alarmMap.has(DELETE_ALARM), "retry alarm cleared");
  assert.ok(deletes(calls).every((c) => c.url.endsWith(`/events/${id}`)));
  assert.strictEqual(deletes(calls).length, 4);
  assert.strictEqual(statuses.at(-1), DONE_TEXT);
  assert.deepStrictEqual(pendingPushes, [true, true, true, false]);
  assert.strictEqual(posts(calls).length, 0);
});

await test("404 is never treated as done: keeps retrying with backoff and shows Deletion pending", async () => {
  const { t, data, alarmMap, created, calls, statuses, pendingPushes } = setup({ deleteResults: [404, 404, 404, "ok"] });
  await t.track({ type: "plan_shown" });
  await t.stopAndDelete();
  await t.retryDeletion();
  await t.retryDeletion();
  assert.strictEqual(await t.deletionPending(), true, "a 404 must not drop the pending ID");
  assert.strictEqual(data.pendingDeletion.length, 1);
  assert.ok(alarmMap.has(DELETE_ALARM), "retry is still scheduled");
  assert.deepStrictEqual(created.filter(([n]) => n === DELETE_ALARM).map(([, i]) => i.delayInMinutes), [0.5, 1, 2]);
  assert.deepStrictEqual(statuses.slice(-3), [PENDING_TEXT, PENDING_TEXT, PENDING_TEXT]);
  assert.deepStrictEqual(pendingPushes, [true, true, true]);
  await t.retryDeletion();                       // the endpoint is back
  assert.ok(!("pendingDeletion" in data));
  assert.strictEqual(statuses.at(-1), DONE_TEXT);
  assert.strictEqual(posts(calls).length, 0);
});

await test("a 400 without our explicit code keeps retrying", async () => {
  const { t, data } = setup({ deleteResults: [400, { status: 400, body: { error: "Bad request", code: "something_else" } },
    { status: 400, body: null }] });
  await t.track({ type: "plan_shown" });
  await t.stopAndDelete();
  await t.retryDeletion();
  await t.retryDeletion();
  assert.strictEqual(data.pendingDeletion.length, 1);
  assert.strictEqual(data.deleteAttempts, 3);
});

await test("only a 400 with code invalid_install_id drops the pending ID", async () => {
  const { t, data, alarmMap } = setup({ deleteResults: [{ status: 400, body: { error: "That isn't a usage-data ID.", code: "invalid_install_id" } }] });
  await t.track({ type: "plan_shown" });
  const r = await t.stopAndDelete();
  assert.deepStrictEqual(r, { stopped: true, deleted: true, pending: false });
  assert.ok(!("pendingDeletion" in data) && !alarmMap.has(DELETE_ALARM));
});

await test("backoff is capped at 60 minutes", async () => {
  assert.strictEqual(backoffMinutes(1), 0.5);
  assert.strictEqual(backoffMinutes(20), 60);
});

await test("opting back in uses a NEW install ID; the old one keeps deleting and is never uploaded", async () => {
  const { t, data, calls } = setup({ deleteResults: [503, "ok"] });
  await t.track({ type: "plan_shown" });
  const oldId = data.installId;
  await t.stopAndDelete();
  data.prefs.telemetry = true; // user opts in again
  await t.track({ type: "plan_shown" });
  assert.notStrictEqual(data.installId, oldId);
  await t.flush();
  assert.ok(posts(calls).every((c) => JSON.parse(c.body).install_id !== oldId));
  await t.retryDeletion();
  assert.ok(!("pendingDeletion" in data));
});

await test("opt-out with nothing stored makes no network call", async () => {
  const { t, calls, data } = setup();
  const r = await t.stopAndDelete();
  assert.deepStrictEqual(r, { stopped: true, deleted: false, pending: false });
  assert.strictEqual(calls.length, 0);
  assert.strictEqual(data.prefs.telemetry, false);
});

console.log(`${passed} passed, ${failures.length} failed`);
if (failures.length) {
  for (const f of failures) console.log("FAIL " + f);
  process.exit(1);
}
