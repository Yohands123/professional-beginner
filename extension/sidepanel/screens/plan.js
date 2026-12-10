// Plan: Needed / Recommended cards with why, pillar and cost. The user has the final say:
// Change, Remove (warn once, then accept), Add anyway. Save only if the user agrees.
import { h, button, busy, money, errorLine } from "../../lib/dom.js";

const PILLARS = {
  security: "Security", reliability: "Reliability", performance: "Performance",
  cost: "Cost", operational: "Operations", sustainability: "Sustainability",
};
const PARAM_OK = /^[A-Za-z0-9._\-]{1,63}$/;

export function render(root, state, send) {
  if (!state.plan) return state.go("new");
  // Working copy: edits stay local until Start.
  const plan = JSON.parse(JSON.stringify(state.plan));
  const removed = new Set();
  const warned = new Set();
  let edited = false;
  let save = false;
  const explains = {};

  const draw = () => {
    root.replaceChildren();
    const kept = plan.services.filter((s) => !removed.has(s.id));
    const total = kept.reduce((a, s) => a + (Number(s.est_monthly_usd) || 0), 0);

    root.append(
      h("h1", {}, "Your plan"),
      h("p", {}, plan.app_summary || ""),
      h("div", { class: "meta" },
        h("span", {}, `~${money(total)}/month (estimate)`),
        h("span", {}, `~${plan.est_minutes || 5 * kept.length} min`),
        h("span", {}, `${kept.length} step${kept.length === 1 ? "" : "s"}`)),
      plan.confidence < 0.6 ? h("p", { class: "notice" }, "I'm not fully sure about your app, so check the plan. Answering the questions helps.") : null,
      state.redacted?.length ? h("p", { class: "notice" }, `Removed before sending: ${state.redacted.join(", ")}.`) : null,
    );

    for (const s of plan.services) root.append(card(s));

    if (plan.left_out?.length) {
      root.append(h("h2", {}, "Left out on purpose"));
      for (const x of plan.left_out) {
        const id = "custom-" + x.title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 30);
        const added = plan.services.some((s) => s.id === id);
        const usd = Number.isFinite(x.est_monthly_usd) ? x.est_monthly_usd : null;
        const cost = [usd !== null ? `~${money(usd)}/month` : "", x.cost_note || ""].filter(Boolean).join(" · ");
        root.append(h("div", { class: "card recommended" },
          h("h3", {}, x.title), h("p", { class: "small muted" }, x.why),
          cost ? h("p", { class: "small" }, cost) : null,
          added ? h("p", { class: "small rec" }, "Added. No spotlight or automatic check for this one: you'll tick it off yourself.")
            : button("Add anyway", () => {
            plan.services.splice(Math.max(0, plan.services.length - 1), 0, {
              id, title: x.title, status: "recommended", why: `You added this. ${x.why}`.slice(0, 200), pillar: "operational",
              est_monthly_usd: usd ?? 0, params: {}, guided: false, custom_steps: [],
            });
            edited = true;
            draw();
          })));
      }
    }

    const whole = button("Explain the whole plan", () => busy(whole, root, async () => {
      const r = await send("api.call", {
        method: "POST", path: "/explain",
        body: { service_id: "plan", depth: "deep", topic: `${plan.app_summary} Steps: ${kept.map((s) => s.title).join(", ")}` },
      });
      explains.__plan = r.text;
      draw();
    }));
    root.append(h("div", { class: "row" }, whole));
    if (explains.__plan) root.append(h("div", { class: "explain" }, explains.__plan));

    // Save prompt: say exactly what is stored.
    root.append(
      h("h2", {}, "Save this project?"),
      h("p", { class: "small" }, "If you save, I store: this plan, your multiple-choice answers and which steps you've finished. Never keys, passwords, your code or anything from your AWS account. Delete it anytime in Projects."),
      h("label", { class: "option" }, h("input", { type: "radio", name: "save", checked: save, onchange: () => { save = true; } }), h("span", {}, "Save my progress")),
      h("label", { class: "option" }, h("input", { type: "radio", name: "save", checked: !save, onchange: () => { save = false; } }), h("span", {}, "Don't save (gone when you close the browser)")),
    );

    const start = button("Start guided setup", () => busy(start, root, async () => {
      if (!kept.length) throw new Error("Keep at least one step.");
      const finalPlan = { ...plan, services: kept.map((s, i) => ({ ...s, order: i + 1 })), questions: [] };
      if (edited || removed.size) {
        send("telemetry.track", { event: { type: "plan_edited", plan_services: plan.services.map((s) => s.id), final_services: finalPlan.services.map((s) => s.id) } }).catch(() => {});
      }
      const d = state.draft || {};
      await send("guide.start", { plan: finalPlan, answers: state.answers || {}, region: d.region || "ca-central-1", title: d.title, save });
      state.go("guide");
    }), "primary");
    root.append(h("div", { class: "row end" }, start));
  };

  function card(s) {
    const isRemoved = removed.has(s.id);
    const el = h("div", { class: `card ${s.status}${isRemoved ? " removed" : ""}` },
      h("h3", {}, h("span", { class: `badge ${s.status}` }, s.status === "needed" ? "NEEDED" : "RECOMMENDED"), s.title),
      h("p", { class: "small" }, s.why),
      h("div", { class: "meta" },
        h("span", {}, PILLARS[s.pillar] || s.pillar),
        h("span", {}, `~${money(s.est_monthly_usd)}/mo`),
        h("span", {}, s.guided ? "Guided on the console" : "Manual steps")));

    if (explains[s.id]) el.append(h("div", { class: "explain" }, explains[s.id]));

    if (warned.has(s.id) && !isRemoved) {
      el.append(h("div", { class: "warnbox" },
        `This is needed: ${s.why} Without it your app may not work.${s.est_monthly_usd ? ` It would save ~${money(s.est_monthly_usd)}/month.` : ""}`,
        h("div", { class: "row" },
          button("Remove anyway", () => { removed.add(s.id); warned.delete(s.id); edited = true; draw(); }, "warn"),
          button("Keep it", () => { warned.delete(s.id); draw(); }))));
      return el;
    }

    const row = h("div", { class: "row" });
    const ex = button("Explain", () => busy(ex, el, async () => {
      const r = await send("api.call", { method: "POST", path: "/explain", body: { service_id: s.id, topic: s.why, depth: "short" } });
      explains[s.id] = r.text;
      draw();
    }));
    row.append(ex);
    const keys = Object.keys(s.params || {}).filter((k) => typeof s.params[k] === "string" && PARAM_OK.test(s.params[k]));
    if (keys.length && !isRemoved) row.append(button("Change", () => { el.replaceWith(editor(s, keys)); }));
    if (isRemoved) row.append(button("Add back", () => { removed.delete(s.id); draw(); }));
    else row.append(button("Remove", () => {
      if (s.status === "needed") warned.add(s.id); // warn once (risk + cost), then accept
      else { removed.add(s.id); edited = true; }
      draw();
    }));
    el.append(row);
    return el;
  }

  function editor(s, keys) {
    const inputs = keys.map((k) => [k, h("input", { type: "text", value: String(s.params[k]), spellcheck: "false" })]);
    const box = h("div", { class: `card ${s.status}` }, h("h3", {}, `Change ${s.title}`),
      inputs.map(([k, inp]) => h("label", { class: "field" }, h("span", {}, k.replace(/_/g, " ")), inp)));
    const saveBtn = button("Done", () => {
      for (const [k, inp] of inputs) {
        const v = inp.value.trim();
        if (!PARAM_OK.test(v)) return errorLine(box, `${k.replace(/_/g, " ")}: letters, numbers, dot, dash or underscore only.`);
        s.params[k] = v;
      }
      edited = true;
      draw();
    }, "primary");
    box.append(h("div", { class: "row" }, saveBtn, button("Cancel", draw)));
    return box;
  }

  draw();
}
