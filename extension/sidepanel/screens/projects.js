import { button, busy, h } from "../../lib/dom.js";

const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
const PROJECT_ID = /^[a-f0-9-]{36}$/;

export function render(root, state, send) {
  const list = h("div", {});
  root.append(h("h1", {}, "Saved projects"), list);

  const emptyList = () => list.replaceChildren(h("p", { class: "muted" }, "No saved projects yet."));

  function projectCard(entry) {
    const projectId = entry.id;
    const path = `/projects/${projectId}`;
    const date = new Date(entry.updated_at || "");
    const updated = Number.isFinite(date.getTime()) ? dateFormat.format(date) : "Unknown";
    const confirmation = h("div", { hidden: true });
    const openButton = button("Continue", () => busy(openButton, card, async () => {
      removeButton.disabled = true;
      try {
        const { project } = await send("api.call", { method: "GET", path });
        const services = project?.plan?.services;
        if (!Array.isArray(services) || !services.length) throw new Error("This project has no saved plan.");
        const completed = Array.isArray(project.completed) ? project.completed : [];
        const saved = {
          projectId, completed, save: true, plan: project.plan, title: project.title,
          region: project.region, answers: project.answers || {},
        };
        if (services.every((service) => completed.includes(service.id))) {
          state.go("finish", { savedProject: { ...saved, finished: true } });
        } else {
          const guide = await send("guide.start", saved);
          state.set({ guide });
          state.go(guide.finished ? "finish" : "guide");
        }
      } finally {
        removeButton.disabled = false;
      }
    }), "primary");
    const removeButton = button("Delete", () => {
      confirmation.hidden = false;
      openButton.disabled = true;
      removeButton.disabled = true;
      confirmButton.focus();
    }, "warn");
    const cancelButton = button("Cancel", () => {
      confirmation.hidden = true;
      openButton.disabled = false;
      removeButton.disabled = false;
      removeButton.focus();
    });
    const confirmButton = button("Delete project", () => busy(confirmButton, card, async () => {
      cancelButton.disabled = true;
      try {
        const current = await send("guide.state");
        if (current?.projectId === projectId && current.save) {
          await send("guide.save", { save: false });
        }
        await send("api.call", { method: "DELETE", path });
        card.remove();
        if (list.childElementCount === 0) emptyList();
      } finally {
        cancelButton.disabled = false;
      }
    }), "warn");
    confirmation.append(
      h("p", {}, "Delete this saved project?"),
      h("div", { class: "row" }, cancelButton, confirmButton),
    );
    const card = h("article", { class: "card" },
      h("h2", {}, entry.title || "Untitled project"),
      h("p", {}, `${entry.done ?? 0}/${entry.total ?? 0} completed`),
      h("p", { class: "muted" }, `Updated ${updated}`),
      h("div", { class: "row" }, openButton, removeButton),
      confirmation,
    );
    return card;
  }

  async function load() {
    list.replaceChildren(h("p", { role: "status" }, "Loading saved projects…"));
    try {
      const { projects } = await send("api.call", { method: "GET", path: "/projects" });
      const entries = Array.isArray(projects) ? projects.filter((entry) => PROJECT_ID.test(entry?.id)) : [];
      entries.sort((a, b) => String(b.updated_at || "").localeCompare(String(a.updated_at || "")));
      if (entries.length) list.replaceChildren(...entries.map(projectCard));
      else emptyList();
    } catch (error) {
      list.replaceChildren(h("p", { class: "err", role: "alert" }, error.message), button("Try again", load));
    }
  }
  void load();
}
