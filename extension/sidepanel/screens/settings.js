import { button, busy, h } from "../../lib/dom.js";
import { WE_COLLECT, WE_NEVER_COLLECT } from "./firstrun.js";

const ROLE_NOTICE = "Delete the ProfessionalBeginnerReadOnly stack in your AWS account to disconnect the role.";
const USAGE_NOTICE = "Excluded from training now; removed from storage within a month.";

function usageDetails() {
  return h("div", {},
    h("h3", {}, "We collect"),
    h("ul", { class: "list" }, WE_COLLECT.map((item) => h("li", {}, item))),
    h("h3", {}, "We never collect"),
    h("ul", { class: "list" }, WE_NEVER_COLLECT.map((item) => h("li", {}, item))),
  );
}

export function render(root, state, send) {
  const prefs = state.prefs || {};
  const mode = prefs.mode === "pro" ? "pro" : "beginner";

  async function changePrefs(control, patch) {
    preferences.disabled = true;
    try {
      await busy(control, root, async () => {
        const next = await send("prefs.set", patch);
        if (root.isConnected) state.set({ prefs: next });
      });
    } finally {
      preferences.disabled = false;
    }
  }

  function modeButton(value, label) {
    const control = button(label, () => changePrefs(control, { mode: value }), mode === value ? "primary" : "");
    control.setAttribute("aria-pressed", String(mode === value));
    return control;
  }

  const telemetry = h("input", { type: "checkbox", checked: prefs.telemetry === true });
  telemetry.addEventListener("change", async () => {
    const selected = telemetry.checked;
    await changePrefs(telemetry, { telemetry: selected });
    if (telemetry.isConnected) telemetry.checked = prefs.telemetry === true;
  });

  const usageConfirmation = h("div", { hidden: true });
  const deleteUsage = button("Delete my usage data", () => {
    confirm.hidden = true;
    usageConfirmation.hidden = false;
    confirmUsage.focus();
  }, "warn");
  const cancelUsage = button("Cancel", () => {
    usageConfirmation.hidden = true;
    deleteUsage.focus();
  });
  const confirmUsage = button("Delete usage data", async () => {
    preferences.disabled = true;
    deleteButton.disabled = true;
    signOutButton.disabled = true;
    try {
      await busy(confirmUsage, root, async () => {
        const { deleted } = await send("telemetry.deleteMine");
        const usageNotice = deleted ? USAGE_NOTICE : "This browser has no usage-data ID to submit.";
        if (root.isConnected) state.set({ prefs: { ...prefs, telemetry: false }, usageNotice });
      });
    } finally {
      preferences.disabled = false;
      deleteButton.disabled = false;
      signOutButton.disabled = false;
    }
  }, "warn");
  usageConfirmation.append(
    h("p", {}, "Delete the anonymous usage data associated with this browser and turn sharing off?"),
    h("div", { class: "row" }, cancelUsage, confirmUsage),
  );

  const confirm = h("section", { class: "card", hidden: true, "aria-label": "Confirm deletion" });
  const deleteButton = button("Delete all my data", () => {
    usageConfirmation.hidden = true;
    confirm.hidden = false;
    confirmDelete.focus();
  }, "warn");

  function showSignIn(auth, accountNotice = null, usageDeletionPending = false) {
    state.set({
      auth, me: null, guide: null, plan: null, draft: null, answers: {},
      accountNotice, usageDeletionPending, usageNotice: null,
    });
    state.go("signin");
  }

  const signOutButton = button("Sign out", () => busy(signOutButton, root, async () => {
    showSignIn(await send("auth.signOut"));
  }));
  const cancel = button("Cancel", () => {
    confirm.hidden = true;
    deleteButton.focus();
  });
  const confirmDelete = button("Delete", () => busy(confirmDelete, root, async () => {
    cancel.disabled = true;
    signOutButton.disabled = true;
    deleteButton.disabled = true;
    preferences.disabled = true;
    let dataDeleted = false;
    try {
      const result = await send("api.call", { method: "DELETE", path: "/me" });
      dataDeleted = true;
      const deleted = result?.account_deleted
        ? "Your sign-in account, profile, and saved projects were deleted."
        : "Your profile and saved projects were deleted.";
      const usage = result?.usage_data;
      const notice = [deleted, usage?.deleted && USAGE_NOTICE, ROLE_NOTICE].filter(Boolean).join(" ");
      confirm.replaceChildren(h("p", { role: "status" }, notice));
      const auth = await send("auth.state");
      showSignIn(auth.signedIn ? await send("auth.signOut") : auth, notice, usage?.failed === true);
    } finally {
      cancel.disabled = false;
      signOutButton.disabled = false;
      deleteButton.disabled = dataDeleted;
      preferences.disabled = dataDeleted;
    }
  }), "warn");
  confirm.append(
    h("p", {}, "Delete your sign-in account, profile, saved projects, and usage data from this browser? You’ll be signed out."),
    h("div", { class: "row" }, cancel, confirmDelete),
  );
  const preferences = h("fieldset", { style: "border:0;padding:0;margin:0;min-width:0", "aria-label": "Preferences" },
    h("section", { class: "card" },
      h("h2", {}, "Explanation level"),
      h("div", { class: "row", role: "group", "aria-label": "Explanation level" },
        modeButton("beginner", "Beginner"), modeButton("pro", "Pro")),
    ),
    h("section", { class: "card" },
      h("h2", {}, "Usage data"),
      h("label", { class: "option" }, telemetry, "Share anonymous usage data"),
      usageDetails(),
      h("p", { class: "muted" }, "To delete earlier usage data, make the request before turning sharing off. Turning sharing off removes this browser’s usage-data ID."),
      h("div", { class: "row" }, deleteUsage),
      usageConfirmation,
      state.usageNotice && h("p", { role: "status" }, state.usageNotice),
    ),
  );
  root.append(
    h("h1", {}, "Settings"),
    preferences,
    h("section", { class: "card" },
      h("h2", {}, "Account"),
      prefs.refreshTokenStored && h("p", { class: "muted" },
        "Your sign-in refresh token is kept in this browser (chrome.storage.local) so you stay signed in for 30 days. Sign out deletes it."),
      h("div", { class: "row" }, signOutButton, deleteButton),
      confirm,
    ),
  );
}
