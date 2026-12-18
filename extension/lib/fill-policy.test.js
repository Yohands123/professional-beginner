// Plain Node tests for the autofill security policy. Run: node extension/lib/fill-policy.test.js
// Every "never" rule in CLAUDE_TASKS.md -> Task C4 has at least one test proving it's blocked.
"use strict";
const assert = require("assert");
const P = require("./fill-policy.js");

let passed = 0;
const failures = [];
function test(name, fn) {
  try {
    fn();
    passed++;
  } catch (e) {
    failures.push(`${name}: ${e.message}`);
  }
}
const entry = (label, kind, value, context) => ({ field: { label: [label] }, kind, value, ...(context ? { context } : {}) });
const blocked = (r, code) => {
  assert.strictEqual(r.ok, false, "expected blocked");
  if (code) assert.strictEqual(r.code, code);
  assert.ok(r.reason.length > 0 && r.reason.length < 140, "one calm line");
};
const allowed = (r) => assert.strictEqual(r.ok, true, r.reason);
// Built from parts so no secret-looking string sits in the repo.
const fakeAwsKey = "AKIA" + "ABCDEFGHIJKLMNOP";
const fakeGh = "ghp_" + "a".repeat(36);
const fakeSk = "sk-" + "b".repeat(24);

// ---------------- allowed ----------------
test("names, descriptions, tags", () => {
  allowed(P.checkEntry(entry("Security group name", "text", "web-sg")));
  allowed(P.checkEntry(entry("Description", "text", "Web traffic for web-sg")));
  allowed(P.checkEntry(entry("Name", "text", "web-server")));
});
test("instance size and engine", () => {
  allowed(P.checkEntry(entry("Instance type", "select", "t3.micro")));
  allowed(P.checkEntry(entry("Engine type", "radio", "PostgreSQL")));
  allowed(P.checkEntry(entry("Templates", "radio", "Free tier")));
});
test("safe toggles in the safe direction", () => {
  allowed(P.checkEntry(entry("Public access", "radio", "No")));
  allowed(P.checkEntry(entry("Block all public access", "checkbox", "on")));
  allowed(P.checkEntry(entry("NAT gateways ($)", "radio", "None")));
  allowed(P.checkEntry(entry("Manage master credentials in AWS Secrets Manager", "checkbox", "on")));
  allowed(P.checkEntry(entry("Enable encryption", "checkbox", "on")));
  allowed(P.checkEntry(entry("Source", "select", "My IP", { port: 22 })));
});
test("web ports may be open to the internet", () => {
  allowed(P.checkEntry(entry("Source", "select", "Anywhere-IPv4", { port: 443 })));
});
test("a password checkbox is not mistaken for the Secrets Manager switch", () => {
  allowed(P.checkElement({ tag: "INPUT", type: "checkbox", labelText: "Manage master credentials in AWS Secrets Manager" }, "checkbox"));
});

// ---------------- never: secrets ----------------
test("never: password fields (by type)", () => {
  blocked(P.checkElement({ tag: "INPUT", type: "password", labelText: "Name" }, "text"), "secret");
});
test("never: password fields (by autocomplete)", () => {
  blocked(P.checkElement({ tag: "INPUT", type: "text", autocomplete: "new-password", labelText: "Name" }, "text"), "secret");
});
test("never: password, secret, key, token, connection-string labels", () => {
  for (const label of ["Master password", "Confirm master password", "Client secret", "API key", "Access key ID",
    "Secret access key", "Private key", "Session token", "Connection string", "Passphrase"]) {
    blocked(P.checkEntry(entry(label, "text", "anything")), "secret");
    blocked(P.checkElement({ tag: "INPUT", type: "text", labelText: label }, "text"), "secret");
  }
});
test("never: secret-looking element attributes", () => {
  blocked(P.checkElement({ tag: "INPUT", type: "text", name: "masterUserPassword", labelText: "Value" }, "text"), "secret");
  blocked(P.checkElement({ tag: "INPUT", type: "text", id: "api_token", labelText: "Value" }, "text"), "secret");
});
test("never: secret-looking values, whatever the label", () => {
  for (const v of [fakeAwsKey, fakeGh, fakeSk, "postgres://admin:" + "hunter2" + "@db.example.com/app",
    "-----BEGIN RSA " + "PRIVATE KEY-----", "a".repeat(20) + "B/".repeat(10)]) {
    blocked(P.checkEntry(entry("Name", "text", v)), "secret");
  }
});

