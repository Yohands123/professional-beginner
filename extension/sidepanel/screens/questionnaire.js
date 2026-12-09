// Questionnaire: one question per screen, recommended answer pre-selected, "Not sure" always there.
import { h, button, busy } from "../../lib/dom.js";

export function render(root, state, send) {
  const questions = (state.plan?.questions || []).slice(0, 6);
  if (!questions.length) return state.go("plan");
  const answers = { ...state.answers };
  let i = Math.min(state.extra?.index || 0, questions.length - 1);

  const draw = () => {
    root.replaceChildren();
    const q = questions[i];
    if (!(q.id in answers)) answers[q.id] = q.recommended;

    const opts = q.options.map((o) =>
      h("label", { class: "option" },
        h("input", {
          type: "radio", name: "answer", value: o.value, checked: answers[q.id] === o.value,
          onchange: () => { answers[q.id] = o.value; },
        }),
        h("span", {}, o.label, o.value === q.recommended ? h("span", { class: "rec" }, "  · recommended") : null)));

    const back = button("Back", () => { i -= 1; draw(); });
    back.disabled = i === 0;
    const last = i === questions.length - 1;
    const next = button(last ? "Update my plan" : "Next", () => busy(next, root, async () => {
      send("telemetry.track", { event: { type: "question_answered", question_id: q.id, answer_value: answers[q.id] } }).catch(() => {});
      if (!last) {
        i += 1;
        draw();
        return;
      }
      next.textContent = "Updating your plan…";
      const d = state.draft || {};
      const r = await send("api.call", {
        method: "POST", path: "/analyze", body: {
          repo_url: d.repo_url || undefined, description: d.description || "", region: d.region,
          answers, previous_summary: state.plan.app_summary,
        },
      });
      const plan = { ...r.plan, questions: [] }; // answered: don't ask again
      send("telemetry.track", { event: { type: "plan_shown", plan_services: plan.services.map((s) => s.id), app_tags: plan.app_tags || [], region: d.region } }).catch(() => {});
      state.set({ plan, answers });
      state.go("plan");
    }), "primary");

    root.append(
      h("div", { class: "px" }, `Question ${i + 1} of ${questions.length}`),
      h("div", { class: "progress", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(questions.length), "aria-valuenow": String(i + 1) },
        h("div", { style: `width:${Math.round(((i + 1) / questions.length) * 100)}%` })),
      h("h1", {}, q.text),
      q.why ? h("p", { class: "muted" }, q.why) : null,
      h("fieldset", { style: "border:0;padding:0;margin:0" }, h("legend", { class: "small muted" }, "Pick one"), opts),
      q.recommended_reason ? h("p", { class: "small rec" }, `Why I recommend it: ${q.recommended_reason}`) : null,
      q.changes?.length ? h("p", { class: "small muted" }, `This changes: ${q.changes.join(", ")}`) : null,
      h("div", { class: "row" }, back, next),
      h("div", { class: "row" }, button("Skip questions, use my picks", () => state.go("plan"), "link")),
    );
  };
  draw();
}
