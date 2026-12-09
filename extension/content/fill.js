// "Fill it for me". Classic script, loaded after lib/fill-policy.js and before overlay.js.
// Runs ONLY when the user clicks Fill it for me and then confirms the preview.
//
// Rules (see lib/fill-policy.js for the full policy):
// - every entry is re-checked here against the real element and page
// - never fills secrets or password fields, never weakens security
// - never clicks Create / Launch / Submit / Delete: the user always does that
// - never reads a field's text value; Undo clears only what WE typed (our own record).
//   For checkboxes and switches it reads the on/off state, so it never flips a safe
//   setting the wrong way.
(() => {
  if (globalThis.PBFill) return;
  const P = globalThis.PBFillPolicy;
  const norm = (s) => String(s || "").replace(/\s+/g, " ").trim().toLowerCase();
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  let phase = "idle"; // idle | preview | filling | done
  let entries = [];
  let results = []; // { display, ok, reason }
  let typed = [];   // our own record: { el, kind }

  function reset() {
    phase = "idle";
    entries = [];
    results = [];
    typed = [];
  }

  // ------------------------------------------------------------ finding fields (by label text only)

  function findLabels(labels) {
    const wants = labels.map(norm).filter(Boolean);
    const els = document.querySelectorAll('label,legend,[role="radiogroup"] > [id],h3,h4,span[id]');
    const n = Math.min(els.length, 2000);
    let best = null;
    let bestScore = 0;
    for (let i = 0; i < n; i++) {
      const t = norm(els[i].textContent);
      if (!t || t.length > 160) continue;
      for (const w of wants) {
        const s = t === w ? 3 : t.startsWith(w) ? 2 : 0;
        if (s > bestScore && els[i].getClientRects().length) {
          best = els[i];
          bestScore = s;
        }
      }
      if (bestScore === 3) break;
    }
    return best;
  }

  function containerOf(label) {
    if (label.tagName === "LEGEND") return label.closest("fieldset") || label.parentElement;
    return label.closest('[class*="form-field"]') || label.closest("fieldset") || label.parentElement?.parentElement || label.parentElement;
  }

  const FIELD_SEL = 'input:not([type="hidden"]),textarea,select,button[aria-haspopup],[role="combobox"],[role="switch"]';

  function fieldFor(label, kind) {
    if (label.htmlFor) {
      const byId = document.getElementById(label.htmlFor);
      if (byId) return byId;
    }
    const inside = label.querySelector(FIELD_SEL);
    if (inside) return inside;
    if (label.id) {
      const byAria = document.querySelector(`[aria-labelledby~="${CSS.escape(label.id)}"]`);
      if (byAria && kind !== "radio") return byAria.matches(FIELD_SEL) ? byAria : byAria.querySelector(FIELD_SEL) || byAria;
      if (byAria) return byAria;
    }
    const box = containerOf(label);
    if (!box) return null;
    if (kind === "radio") return box;
    if (kind === "checkbox" || kind === "toggle") return box.querySelector('input[type="checkbox"],[role="switch"],[role="checkbox"]');
    return box.querySelector(FIELD_SEL);
  }

  // Attributes only. Never .value.
  function describe(el, labelText) {
    return {
      tag: el.tagName,
      type: el.getAttribute("type") || "",
      autocomplete: el.getAttribute("autocomplete") || "",
      name: el.getAttribute("name") || "",
      id: el.id || "",
      ariaLabel: el.getAttribute("aria-label") || "",
      placeholder: el.getAttribute("placeholder") || "",
      labelText,
    };
  }

  // ------------------------------------------------------------ setting values (React-friendly)

  function setText(el, value) {
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new Event("blur", { bubbles: true }));
  }

  function isOn(el) {
    // On/off state of a switch or checkbox (never text).
    return el.getAttribute("aria-checked") === "true" || el.checked === true;
  }

  function safeClick(el) {
    const text = el.textContent || el.getAttribute("aria-label") || "";
    const c = P.checkClick(text);
    if (!c.ok) throw new Error(c.reason);
    el.click();
  }

  async function chooseOption(trigger, value) {
    if (trigger.tagName === "SELECT") {
      const opt = Array.from(trigger.options).find((o) => norm(o.textContent) === norm(value) || norm(o.textContent).startsWith(norm(value)));
      if (!opt) throw new Error("I couldn't find that option. Pick it yourself.");
      Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(trigger, opt.value);
      trigger.dispatchEvent(new Event("change", { bubbles: true }));
      return;
    }
    safeClick(trigger); // open the dropdown
    for (let i = 0; i < 10; i++) {
      await wait(100);
      const opts = document.querySelectorAll('[role="option"]');
      for (const o of Array.from(opts).slice(0, 500)) {
        const t = norm(o.textContent);
        if (t === norm(value) || t.startsWith(norm(value) + " ")) {
          safeClick(o);
          return;
        }
      }
    }
    trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    throw new Error("I couldn't find that option. Pick it yourself.");
  }

  function chooseRadio(box, value) {
    const want = norm(value);
    const cands = box.querySelectorAll('label,[role="radio"]');
    for (const c of Array.from(cands).slice(0, 200)) {
      const t = norm(c.textContent);
      if (t === want || t.startsWith(want)) {
        const input = c.querySelector('input[type="radio"]') || (c.htmlFor && document.getElementById(c.htmlFor));
        if (input && input.type === "password") throw new Error(P.REASONS.secret);
        safeClick(c);
        return;
      }
    }
    throw new Error("I couldn't find that choice. Pick it yourself.");
  }

  function flash(el) {
    const before = el.style.outline;
    el.style.outline = "3px solid #5EC8E5";
    setTimeout(() => { el.style.outline = before; }, 1200);
  }

  async function fillOne(entry) {
    const labelEl = findLabels(entry.field.label);
    if (!labelEl) throw new Error("I couldn't find that field on this page.");
    const labelText = (labelEl.textContent || "").trim().slice(0, 160);
    const el = fieldFor(labelEl, entry.kind);
    if (!el) throw new Error("I couldn't find that field on this page.");
    if (entry.kind !== "radio") {
      const e = P.checkElement(describe(el, labelText), entry.kind);
      if (!e.ok) throw new Error(e.reason);
    }
    if (el.matches?.('input[type="password"]') || (entry.kind !== "radio" && el.querySelector?.('input[type="password"]'))) {
      throw new Error(P.REASONS.secret);
    }
    switch (entry.kind) {
      case "text":
      case "textarea":
        el.focus();
        setText(el, entry.value);
        typed.push({ el, kind: "text" });
        break;
      case "select":
        await chooseOption(el, entry.value);
        break;
      case "radio":
        chooseRadio(el, entry.value);
        break;
      case "checkbox":
      case "toggle": {
        const want = /^(on|yes|true|enabled?|required|1)$/i.test(entry.value);
        if (isOn(el) !== want) {
          el.click();
          typed.push({ el, kind: "switch" });
        }
        break;
      }
      default:
        throw new Error(P.REASONS.kind);
    }
    flash(el);
  }

  // ------------------------------------------------------------ flow: preview -> fill -> undo

  function preview(step, ui) {
    const page = P.checkPage(location.href);
    entries = (step.fill || []).map((e) => {
      const v = page.ok ? P.checkEntry(e) : page;
      return { ...e, ok: e.ok !== false && v.ok, reason: e.reason || v.reason };
    });
    results = [];
    typed = [];
    phase = "preview";
    ui.rerender();
    return { shown: true };
  }

  async function apply(ui) {
    if (phase !== "preview") return { filled: [], blocked: [] };
    phase = "filling";
    ui.rerender();
    results = [];
    for (const e of entries) {
      if (!e.ok) {
        results.push({ display: e.display, ok: false, reason: e.reason });
        continue;
      }
      try {
        await fillOne(e);
        results.push({ display: e.display, ok: true });
      } catch (err) {
        results.push({ display: e.display, ok: false, reason: String(err.message || err).slice(0, 160) });
      }
      ui.rerender();
    }
    phase = "done";
    ui.rerender();
    const filled = results.filter((r) => r.ok).map((r) => r.display.split(" → ")[0]);
    const blocked = results.filter((r) => !r.ok).map((r) => ({ label: r.display.split(" → ")[0], reason: r.reason }));
    ui.send("fill.result", { filled, blocked });
    return { filled, blocked };
  }

  function undo(ui) {
    let n = 0;
    for (const t of typed.reverse()) {
      if (!t.el.isConnected) continue;
      if (t.kind === "text") setText(t.el, "");
      else t.el.click();
      n++;
    }
    typed = [];
    results = [];
    phase = "idle";
    ui.rerender();
    ui.send("fill.result", { filled: [], blocked: [], undone: n });
    return { undone: n };
  }

  function render(box, ui) {
    if (phase === "idle") return;
    const h = (tag, cls, text) => {
      const e = document.createElement(tag);
      if (cls) e.className = cls;
      if (text !== undefined) e.textContent = text;
      return e;
    };
    const btn = (label, fn, cls) => {
      const b = h("button", cls, label);
      b.type = "button";
      b.addEventListener("click", fn);
      return b;
    };
    const list = h("ul");
    list.style.padding = "0";
    list.style.margin = "0 0 6px";
    if (phase === "preview") {
      box.append(h("div", "", "I'll type exactly this:"));
      for (const e of entries) {
        list.append(h("li", e.ok ? "" : "no", e.ok ? `• ${e.display}` : `✗ ${e.display.split(" → ")[0]}: ${e.reason}`));
      }
      box.append(list);
      const row = h("div", "row");
      if (entries.some((e) => e.ok)) row.append(btn("Fill", () => apply(ui), "primary"));
      row.append(btn("Cancel", () => { reset(); ui.rerender(); }));
      box.append(row);
    } else {
      for (const r of results) list.append(h("li", r.ok ? "ok" : "no", r.ok ? `✓ ${r.display}` : `✗ ${r.display.split(" → ")[0]}: ${r.reason}`));
      box.append(list);
      if (phase === "done") {
        box.append(h("div", "", "Review, then click the final button yourself. I never click it."));
        if (typed.length) {
          const row = h("div", "row");
          row.append(btn("Undo", () => undo(ui)));
          box.append(row);
        }
      }
    }
    ui.reposition();
  }

  async function handle(msg, ui) {
    if (msg.type === "fill.preview") return preview(ui.step, ui);
    if (msg.type === "fill.apply") return apply(ui);
    if (msg.type === "fill.undo") return undo(ui);
    return {};
  }

  globalThis.PBFill = { reset, render, preview, handle };
})();
