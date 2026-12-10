// Plain Node tests for async planning. Run: node extension/lib/analyze-job.test.mjs
import assert from "node:assert";
import { runAnalyze, Cancelled, POLL_MS, MAX_WAIT_MS, STAGE_TEXT } from "./analyze-job.js";

const JOB = "11111111-2222-4333-8444-555555555555";
let passed = 0;
const failures = [];
async function test(name, fn) {
  try { await fn(); passed++; } catch (e) { failures.push(`${name}: ${e.stack || e}`); }
}

// Fake send(): scripted GET answers; records every call.
function fakeSend({ post = { job_id: JOB, status: "running", redacted: ["Password"] }, polls = [] } = {}) {
  const calls = [];
  const send = async (type, m) => {
    assert.strictEqual(type, "api.call");
    calls.push(`${m.method} ${m.path}`);
    if (m.method === "POST") return typeof post === "function" ? post(m) : post;
    if (m.method === "DELETE") return { cancelled: true };
    const next = polls.shift();
    if (next instanceof Error) throw next;
    return next ?? { status: "running", stage: "thinking" };
  };
  return { send, calls };
}
// Fake clock + sleep: each sleep advances time by its ms, no real waiting.
function clock() {
  let t = 0;
  const sleeps = [];
  return { now: () => t, sleep: async (ms, signal) => { if (signal?.aborted) throw new Cancelled(); sleeps.push(ms); t += ms; }, sleeps };
}

const PLAN = { app_summary: "x", services: [{ id: "ec2" }, { id: "budget" }] };

await test("POST returns a job id, then polls every 3 s with status lines until done", async () => {
  const { send, calls } = fakeSend({ polls: [
    { status: "running", stage: "reading_repo" }, { status: "running", stage: "checking_prices" },
    { status: "done", plan: PLAN }] });
  const c = clock();
  const lines = [];
  const r = await runAnalyze(send, { description: "d" }, { onStatus: (t) => lines.push(t), sleep: c.sleep, now: c.now });
  assert.deepStrictEqual(r, { plan: PLAN, redacted: ["Password"] });
  assert.deepStrictEqual(c.sleeps, [POLL_MS, POLL_MS, POLL_MS]);
  assert.strictEqual(POLL_MS, 3000);
  assert.deepStrictEqual(calls, ["POST /analyze", `GET /analyze/${JOB}`, `GET /analyze/${JOB}`, `GET /analyze/${JOB}`]);
  assert.deepStrictEqual(lines, [STAGE_TEXT.queued, "Reading your repo…", "Checking prices…"]);
});

await test("cancel stops polling and deletes the job on the server", async () => {
  const ac = new AbortController();
  const { send, calls } = fakeSend();
  const c = clock();
  let n = 0;
  const p = runAnalyze(send, {}, { signal: ac.signal, now: c.now,
    sleep: async (ms, signal) => { if (++n === 3) ac.abort(); if (signal.aborted) throw new Cancelled(); } });
  await assert.rejects(p, Cancelled);
  await Promise.resolve();
  assert.deepStrictEqual(calls.filter((x) => x.startsWith("GET")).length, 2);
  assert.strictEqual(calls.at(-1), `DELETE /analyze/${JOB}`);
});

await test("abort during a poll request still cancels and never returns the plan", async () => {
  const ac = new AbortController();
  const calls = [];
  const send = async (_t, m) => {
    calls.push(m.method);
    if (m.method === "POST") return { job_id: JOB };
    if (m.method === "GET") { ac.abort(); return { status: "done", plan: PLAN }; }
    return {};
  };
  const c = clock();
  await assert.rejects(runAnalyze(send, {}, { signal: ac.signal, sleep: c.sleep, now: c.now }), Cancelled);
  assert.deepStrictEqual(calls, ["POST", "GET", "DELETE"]);
});

await test("a failed job shows the server's message and isn't cancelled again", async () => {
  const { send, calls } = fakeSend({ polls: [{ status: "failed", error: "The planner didn't finish. Try again." }] });
  const c = clock();
  await assert.rejects(runAnalyze(send, {}, { sleep: c.sleep, now: c.now }), /didn't finish/);
  assert.ok(!calls.some((x) => x.startsWith("DELETE")));
});

await test("brief network errors are retried; persistent ones give up and cancel", async () => {
  const err = () => new Error("Can't reach the server. Check your connection.");
  let s = fakeSend({ polls: [err(), err(), { status: "done", plan: PLAN }] });
  let c = clock();
  assert.deepStrictEqual((await runAnalyze(s.send, {}, { sleep: c.sleep, now: c.now })).plan, PLAN);

  s = fakeSend({ polls: [err(), err(), err()] });
  c = clock();
  await assert.rejects(runAnalyze(s.send, {}, { sleep: c.sleep, now: c.now }), /Can't reach/);
  assert.strictEqual(s.calls.at(-1), `DELETE /analyze/${JOB}`);
});

await test("gives up after the max wait and cancels the job", async () => {
  const { send, calls } = fakeSend({ polls: Array(500).fill({ status: "running", stage: "thinking" }) });
  const c = clock();
  await assert.rejects(runAnalyze(send, {}, { sleep: c.sleep, now: c.now }), /too long/);
  assert.ok(c.now() > MAX_WAIT_MS && c.now() <= MAX_WAIT_MS + 2 * POLL_MS);
  assert.strictEqual(calls.at(-1), `DELETE /analyze/${JOB}`);
});

await test("a bad job id from the server is never put into a path", async () => {
  const { send, calls } = fakeSend({ post: { job_id: "../me" } });
  const c = clock();
  await assert.rejects(runAnalyze(send, {}, { sleep: c.sleep, now: c.now }), /didn't start/);
  assert.deepStrictEqual(calls, ["POST /analyze"]);
});

await test("done without a plan is an error, not an endless wait", async () => {
  const { send } = fakeSend({ polls: [{ status: "done" }] });
  const c = clock();
  await assert.rejects(runAnalyze(send, {}, { sleep: c.sleep, now: c.now }), /empty/);
});

await test("unknown stage falls back to a generic line", async () => {
  const { send } = fakeSend({ polls: [{ status: "running", stage: "<img src=x>" }, { status: "done", plan: PLAN }] });
  const c = clock();
  const lines = [];
  await runAnalyze(send, {}, { onStatus: (t) => lines.push(t), sleep: c.sleep, now: c.now });
  assert.deepStrictEqual(lines, [STAGE_TEXT.queued, STAGE_TEXT.thinking]);
});

console.log(`${passed} passed, ${failures.length} failed`);
if (failures.length) {
  for (const f of failures) console.log("FAIL " + f);
  process.exit(1);
}
