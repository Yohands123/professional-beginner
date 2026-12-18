// "Fill it for me" security policy: the single source of truth.
//
// Loaded three ways, so it is a plain script (no import/export):
//   - content script (classic):  globalThis.PBFillPolicy
//   - service worker (module):   import "../lib/fill-policy.js"; globalThis.PBFillPolicy
//   - tests (Node):              require("./fill-policy.js")
//
// The policy runs on the catalog data (service worker, before anything reaches the page)
// AND again at fill time against the real element (content script). If either says no,
// nothing is typed. The user can always do it by hand; we warn once and accept.
(function (root) {
  "use strict";

  const KINDS = new Set(["text", "textarea", "select", "radio", "checkbox", "toggle"]);
  const ON = /^(on|yes|true|enabled?|required|1)$/i;
  const OFF = /^(off|no|false|disabled?|none|0)$/i;

  const SECRET_WORDS = /pass(word|phrase|wd)?|secret|token|api[\s_-]?key|access[\s_-]?key|private[\s_-]?key|credential|connection[\s_-]?string|\bpwd\b|\bpin\b|\bmfa\b|\botp\b/i;
  const SECRET_VALUES = [
    /\b(AKIA|ASIA|AGPA|AIDA|AROA|ANPA)[A-Z0-9]{16}\b/,
    /-----BEGIN [A-Z ]*PRIVATE KEY-----/,
    /\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b/,
    /\b(sk|rk|pk)-[A-Za-z0-9_-]{20,}\b/,
    /\bxox[abprs]-[A-Za-z0-9-]{10,}\b/,
    /\bAIza[0-9A-Za-z_-]{35}\b/,
    /\b[a-z]+:\/\/[^\s:/@]+:[^\s@]+@\S+/i,
    /^[A-Za-z0-9/+=]{40}$/, // AWS secret access key shape
  ];
  const WORLD = /(^|[^\d.])0\.0\.0\.0\/0\b|::\/0|\banywhere\b/i;
  const ALL_PORTS = /\ball (traffic|tcp|udp|ports|icmp)\b|\b0\s*-\s*65535\b|^-1$/i;
  const REMOTE_PORT = /\b(ssh|rdp|22|3389)\b/i;
  const IAM_WILDCARD = /"(Action|NotAction|Resource|Principal)"\s*:\s*(\[\s*)?"\*"|^\s*\*\s*$|\*:\*|"Principal"\s*:\s*\{\s*"AWS"\s*:\s*"\*"/i;
  const FINAL_CLICK = /^(create|launch|submit|delete|terminate|remove|purchase|buy|confirm|subscribe|stop|reboot|release|deregister|detach|disable|deactivate|close account|pay|upgrade|review and launch|next)\b/i;
  const BLOCKED_PAGE = /^https:\/\/([a-z0-9-]+\.)*console\.aws\.amazon\.com\/(iam|iamv2|billing|organizations|account|support|secretsmanager|kms|marketplace|savingsplans|acm|sso|singlesignon)(\/|\?|#|$)|#\/?(account|payment|paymentmethods|security_credentials|users|mfa)\b/i;

  // Toggles we may set, and the ONLY direction we may set them.
  const SAFE_TOGGLES = [
    { label: /block (all )?public access/i, want: "on" },
    { label: /secrets manager|manage master credentials/i, want: "on" },
    { label: /encrypt/i, want: "on" },
    { label: /public(ly)? access(ible)?|public ip/i, want: "off" },
    { label: /nat gateways?/i, want: "none" },
  ];

  const R = {
    secret: "I can't fill passwords, keys or secrets. Those belong in AWS Secrets Manager, and you type them yourself.",
    world: "I can't fill that, it would open your server to the internet. You can still set it yourself; I'll warn once.",
    ports: "I can't open all ports. You can still set it yourself; I'll warn once.",
    public: "I can't turn public access on. You can still set it yourself; I'll warn once.",
    bpa: "I can't turn off Block Public Access. You can still set it yourself; I'll warn once.",
    encryption: "I can't turn encryption off. You can still set it yourself; I'll warn once.",
    iam: "I can't fill a policy that allows everything (*).",
    page: "I don't fill anything on IAM, billing, payment or account pages.",
    click: "I never click Create, Launch, Delete or Submit. That's always your call.",
    kind: "I can only fill simple fields like names, sizes and safe switches.",
    catalog: "That field isn't part of this step, so I'll leave it to you.",
    value: "That value doesn't look right, so I'll leave it to you.",
    toggle: "I only flip switches in the safe direction.",
  };

  const ok = () => ({ ok: true, reason: "" });
  const no = (k) => ({ ok: false, reason: R[k], code: k });
  const labelsOf = (entry) => {
    const l = entry && entry.field && entry.field.label;
    return (Array.isArray(l) ? l : [l]).filter((x) => typeof x === "string" && x);
  };
  const dir = (v) => (OFF.test(v) ? (/^none$/i.test(v) ? "none" : "off") : ON.test(v) ? "on" : "");

  function safeToggle(labelText) {
    return SAFE_TOGGLES.find((t) => t.label.test(labelText)) || null;
  }

  // Is this value something we must never type, whatever the label?
  function checkValue(value) {
    const v = String(value);
    if (v.length > 128 || /[\u0000-\u001f\u007f]/.test(v)) return no("value");
    if (SECRET_VALUES.some((re) => re.test(v))) return no("secret");
    if (IAM_WILDCARD.test(v)) return no("iam");
    if (ALL_PORTS.test(v)) return no("ports");
    return ok();
  }

  // One planned fill entry: { field: { label: [..] }, kind, value, context? }.
  function checkEntry(entry) {
    if (!entry || typeof entry !== "object") return no("kind");
    if (!KINDS.has(entry.kind)) return no("kind");
    const labels = labelsOf(entry);
    if (!labels.length) return no("catalog");
    const label = labels.join(" | ");
    const value = entry.value === undefined || entry.value === null ? "" : String(entry.value);
    const v = checkValue(value);
    if (!v.ok) return v;

    // Never open anything to the whole internet (the only exception: web ports 80/443).
    const port = entry.context && Number(entry.context.port);
    if (WORLD.test(value) || WORLD.test(label)) {
      if (!(port === 80 || port === 443) || REMOTE_PORT.test(value) || REMOTE_PORT.test(label)) return no("world");
    }

    // Weakening switches, whatever the field kind.
    const d = dir(value);
    if (/block (all )?public access/i.test(label)) return d === "on" ? ok() : no("bpa");
    if (/encrypt/i.test(label) && d !== "on") return no("encryption");
    if (/public(ly)? access(ible)?|public ip/i.test(label)) return d === "off" ? ok() : no("public");

    const safe = safeToggle(label);
    if (safe) {
      if (safe.want === "none") return /^none$/i.test(value) ? ok() : no("toggle");
      return d === safe.want ? ok() : no("toggle");
    }
    if (SECRET_WORDS.test(label)) return no("secret");
    if (entry.kind === "checkbox" || entry.kind === "toggle") return no("toggle"); // only the safe list
    return ok();
  }

  // The real element at fill time. `desc` is built from ATTRIBUTES only, never from its value:
  // { tag, type, autocomplete, name, id, ariaLabel, placeholder, labelText }
  function checkElement(desc, kind) {
    if (!desc) return no("kind");
    const type = String(desc.type || "").toLowerCase();
    if (type === "password" || type === "hidden" || type === "file") return no("secret");
    if (/current-password|new-password|one-time-code|cc-/i.test(desc.autocomplete || "")) return no("secret");
    const words = [desc.name, desc.id, desc.ariaLabel, desc.placeholder, desc.labelText].filter(Boolean).join(" ");
    const isSwitch = kind === "checkbox" || kind === "toggle" || kind === "radio";
    if (!(isSwitch && safeToggle(desc.labelText || ""))) {
      if (SECRET_WORDS.test(words)) return no("secret");
    }
    if (kind === "text" || kind === "textarea") {
      const tag = String(desc.tag || "").toUpperCase();
      if (tag === "TEXTAREA") return kind === "textarea" || kind === "text" ? ok() : no("kind");
      if (tag !== "INPUT" || !/^(|text|search|number)$/.test(type)) return no("kind");
    }
    return ok();
  }

  function checkPage(url) {
    return BLOCKED_PAGE.test(String(url || "")) ? no("page") : ok();
  }

  // Anything we click while filling (dropdown options, radio labels) must not be an action button.
  function checkClick(text) {
    return FINAL_CLICK.test(String(text || "").replace(/\s+/g, " ").trim()) ? no("click") : ok();
  }

  // An entry may only be filled if the catalog lists that field for this substep.
  function inCatalog(entry, catalogFill) {
    const want = labelsOf(entry).map((s) => s.toLowerCase()).sort().join("|");
    return (catalogFill || []).some((c) =>
      c && c.kind === entry.kind && labelsOf(c).map((s) => s.toLowerCase()).sort().join("|") === want);
  }

  // Catalog fill templates + plan params -> entries the page may receive.
  function resolve(catalogFill, params) {
    const out = [];
    for (const c of (catalogFill || []).slice(0, 10)) {
      const value = String(c.value === undefined ? "" : c.value).replace(/\{(\w+)\}/g, (_, k) =>
        params && params[k] !== undefined ? String(params[k]) : "");
      const entry = { field: { label: labelsOf(c) }, kind: c.kind, value };
      if (c.context) entry.context = { port: Number(c.context.port) || undefined };
      const verdict = !value ? no("value") : checkEntry(entry);
      const name = typeof c.name === "string" && c.name.trim() ? c.name.trim().slice(0, 40) : "";
      entry.display = `${name || labelsOf(c)[0] || "Field"} → ${value}`;
      entry.ok = verdict.ok;
      entry.reason = verdict.reason;
      out.push(entry);
    }
    return out;
  }

  const api = { checkEntry, checkElement, checkPage, checkClick, checkValue, inCatalog, resolve, REASONS: R };
  root.PBFillPolicy = Object.freeze(api);
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
