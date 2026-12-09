// First run: experience level + usage-data opt-in (OFF by default).
import { h, button, busy } from "../../lib/dom.js";

export const WE_COLLECT = [
  "Which services were recommended, and which you kept",
  "Which steps passed, were skipped or kept anyway",
  "Your multiple-choice answers (never typed text)",
  "Beginner/Pro mode, AWS region, app type tags (e.g. flask, postgres)",
  "A random ID for this browser, and a new random ID for each session",
];
export const WE_NEVER_COLLECT = [
  "Your name, email or AWS account ID",
  "Resource names, ARNs or IP addresses",
  "Your repo contents, descriptions or anything you type",
  "Anything about you as a person",
];

export function render(root, state, send) {
  let mode = state.prefs.mode || "beginner";
  let telemetry = false;

  const modeOpt = (value, title, text) =>
    h("label", { class: "option" },
      h("input", { type: "radio", name: "mode", value, checked: mode === value, onchange: () => { mode = value; } }),
      h("span", {}, h("strong", {}, title), h("br"), h("span", { class: "muted" }, text)));

  const go = button("Continue", () => busy(go, root, async () => {
    await send("prefs.set", { mode, telemetry, firstRunDone: true });
    state.go(state.me && state.me.connected ? "new" : "connect");
  }), "primary");

  root.append(
    h("h1", {}, "Welcome"),
    h("p", {}, "I'll walk you through setting up AWS for your app, one step at a time, right on the AWS console."),
    h("h2", {}, "How much AWS have you done?"),
    modeOpt("beginner", "New to AWS", "Plain words, a bit more why."),
    modeOpt("pro", "I know my way around", "Short, technical hints."),
    h("h2", {}, "Help improve recommendations?"),
    h("label", { class: "option" },
      h("input", { type: "checkbox", onchange: (e) => { telemetry = e.target.checked; } }),
      h("span", {}, "Share anonymous usage data. Off unless you turn it on; change it anytime in Settings.")),
    h("details", {},
      h("summary", { class: "small" }, "Exactly what's shared"),
      h("p", { class: "small" }, "We collect:"),
      h("ul", { class: "list" }, WE_COLLECT.map((t) => h("li", {}, t))),
      h("p", { class: "small" }, "We never collect:"),
      h("ul", { class: "list" }, WE_NEVER_COLLECT.map((t) => h("li", {}, t)))),
    h("div", { class: "row end" }, go),
  );
}
