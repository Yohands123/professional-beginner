import { button, busy, h } from "../../lib/dom.js";

export function render(root, state, send) {
  async function signIn(clicked, signUp) {
    actions.disabled = true;
    try {
      await busy(clicked, root, async () => {
        const auth = await send("auth.signIn", { signUp });
        if (!auth?.signedIn) throw new Error("Sign-in didn’t finish. Try again.");
      });
    } finally {
      actions.disabled = false;
    }
  }

  const signInButton = button("Sign in", () => signIn(signInButton, false), "primary");
  const createButton = button("Create account", () => signIn(createButton, true));
  const actions = h("fieldset", { class: "row", style: "border:0;padding:0", "aria-label": "Account" },
    signInButton, createButton);
  root.append(
    h("h1", {}, "ProfessionalBeginner"),
    state.accountNotice && h("p", { role: "status" }, state.accountNotice),
  );
  if (state.usageDeletionPending) {
    const retry = button("Retry usage-data deletion", () => busy(retry, root, async () => {
      const { deleted } = await send("telemetry.deleteMine");
      const usageNotice = deleted
        ? "Excluded from training now; removed from storage within a month."
        : "This browser has no usage-data ID to submit.";
      state.set({
        accountNotice: `${state.accountNotice || ""} ${usageNotice}`.trim(),
        usageDeletionPending: false,
      });
    }), "warn");
    root.append(h("p", { role: "status" }, "Your usage-data deletion request failed."), retry);
  }
  root.append(
    h("p", { class: "muted" }, "This browser keeps your sign-in session. Plans and progress are saved only when you choose Save."),
    actions,
  );
}