// ---------------- never: weakening security ----------------
test("never: SSH open to 0.0.0.0/0 or ::/0", () => {
  blocked(P.checkEntry(entry("Source", "text", "0.0.0.0/0", { port: 22 })), "world");
  blocked(P.checkEntry(entry("Source", "text", "::/0", { port: 22 })), "world");
  blocked(P.checkEntry(entry("Source", "select", "Anywhere-IPv4", { port: 22 })), "world");
});
test("never: RDP open to the internet", () => {
  blocked(P.checkEntry(entry("Source", "select", "Anywhere", { port: 3389 })), "world");
});
test("never: world source without a known web port", () => {
  blocked(P.checkEntry(entry("Source", "text", "0.0.0.0/0")), "world");
  blocked(P.checkEntry(entry("CIDR block", "text", "0.0.0.0/0", { port: 5432 })), "world");
});
test("never: Public access -> Yes", () => {
  blocked(P.checkEntry(entry("Public access", "radio", "Yes")), "public");
  blocked(P.checkEntry(entry("Publicly accessible", "toggle", "on")), "public");
  blocked(P.checkEntry(entry("Auto-assign public IP", "select", "Enable")), "public");
});
test("never: turning off Block Public Access", () => {
  blocked(P.checkEntry(entry("Block all public access", "checkbox", "off")), "bpa");
  blocked(P.checkEntry(entry("Block public access to buckets", "toggle", "false")), "bpa");
});
test("never: disabling encryption", () => {
  blocked(P.checkEntry(entry("Enable encryption", "checkbox", "off")), "encryption");
  blocked(P.checkEntry(entry("Encryption", "select", "Disable")), "encryption");
});
test("never: * IAM policies", () => {
  blocked(P.checkEntry(entry("Policy", "textarea", '{"Effect":"Allow","Action":"*","Resource":"*"}')), "iam");
  blocked(P.checkEntry(entry("Actions", "text", "*:*")), "iam");
  blocked(P.checkEntry(entry("Resource", "text", "*")), "iam");
});
test("never: opening all ports", () => {
  blocked(P.checkEntry(entry("Type", "select", "All traffic")), "ports");
  blocked(P.checkEntry(entry("Port range", "text", "0-65535")), "ports");
  blocked(P.checkEntry(entry("Type", "select", "All TCP")), "ports");
});
test("never: switches not on the safe list", () => {
  blocked(P.checkEntry(entry("Enable deletion protection", "checkbox", "off")), "toggle");
  blocked(P.checkEntry(entry("NAT gateways", "radio", "In 1 AZ")), "toggle");
  blocked(P.checkEntry(entry("Manage master credentials in AWS Secrets Manager", "checkbox", "off")), "toggle");
});

// ---------------- never: pages ----------------
test("never: IAM users, access keys, root/MFA settings", () => {
  blocked(P.checkPage("https://us-east-1.console.aws.amazon.com/iam/home#/users/create"), "page");
  blocked(P.checkPage("https://console.aws.amazon.com/iam/home#/security_credentials"), "page");
  blocked(P.checkPage("https://us-east-1.console.aws.amazon.com/iamv2/home#/users"), "page");
});
test("never: billing, payment and account pages", () => {
  blocked(P.checkPage("https://us-east-1.console.aws.amazon.com/billing/home#/paymentmethods"), "page");
  blocked(P.checkPage("https://console.aws.amazon.com/billing/home#/account"), "page");
  blocked(P.checkPage("https://us-east-1.console.aws.amazon.com/costmanagement/home#/account"), "page");
});
test("allowed pages: the guided services and budgets", () => {
  allowed(P.checkPage("https://ca-central-1.console.aws.amazon.com/ec2/home?region=ca-central-1#CreateSecurityGroup:"));
  allowed(P.checkPage("https://us-east-1.console.aws.amazon.com/costmanagement/home#/budgets/create"));
});

