// New project: public GitHub link and/or a description. Secrets are removed ON DEVICE first.
import { h, button, busy } from "../../lib/dom.js";
import { redact } from "../../lib/redact.js";
import { runAnalyze, Cancelled } from "../../lib/analyze-job.js";

const REGIONS = [
  ["ca-central-1", "Canada (Central)"], ["us-east-1", "US East (N. Virginia)"], ["us-east-2", "US East (Ohio)"],
  ["us-west-2", "US West (Oregon)"], ["eu-west-1", "Europe (Ireland)"], ["eu-central-1", "Europe (Frankfurt)"],
  ["ap-south-1", "Asia Pacific (Mumbai)"],
];
const REPO = /^https:\/\/github\.com\/[A-Za-z0-9-]{1,39}\/[A-Za-z0-9._-]{1,100}\/?$/;

export function render(root, state, send) {
  const d = state.draft || {};
  const repo = h("input", { type: "url", placeholder: "https://github.com/owner/repo", value: d.repo_url || "", spellcheck: "false" });
  const desc = h("textarea", { placeholder: "What does your app do? Who uses it? Anything you already know you need (database, file uploads, logins)?", maxlength: "4000" });
  desc.value = d.description || "";
  const region = h("select", {}, REGIONS.map(([v, t]) => h("option", { value: v, selected: (d.region || "ca-central-1") === v }, `${t} · ${v}`)));
  const notice = h("p", { class: "notice", role: "status" });
  // While the planner runs (async job, polled every 3 s): one status line + Cancel.
  const progress = h("p", { class: "muted small", role: "status", "aria-live": "polite" });
  let controller = null;
  const cancel = button("Cancel", () => controller?.abort());
  cancel.hidden = true;

  // Live redaction notice (debounced, no timers while idle).
  let t = 0;
  const check = () => {
    clearTimeout(t);
    t = setTimeout(() => {
      const { found } = redact(desc.value);
      notice.textContent = found.length
        ? `I'll remove ${found.join(", ")} on this device before sending. Never paste secrets here.`
        : "";
    }, 300);
  };
  desc.addEventListener("input", check);
  check();

  const go = button("Make my plan", () => busy(go, root, async () => {
    const repoUrl = repo.value.trim();
    if (repoUrl && !REPO.test(repoUrl)) throw new Error("Use a public repo link like https://github.com/owner/repo. Private repo? Describe it instead.");
    const { text: description, found } = redact(desc.value.trim());
    if (!repoUrl && !description) throw new Error("Add a public GitHub link or describe your project.");
    const draft = { repo_url: repoUrl, description, region: region.value, title: titleFrom(repoUrl, description) };
    if (found.length) notice.textContent = `Removed ${found.join(", ")} before sending.`;
    send("telemetry.track", { event: { type: "session_start", mode: state.prefs.mode, region: draft.region } }).catch(() => {});
    controller = new AbortController();
    cancel.hidden = false;
    let r;
    try {
      r = await runAnalyze(send, { repo_url: repoUrl || undefined, description, region: draft.region }, {
        signal: controller.signal,
        onStatus: (text) => {
          if (!root.isConnected) return controller?.abort(); // left this screen: stop the job too
          progress.textContent = text;
        },
      });
    } catch (e) {
      if (e instanceof Cancelled) { progress.textContent = "Cancelled. Nothing was kept."; return; }
      progress.textContent = "";
      throw e;
    } finally {
      cancel.hidden = true;
      controller = null;
    }
    const plan = r.plan;
    send("telemetry.track", { event: { type: "plan_shown", plan_services: plan.services.map((s) => s.id), app_tags: plan.app_tags || [], region: draft.region } }).catch(() => {});
    state.set({ draft, plan, answers: {}, redacted: [...found, ...(r.redacted || [])] });
    state.go(plan.questions?.length ? "questionnaire" : "plan");
  }), "primary");

  root.append(
    h("h1", {}, "New project"),
    h("label", { class: "field" }, h("span", {}, "Public GitHub repo (optional)"), repo),
    h("p", { class: "muted small" }, "Public repos only. I never ask for GitHub tokens. For a private repo, describe it below."),
    h("label", { class: "field" }, h("span", {}, "Describe your project"), desc),
    notice,
    h("label", { class: "field" }, h("span", {}, "AWS region"), region),
    h("div", { class: "row end" }, cancel, go),
    progress,
    h("p", { class: "muted small" }, "Your link and description go to the AI planner on Amazon Bedrock. The finished plan waits on our server for up to 24 hours so this panel can pick it up, then it's deleted. Nothing else is stored unless you choose Save later."),
  );
}

function titleFrom(repoUrl, description) {
  if (repoUrl) return repoUrl.replace(/\/$/, "").split("/").pop().slice(0, 80);
  return (description.split(/[.\n]/)[0] || "My project").slice(0, 60);
}
