// Async planning: POST /analyze returns {job_id}; poll GET /analyze/{job_id} every 3 s until done.
// Cancel = stop polling + DELETE the job, so the worker stops before its next model call.
// Pure module (no DOM, no chrome.*): the side panel passes `send`; Node tests pass fakes.

export const POLL_MS = 3000;
export const MAX_WAIT_MS = 6 * 60 * 1000; // worker timeout is 5 min; the server also reports dead jobs
const MAX_POLL_ERRORS = 3;                // brief network blips are retried, then we give up
const JOB_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

export const STAGE_TEXT = {
  queued: "Starting the planner…",
  thinking: "Thinking about your app…",
  reading_repo: "Reading your repo…",
  checking_prices: "Checking prices…",
  writing: "Writing your plan…",
};

export class Cancelled extends Error {
  constructor() { super("Cancelled."); this.name = "Cancelled"; }
}

function wait(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(new Cancelled());
    const t = setTimeout(() => { signal?.removeEventListener("abort", stop); resolve(); }, ms);
    const stop = () => { clearTimeout(t); reject(new Cancelled()); };
    signal?.addEventListener("abort", stop, { once: true });
  });
}

/**
 * Runs one planning job. Resolves {plan, redacted}; rejects with Cancelled or an Error with a user message.
 * onStatus(text) gets a short status line each poll.
 */
export async function runAnalyze(send, body, { onStatus = () => {}, signal, sleep = wait, now = Date.now } = {}) {
  if (signal?.aborted) throw new Cancelled();
  const started = await send("api.call", { method: "POST", path: "/analyze", body });
  const jobId = started?.job_id;
  if (typeof jobId !== "string" || !JOB_ID.test(jobId)) throw new Error("The planner didn't start. Try again.");
  const cancel = () => send("api.call", { method: "DELETE", path: `/analyze/${jobId}` }).catch(() => {});
  const t0 = now();
  let errors = 0;
  let finished = false; // the server already ended the job: nothing to cancel
  onStatus(STAGE_TEXT.queued);
  try {
    for (;;) {
      await sleep(POLL_MS, signal);
      if (signal?.aborted) throw new Cancelled();
      let r;
      try {
        r = await send("api.call", { method: "GET", path: `/analyze/${jobId}` });
        errors = 0;
      } catch (e) {
        if (++errors >= MAX_POLL_ERRORS) throw e;
        continue;
      }
      if (signal?.aborted) throw new Cancelled();
      if (r?.status === "done") {
        finished = true;
        if (!r.plan || !Array.isArray(r.plan.services)) throw new Error("The plan came back empty. Try again.");
        return { plan: r.plan, redacted: Array.isArray(started.redacted) ? started.redacted : [] };
      }
      if (r?.status === "failed") {
        finished = true;
        throw new Error(typeof r.error === "string" ? r.error : "The planner couldn't finish. Try again.");
      }
      if (now() - t0 > MAX_WAIT_MS) throw new Error("This is taking too long. Try again.");
      onStatus(STAGE_TEXT[r?.stage] || STAGE_TEXT.thinking);
    }
  } catch (e) {
    if (!finished) cancel(); // cancel, timeout or lost connection: don't leave the model running
    throw e;
  }
}
