import { button, busy, h } from "../../lib/dom.js";

const dollars = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const PROJECT_ID = /^[a-f0-9-]{36}$/;

export function render(root, state, send) {
  const savedProject = state.extra?.savedProject;
  const guide = savedProject || state.guide;
  const services = guide?.plan?.services;
  if (!Array.isArray(services)) {
    root.append(h("h1", {}, "Guide summary"), h("p", {}, "There’s no completed guide to show."));
    return;
  }

  const completed = new Set(guide.completed || []);
  const unverified = new Set(guide.unverified || []);
  const built = services.filter((service) => completed.has(service.id));
  const estimate = built.reduce((sum, service) => {
    const cost = Number(service.est_monthly_usd);
    return sum + (Number.isFinite(cost) && cost > 0 ? cost : 0);
  }, 0);
  const catalog = state.catalog || state.me?.catalog || {};

  let savedOnDevice = guide.save === true;
  const confirmation = h("div", { hidden: true });
  const yes = button("Yes", () => choose(yes, true), "primary");
  const discard = button("Delete", () => {
    if (savedOnDevice) {
      confirmation.hidden = false;
      discard.disabled = true;
      yes.disabled = true;
      confirmDelete.focus();
    } else {
      void choose(discard, false);
    }
  }, "warn");
  const cancel = button("Cancel", () => {
    confirmation.hidden = true;
    discard.disabled = false;
    yes.disabled = false;
    discard.focus();
  });
  const confirmDelete = button("Delete project", () => choose(confirmDelete, false), "warn");
  confirmation.append(
    h("p", {}, "Delete this saved plan and its progress?"),
    h("div", { class: "row" }, cancel, confirmDelete),
  );

  async function choose(control, keep) {
    const pending = confirmation.hidden ? [yes, discard] : [cancel, confirmDelete];
    for (const option of pending) option.disabled = true;
    try {
      await busy(control, root, async () => {
        if (savedProject) {
          if (!keep) {
            if (!PROJECT_ID.test(guide.projectId || "")) throw new Error("Invalid saved project ID.");
            const current = await send("guide.state");
            if (current?.projectId === guide.projectId && current.save) {
              await send("guide.save", { save: false });
            }
            await send("api.call", { method: "DELETE", path: `/projects/${guide.projectId}` });
          }
        } else {
          const current = await send("guide.state");
          if (!current || current.sessionId !== guide.sessionId) throw new Error("This guide is no longer active.");
          const result = await send("guide.save", { save: keep });
          if (keep && !result?.remoteSaved) {
            savedOnDevice = result?.local === true;
            throw new Error(savedOnDevice
              ? "Saved in this browser. Online save failed. Try again."
              : "Saving failed. Try again.");
          }
          if (!keep && PROJECT_ID.test(current.projectId || "")) {
            await send("api.call", { method: "DELETE", path: `/projects/${current.projectId}` });
          }
          await send("guide.stop");
          state.set({ guide: null });
        }
        state.go("projects");
      });
    } finally {
      for (const option of pending) option.disabled = false;
    }
  }

  root.append(
    h("h1", {}, "Guide finished"),
    h("section", { class: "card" },
      h("h2", {}, "What you built"),
      built.length
        ? h("ul", { class: "list" }, built.map((service) =>
          h("li", {}, service.title || service.id, unverified.has(service.id) ? " (unverified)" : "")))
        : h("p", {}, "No services were marked complete."),
      h("p", {}, "Estimated monthly cost ", h("strong", {}, dollars.format(estimate))),
    ),
    h("section", { class: "card" },
      h("h2", {}, "Shared responsibility"),
      h("p", { class: "resp" }, h("strong", {}, "AWS handles "), "the underlying cloud infrastructure."),
      h("p", { class: "resp" }, h("strong", {}, "You handle "), "your app, access, and configuration."),
      ...built.filter((service) => Object.hasOwn(catalog, service.id)).map((service) => {
        const entry = catalog[service.id];
        return h("p", { class: "resp" }, h("strong", {}, service.title || service.id), h("br"),
          `AWS handles ${entry.aws_handles}. You handle ${entry.you_handle}.`);
      }),
    ),
    h("section", { class: "card" },
      h("h2", {}, "Next steps"),
      h("ul", { class: "list" },
        h("li", {}, "Check your AWS budget and review access to the resources you created."),
        services.length > built.length && h("li", {}, "Review any skipped or unfinished services before going live."),
      ),
    ),
    h("section", { class: "card" },
      h("h2", {}, "Keep this project saved?"),
      h("p", { class: "muted" }, "Saving keeps your plan, selected answers, and completed steps."),
      h("div", { class: "row" }, yes, discard),
      confirmation,
    ),
  );
}
