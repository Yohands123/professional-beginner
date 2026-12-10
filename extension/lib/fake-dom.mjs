// Minimal DOM for Node tests of side panel screens (no dependencies). Behaves like the browser where it
// matters for "undefined"/"null" text: append()/before()/replaceChildren() turn non-Node values into text
// with String(), exactly like the real DOM does.

export class Node {
  constructor() { this.parentNode = null; }
  remove() {
    const p = this.parentNode;
    if (p) { p.childNodes.splice(p.childNodes.indexOf(this), 1); this.parentNode = null; }
  }
  _siblings(nodes, offset) {
    const p = this.parentNode;
    if (!p) return;
    const list = toNodes(nodes);
    for (const n of list) n.remove();
    const i = p.childNodes.indexOf(this) + offset;
    p.childNodes.splice(i, 0, ...list);
    for (const n of list) n.parentNode = p;
  }
  before(...nodes) { this._siblings(nodes, 0); }
  after(...nodes) { this._siblings(nodes, 1); }
  replaceWith(...nodes) { this._siblings(nodes, 0); this.remove(); }
}

export class Text extends Node {
  constructor(data) { super(); this.data = data; }
  get textContent() { return this.data; }
  set textContent(v) { this.data = String(v); }
}

function toNodes(nodes) {
  return nodes.map((n) => (n instanceof Node ? n : new Text(String(n)))); // the browser's behaviour
}

export class Element extends Node {
  constructor(tag) {
    super();
    this.tagName = tag.toUpperCase();
    this.childNodes = [];
    this.attributes = {};
    this.listeners = {};
    this.style = { cssText: "" };
    this.className = "";
    this.hidden = false;
    this.disabled = false;
    this.checked = false;
    this.value = "";
  }
  get children() { return this.childNodes.filter((n) => n instanceof Element); }
  get isConnected() {
    let n = this;
    while (n.parentNode) n = n.parentNode;
    return n === globalThis.document?.body;
  }
  append(...nodes) {
    for (const n of toNodes(nodes)) { n.remove(); n.parentNode = this; this.childNodes.push(n); }
  }
  appendChild(n) { this.append(n); return n; }
  prepend(...nodes) {
    const list = toNodes(nodes);
    for (const n of list) { n.remove(); n.parentNode = this; }
    this.childNodes.unshift(...list);
  }
  replaceChildren(...nodes) {
    for (const c of [...this.childNodes]) c.remove();
    this.append(...nodes);
  }
  get textContent() { return this.childNodes.map((n) => n.textContent).join(""); }
  set textContent(v) { this.replaceChildren(String(v ?? "")); }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return k in this.attributes ? this.attributes[k] : null; }
  removeAttribute(k) { delete this.attributes[k]; }
  toggleAttribute(k, on) { if (on ?? !(k in this.attributes)) this.attributes[k] = ""; else delete this.attributes[k]; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  removeEventListener(type, fn) { this.listeners[type] = (this.listeners[type] || []).filter((f) => f !== fn); }
  dispatch(type) { for (const fn of this.listeners[type] || []) fn({ type, target: this, preventDefault() {} }); }
  click() { this.dispatch("click"); }
  focus() {}
  select() {}
  scrollIntoView() {}
  get classList() {
    const el = this;
    const set = () => new Set(el.className.split(/\s+/).filter(Boolean));
    return {
      add: (...c) => { const s = set(); c.forEach((x) => s.add(x)); el.className = [...s].join(" "); },
      remove: (...c) => { const s = set(); c.forEach((x) => s.delete(x)); el.className = [...s].join(" "); },
      toggle: (c, on) => { const s = set(); (on ?? !s.has(c)) ? s.add(c) : s.delete(c); el.className = [...s].join(" "); },
      contains: (c) => set().has(c),
    };
  }
  _all() { return this.children.flatMap((c) => [c, ...c._all()]); }
  querySelectorAll(sel) {
    // Enough for our screens: "tag", ".class", "[attr]", "tag.class".
    const m = /^([a-z0-9]*)(?:\.([\w-]+))?(?:\[([\w-]+)\])?$/i.exec(sel.trim());
    if (!m) return [];
    return this._all().filter((e) => (!m[1] || e.tagName === m[1].toUpperCase())
      && (!m[2] || e.classList.contains(m[2])) && (!m[3] || m[3] in e.attributes));
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

export function installDom() {
  const document = {
    createElement: (t) => new Element(t),
    createElementNS: (_ns, t) => new Element(t),
    createTextNode: (s) => new Text(String(s)),
    getElementById: () => null,
    body: new Element("body"),
  };
  Object.assign(globalThis, { document, Node, Element, Text });
  return document;
}

// Every text the user would see: text nodes plus user-visible attributes.
export function visibleText(el) {
  const out = [];
  const walk = (n) => {
    if (n instanceof Text) out.push(n.data);
    else if (n instanceof Element) {
      for (const a of ["placeholder", "aria-label", "title", "alt", "value"]) if (n.attributes[a]) out.push(n.attributes[a]);
      if (n.value && typeof n.value === "string") out.push(n.value);
      n.childNodes.forEach(walk);
    }
  };
  walk(el);
  return out;
}
