import { button, busy, h } from "../../lib/dom.js";

export function render(root, state, send) {
  async function signIn(clicked, signUp) {
    actions.disabled = true;
    try {
      await busy(clicked, root, async () => {
        const auth = await send("auth.signIn", { signUp });
        if (!auth?.signedIn) throw new Error("Sign-in didn’t finish. Try again.");
        if (!root.isConnected) return;
        const prefs = await send("prefs.get");
        const me = prefs.firstRunDone ? await send("api.call", { method: "GET", path: "/me" }) : null;
        const next = !prefs.firstRunDone ? "firstrun" : me.connected ? "new" : "connect";
        if (root.isConnected) {
          state.set({ auth, prefs, me, accountNotice: null });
          state.go(next);
        }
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
    h("p", { class: "muted" }, "This browser keeps your sign-in session. Plans and progress are saved only when you choose Save."),
    actions,
  );
}