// ---------------- never: final / destructive buttons ----------------
test("never: Create, Launch, Submit, Delete, Terminate, Purchase", () => {
  for (const t of ["Create security group", "Launch instance", "Submit", "Delete", "Terminate instance",
    "Purchase", "Create database", "Create bucket", "  create VPC "]) {
    blocked(P.checkClick(t), "click");
  }
  allowed(P.checkClick("VPC and more"));
  allowed(P.checkClick("t3.micro"));
});

// ---------------- never: fields outside the catalog ----------------
test("never: fields that aren't in the catalog's fill list", () => {
  const catalogFill = [{ field: { label: ["Security group name"] }, kind: "text", value: "{name}" }];
  assert.strictEqual(P.inCatalog(entry("Security group name", "text", "x"), catalogFill), true);
  assert.strictEqual(P.inCatalog(entry("Inbound rules", "text", "x"), catalogFill), false);
  assert.strictEqual(P.inCatalog(entry("Security group name", "select", "x"), catalogFill), false);
});
test("never: unknown field kinds (file uploads, hidden fields)", () => {
  blocked(P.checkEntry(entry("Upload", "file", "x")), "kind");
  blocked(P.checkElement({ tag: "INPUT", type: "hidden", labelText: "Name" }, "text"));
  blocked(P.checkElement({ tag: "BUTTON", type: "submit", labelText: "Name" }, "text"), "kind");
});
test("never: odd values (newlines, overlong)", () => {
  blocked(P.checkEntry(entry("Name", "text", "a\nb")), "value");
  blocked(P.checkEntry(entry("Name", "text", "x".repeat(200))), "value");
});

// ---------------- resolve(): catalog templates + plan params ----------------
test("resolve fills params and re-checks the result", () => {
  const out = P.resolve([
    { field: { label: ["Security group name"] }, kind: "text", value: "{name}" },
    { field: { label: ["Public access"] }, kind: "radio", value: "{public}" },
  ], { name: "web-sg", public: "Yes" });
  assert.strictEqual(out[0].ok, true);
  assert.strictEqual(out[0].display, "Security group name → web-sg");
  assert.strictEqual(out[1].ok, false); // a plan param can't sneak an unsafe value in
});
test("resolve: a model-chosen name can't smuggle a world CIDR or a key", () => {
  const tpl = [{ field: { label: ["Name"] }, kind: "text", value: "{name}" }];
  assert.strictEqual(P.resolve(tpl, { name: "0.0.0.0/0" })[0].ok, false);
  assert.strictEqual(P.resolve(tpl, { name: fakeAwsKey })[0].ok, false);
  assert.strictEqual(P.resolve(tpl, {})[0].ok, false); // empty value
});

// ---------------- the real catalog (exported by the backend) ----------------
test("every catalog fill entry passes the policy", () => {
  const fs = require("fs");
  const path = require("path");
  const src = fs.readFileSync(path.join(__dirname, "../../backend/lambdas/pb/catalog.py"), "utf8");
  const fills = [...src.matchAll(/\{"field": \{"label": (\[[^\]]*\])\}, "kind": "(\w+)", "value": "([^"]*)"\}/g)];
  assert.ok(fills.length >= 10, `found ${fills.length} fill entries`);
  for (const [, labels, kind, value] of fills) {
    if (labels === "[...]") continue; // the docstring example
    const v = value.replace(/\{(\w+)\}/g, "x");
    const r = P.checkEntry({ field: { label: JSON.parse(labels) }, kind, value: v });
    assert.strictEqual(r.ok, true, `${labels} ${kind} ${value}: ${r.reason}`);
  }
});

test("preview uses the catalog's readable name when the console label is cryptic", () => {
  const [e] = P.resolve([{ field: { label: ["than…"] }, kind: "text", value: "80", name: "Threshold (%)" }], {});
  assert.strictEqual(e.display, "Threshold (%) → 80");
  assert.deepStrictEqual(e.field.label, ["than…"]); // matching still uses the real label
  const [plain] = P.resolve([{ field: { label: ["Bucket name"] }, kind: "text", value: "b" }], {});
  assert.strictEqual(plain.display, "Bucket name → b");
});

console.log(`${passed} passed, ${failures.length} failed`);
if (failures.length) {
  for (const f of failures) console.log("FAIL " + f);
  process.exit(1);
}
