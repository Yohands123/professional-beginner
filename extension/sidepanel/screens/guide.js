// Guide: beaker, step list, current step, check results, "We saw: …" from CloudTrail.
import { h, button, busy } from "../../lib/dom.js";

export async function render(root, state, send) {
  const g = state.guide || (await send("guide.state").catch(() => null));
  if (!g) return state.go(state.plan ? "plan" : "new");
  if (g.finished) return state.go("finish");

  const services = g.plan.services;
  const svc = services[g.serviceIdx];
  const catalog = await state.catalogFor().catch(() => ({}));
  const entry = catalog[svc.id];
  const mode = state.prefs.mode || "beginner";
  const params = { ...(entry?.defaults || {}), ...(svc.params || {}) };
  const fill = (s) => String(s || "").replace(/\{(\w+)\}/g, (_, k) => (params[k] === undefined ? "" : String(params[k])));
  const v = g.verify?.[svc.id];

  // ---------- beaker + progress
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `${g.completed.length} of ${services.length} steps done`);
  const top = h("div", { class: "guide-top" }, svg,
    h("div", {},
      h("div", { class: "px" }, `Step ${g.serviceIdx + 1} of ${services.length}`),
      h("h1", {}, svc.title),
      h("p", { class: "small muted" }, svc.why || "")));
  root.append(top);
  import("./beaker.js")
    .then((m) => m.renderBeaker(svg, { total: services.length, done: g.completed.length, current: g.serviceIdx }))
    .catch(() => svg.remove());

  // ---------- current substep (catalog) or manual steps (custom)
  const box = h("div", { class: "card" });
  if (entry) {
    const subs = entry.substeps;
    const sub = subs[Math.min(g.substepIdx, subs.length - 1)];
    box.append(
      h("div", { class: "px" }, `${g.substepIdx + 1}/${subs.length}`),
      h("p", {}, fill(sub[mode] || sub.beginner)),
      h("p", { class: "resp" }, `AWS handles ${entry.aws_handles} · You handle ${entry.you_handle}`),
    );
  } else {
    box.append(
      h("p", {}, "No guided spotlight for this one. Follow these steps, then tell me you're done."),
      h("ol", { class: "how" }, (svc.custom_steps || []).map((t) => h("li", {}, t))),
    );
  }

  // ---------- check results + CloudTrail
  if (v) {
    const cls = (r) => (r.ok === true ? "ok" : r.ok === null ? "wait" : r.level === "advice" ? "bad" : "fail");
    box.append(h("ul", { class: "checks" }, v.results.map((r) =>
      h("li", { class: cls(r) }, r.detail, r.ok === false && r.fix ? h("span", { class: "fix" }, r.fix) : null))));
    if (v.seen?.length) {
      box.append(h("p", { class: "seen" }, "We saw: " + v.seen.slice(0, 3)
        .map((e) => `${e.event}${e.resources?.[0] ? ` (${e.resources[0]})` : ""}`).join(", ")));
    }
  }
  if (g.unverified?.includes(svc.id)) box.append(h("p", { class: "notice" }, "Not checked: your AWS account isn't connected."));

  // ---------- actions
  const explainBox = h("div");
  const done = button(entry ? "Done" : "I did it", () => busy(done, root, () => send("guide.done")), "primary");
  const ex = button("Explain more", () => busy(ex, root, async () => {
    const r = await send("guide.explain", { depth: mode === "pro" ? "short" : "deep" });
    explainBox.replaceChildren(h("div", { class: "explain" }, r.text));
  }));
  const skip = button("Skip", () => busy(skip, root, () => send("guide.skip")));
  const row = h("div", { class: "row" }, done);
  if (entry?.substeps[g.substepIdx]?.fill?.length) {
    const fillBtn = button("Fill it for me", () => busy(fillBtn, root, () => send("fill.preview")));
    row.append(fillBtn);
  }
  row.append(ex, skip);
  const bad = v?.results.find((r) => r.ok === false && r.level === "advice" && !g.keptAnyway.includes(r.name));
  if (bad) {
    const keep = button("Keep anyway", () => busy(keep, root, () => send("guide.keepAnyway", { check: bad.name })), "warn");
    row.append(keep);
  }
  box.append(row, explainBox);
  if (entry && g.substepIdx > 0) box.append(h("div", { class: "row" }, button("← Previous hint", () => send("guide.next", { dir: -1 }), "link")));
  root.append(box);
  if (entry) {
    root.append(h("div", { class: "row" }, button("Open the right page", () => send("overlay.openPage").catch(() => {}))));
  }

  // ---------- all steps
  root.append(h("h2", {}, "Steps"));
  root.append(h("ol", { class: "steps" }, services.map((s, i) => {
    const st = g.completed.includes(s.id) ? "done" : g.skipped.includes(s.id) ? "skip" : i === g.serviceIdx ? "cur" : "";
    const mark = st === "done" ? "✓" : st === "skip" ? "–" : i === g.serviceIdx ? "▶" : "·";
    return h("li", { class: st }, h("span", {}, mark),
      st || i === g.serviceIdx ? h("span", {}, s.title) : button(s.title, () => send("guide.goto", { serviceIdx: i }), "link"));
  })));

  // ---------- save + stop
  if (!g.save) {
    root.append(h("div", { class: "card recommended" },
      h("p", { class: "small" }, "Want to finish later? Saving stores this plan, your answers and which steps are done. Never keys, passwords, code or AWS data."),
      h("div", { class: "row" }, button("Save my progress", () => send("guide.save", { save: true })))));
  } else {
    root.append(h("p", { class: "small muted" }, "Progress saved. Delete it anytime in Projects."));
  }
  const stop = button("Stop guiding", () => busy(stop, root, async () => {
    await send("guide.stop");
    state.set({ guide: null });
    state.go("new");
  }), "link");
  root.append(h("div", { class: "row" }, stop));
}
