// Opt-in anonymous usage events: queue, batched upload, opt-out and deletion.
// Pure logic with injected dependencies, so tests run the exact code the service worker uses.
//
// Storage (chrome.storage.local):
//   prefs.telemetry   on/off
//   installId         random UUID used for uploads (exists only while telemetry is on)
//   tq                queued events
//   pendingDeletion   install IDs waiting for DELETE /events/{id}; NEVER used for uploads
//   deleteAttempts    failed deletion attempts so far (drives the backoff)
//
// Opt-out / "Delete my usage data", in this order and before any network call:
//   1. telemetry off (plus an in-memory stop counter, so an upload already past its
//      storage read can't send either)
//   2. queue cleared, upload alarm cancelled
//   3. install ID moved to pendingDeletion (removed from installId)
// Then DELETE is retried with exponential backoff (chrome.alarms) until it succeeds.

export const UPLOAD_ALARM = "pb-telemetry";
export const DELETE_ALARM = "pb-usage-delete";
export const PENDING_TEXT = "Usage data stopped. Deletion pending, retrying…";
export const DONE_TEXT = "Usage data deleted: excluded from training now, removed from storage within a month.";

const FIELDS = ["type", "mode", "region", "service_id", "question_id", "answer_value", "check_name",
  "check_ok", "seconds", "app_tags", "plan_services", "final_services"];

// Backoff in minutes: 0.5, 1, 2, 4 … capped at 60 (chrome.alarms can't go below 0.5).
export const backoffMinutes = (attempts) => Math.min(60, 0.5 * 2 ** Math.max(0, attempts - 1));

export function createTelemetry({ local, alarms, fetch, apiUrl, schemaVersion, sessionId, randomUUID, status = () => {}, onPending = () => {} }) {
  let stops = 0; // bumped synchronously on opt-out; uploads re-check it right before fetch
  const configured = () => Boolean(apiUrl) && !apiUrl.includes("REPLACE");

  async function track(event) {
    const { prefs } = await local.get("prefs");
    if (!prefs?.telemetry) return false;
    const clean = {};
    for (const k of FIELDS) if (event?.[k] !== undefined) clean[k] = event[k];
    clean.schema_version = schemaVersion;
    clean.event_id = randomUUID();
    clean.session_id = await sessionId();
    const before = stops;
    let { installId, tq } = await local.get(["installId", "tq"]);
    if (before !== stops || !(await local.get("prefs")).prefs?.telemetry) return false; // opted out meanwhile
    if (!installId) {
      installId = randomUUID();
      await local.set({ installId });
    }
    await local.set({ tq: (tq || []).concat(clean).slice(-200) });
    if (!(await alarms.get(UPLOAD_ALARM))) alarms.create(UPLOAD_ALARM, { periodInMinutes: 1 }); // ≤ 1 request/minute
    return true;
  }

  async function flush() {
    const epoch = stops;
    const { prefs, installId, tq, pendingDeletion } = await local.get(["prefs", "installId", "tq", "pendingDeletion"]);
    if (!prefs?.telemetry || !installId || !tq?.length) {
      await alarms.clear(UPLOAD_ALARM);
      return false;
    }
    if (!configured() || (pendingDeletion || []).includes(installId)) return false;
    const batch = tq.slice(0, 50);
    // No await between this check and fetch(): an opt-out can't slip in between.
    if (epoch !== stops) return false;
    let res;
    try {
      res = await fetch(`${apiUrl}/events`, { // no auth header: events are anonymous
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ install_id: installId, events: batch }),
      });
    } catch {
      return false; // try again next minute
    }
    if (!res.ok) return false;
    const now = (await local.get("tq")).tq || [];
    const sent = new Set(batch.map((e) => e.event_id));
    await local.set({ tq: now.filter((e) => !sent.has(e.event_id)) });
    status(`Sent ${batch.length} anonymous usage event${batch.length === 1 ? "" : "s"}.`);
    return true;
  }

  // Opt-out and "Delete my usage data". Never throws; deletion keeps retrying in the background.
  async function stopAndDelete() {
    stops += 1;                                                        // 1. (in memory, synchronous)
    const { prefs, installId, pendingDeletion } = await local.get(["prefs", "installId", "pendingDeletion"]);
    await local.set({ prefs: { ...(prefs || {}), telemetry: false } }); // 1. telemetry off
    await local.remove("tq");                                          // 2. queue cleared
    await alarms.clear(UPLOAD_ALARM);                                  //    upload alarm cancelled
    const pending = [...new Set([...(pendingDeletion || []), ...(installId ? [installId] : [])])];
    await local.set({ pendingDeletion: pending });                     // 3. ID only as pending deletion
    await local.remove("installId");
    if (!pending.length) {
      await local.remove("pendingDeletion");
      status("Usage data off. Nothing was stored to delete.");
      return { stopped: true, deleted: false, pending: false };
    }
    return retryDeletion();
  }

  // True when the ID is done: deleted (2xx), or our API explicitly says it can never be valid
  // (400 + code "invalid_install_id"). Everything else (network, 404, 429, 5xx, a 400 from
  // anything that isn't our API) keeps it pending, so a deletion is never silently abandoned.
  async function deleteOne(id) {
    let res;
    try {
      res = await fetch(`${apiUrl}/events/${encodeURIComponent(id)}`, { method: "DELETE" });
    } catch {
      return false;
    }
    if (res.ok) return true;
    if (res.status !== 400) return false;
    const body = await res.json().catch(() => null);
    return body?.code === "invalid_install_id";
  }

  // One deletion attempt for every pending ID; reschedules itself with backoff until all succeed.
  async function retryDeletion() {
    const { pendingDeletion, deleteAttempts } = await local.get(["pendingDeletion", "deleteAttempts"]);
    let pending = pendingDeletion || [];
    if (pending.length && configured()) {
      const left = [];
      for (const id of pending) {
        if (!(await deleteOne(id))) left.push(id);
      }
      pending = left;
    } else if (!configured()) {
      pending = []; // nothing can have been uploaded without a configured API
    }
    if (pending.length) {
      const attempts = (deleteAttempts || 0) + 1;
      await local.set({ pendingDeletion: pending, deleteAttempts: attempts });
      alarms.create(DELETE_ALARM, { delayInMinutes: backoffMinutes(attempts) });
      status(PENDING_TEXT);
      onPending(true);
      return { stopped: true, deleted: false, pending: true };
    }
    await local.remove(["pendingDeletion", "deleteAttempts"]);
    await alarms.clear(DELETE_ALARM);
    status(DONE_TEXT);
    onPending(false);
    return { stopped: true, deleted: true, pending: false };
  }

  async function deletionPending() {
    return Boolean((await local.get("pendingDeletion")).pendingDeletion?.length);
  }

  return { track, flush, stopAndDelete, retryDeletion, deletionPending };
}
