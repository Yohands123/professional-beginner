import { button, busy, h } from "../../lib/dom.js";
import { WE_COLLECT, WE_NEVER_COLLECT } from "./firstrun.js";

const ROLE_NOTICE = "Delete the ProfessionalBeginnerReadOnly stack in your AWS account to disconnect the role.";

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

  const confirm = h("section", { class: "card", hidden: true, "aria-label": "Confirm deletion" });
  const deleteButton = button("Delete all my data", () => {
    confirm.hidden = false;
    confirmDelete.focus();
  }, "warn");

  function showSignIn(auth, accountNotice = null) {
    state.set({ auth, me: null, guide: null, plan: null, draft: null, answers: {}, accountNotice });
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
    let dataDeleted = false;
    try {
      const result = await send("api.call", { method: "DELETE", path: "/me" });
      dataDeleted = true;
      const deleted = result?.account_deleted
        ? "Your sign-in account, profile, and saved projects were deleted."
        : "Your profile and saved projects were deleted.";
      const notice = `${deleted} ${ROLE_NOTICE}`;
      confirm.replaceChildren(h("p", { role: "status" }, notice));
      const auth = await send("auth.state");
      showSignIn(auth.signedIn ? await send("auth.signOut") : auth, notice);
    } finally {
      cancel.disabled = false;
      signOutButton.disabled = false;
      deleteButton.disabled = dataDeleted;
    }
  }), "warn");
  confirm.append(
    h("p", {}, "Delete your sign-in account, profile, and saved projects? You’ll be signed out."),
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
