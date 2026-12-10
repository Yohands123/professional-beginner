// Tiny DOM helpers for side panel screens. Text is always set with textContent;
// there is deliberately no way to pass HTML. Untrusted text (model output, repo
// content, console text) is therefore safe to pass anywhere here.

// h("button", { class: "primary", onclick: fn, disabled: true }, "Label", childNode, ...)
export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k === "value") el.value = v; // our own values only (e.g. a pre-filled repo URL)
    else if (/html$|^srcdoc$|^on/i.test(k)) throw new Error("HTML and inline handlers are not allowed");
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  for (const c of children.flat()) {
    if (c === undefined || c === null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

// The element each screen renders into. Like h(), it skips null/undefined/false children, so
// `cond && h(...)` can never show up as the text "undefined" or "null" (the native append would print it).
export function screenRoot(tag = "section") {
  const el = document.createElement(tag);
  for (const name of ["append", "prepend", "replaceChildren"]) {
    const native = el[name];
    el[name] = (...nodes) => native.apply(el, nodes.flat().filter((n) => n !== undefined && n !== null && n !== false));
  }
  return el;
}

export const button = (label, onclick, cls = "") => h("button", { type: "button", class: cls, onclick }, label);

// Small pixel label (Press Start 2P), used for headings and badges.
export const label = (text, cls = "") => h("div", { class: `px ${cls}`.trim() }, text);

export function money(n) {
  const v = Number(n) || 0;
  return v === 0 ? "$0" : v < 1 ? `$${v.toFixed(2)}` : `$${v.toFixed(v < 10 ? 2 : 0)}`;
}

// Shows an error line inside a screen (one calm sentence).
export function errorLine(root, e) {
  root.querySelector(".err")?.remove();
  root.append(h("p", { class: "err", role: "alert" }, e?.message || String(e)));
}

// Runs an async action with the button disabled; shows errors in `root`.
export async function busy(btn, root, fn) {
  btn.disabled = true;
  try {
    return await fn();
  } catch (e) {
    errorLine(root, e);
    return undefined;
  } finally {
    btn.disabled = false;
  }
}
