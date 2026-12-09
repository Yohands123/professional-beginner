// Connect account: a READ-ONLY role in the user's AWS account. No keys, ever.
import { h, button, busy, errorLine } from "../../lib/dom.js";

const TEMPLATE = "sidepanel/connect-readonly-role.yaml"; // packaged copy of /onboarding/connect-readonly-role.yaml (kept identical)
const CFN = "https://console.aws.amazon.com/cloudformation/home#/stacks/create";

export async function render(root, state, send) {
  root.append(h("h1", {}, "Connect AWS (read-only)"));
  let info;
  try {
    info = await send("api.call", { method: "GET", path: "/connect" });
  } catch (e) {
    errorLine(root, e);
    return;
  }
  if (info.connected) {
    root.append(
      h("p", {}, `Connected to account …${info.account_hint || ""}. I can look at settings, never change them.`),
      h("div", { class: "row" }, button("Start a project", () => state.go("new"), "primary")),
    );
  }

  const copyRow = (labelText, value) => {
    const b = button("Copy", async () => {
      await navigator.clipboard.writeText(value);
      b.textContent = "Copied";
    });
    return h("div", {}, h("div", { class: "small muted" }, labelText), h("div", { class: "row" }, h("span", { class: "code" }, value), b));
  };

  const download = button("Download template", () => {
    const a = h("a", { href: chrome.runtime.getURL(TEMPLATE), download: "connect-readonly-role.yaml" });
    a.click();
  });
  const arn = h("input", { type: "text", placeholder: "arn:aws:iam::123456789012:role/ProfessionalBeginnerReadOnly", spellcheck: "false", autocomplete: "off" });
  const connectBtn = button("Connect", () => busy(connectBtn, root, async () => {
    const value = arn.value.trim(); // our own form: the user pastes a role ARN (not a secret)
    if (!/^arn:aws:iam::\d{12}:role\/ProfessionalBeginnerReadOnly/.test(value)) {
      throw new Error("Paste the RoleArn from the stack's Outputs tab.");
    }
    const r = await send("api.call", { method: "POST", path: "/connect", body: { role_arn: value } });
    root.querySelector(".err")?.remove();
    root.append(h("p", { class: "rec" }, `Connected to account …${r.account_hint}. I can only look, never change.`));
    setTimeout(() => state.go("new"), 900);
  }), "primary");

  root.append(
    h("p", {}, "So I can check each step, you create a role in your account that can only LOOK at settings. It can't create, change or delete anything, can't read your data or secrets, and you can delete it anytime."),
    h("ol", { class: "how" },
      h("li", {}, "Download the template.", h("div", { class: "row" }, download)),
      h("li", {}, "Open CloudFormation → Create stack → Upload a template file → pick the file.",
        h("div", { class: "row" }, button("Open CloudFormation", () => chrome.tabs.create({ url: CFN })))),
      h("li", {}, "Paste these two values when asked:",
        copyRow("TrustedAccountId", info.trusted_account_id),
        copyRow("ExternalId (protects you; unique to you)", info.external_id)),
      h("li", {}, "Tick the IAM acknowledgement, create the stack, then copy RoleArn from the Outputs tab:",
        h("label", { class: "field" }, arn), h("div", { class: "row" }, connectBtn))),
    h("p", { class: "muted small" }, "I never ask for AWS keys. If anything ever does, don't paste them."),
    h("div", { class: "row" }, button("Skip for now", () => state.go("new"), "link")),
  );
}
