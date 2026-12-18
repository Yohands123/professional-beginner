// Guided overlay for the AWS console. Classic script, runs in every console frame.
//
// Idle cost: one message listener. Nothing else exists until the background sends
// overlay.show (Shadow DOM, observers, listeners); overlay.hide removes all of it.
//
// Privacy: targets are found by VISIBLE TEXT of buttons, links, labels, legends and
// headings only. This file never reads an input's value and never touches password
// fields. All text is rendered with textContent.
(() => {
  if (window.__pbOverlay) return;
  window.__pbOverlay = true;

  const TOP = window === window.top;
  const SEL = 'button,a,[role="button"],[role="radio"],[role="tab"],[role="menuitemradio"],label,legend,h1,h2,h3,h4,[role="heading"]';
  const LABELISH = /^(LABEL|LEGEND|H1|H2|H3|H4)$/;
  const MAX_CANDIDATES = 2000;
  const SCAN_GAP = 500;
  const token = Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => (b % 36).toString(36)).join("");

  let step = null;       // OverlayStep from the background
  let ui = null;         // { host, root, spot, card }
  let target = null;     // element being spotlighted
  let observer = null;
  let scanTimer = 0;
  let lastScan = 0;
  let aliveTimer = 0;
  let fallbackTimer = 0;
  let rafPending = false;
  let otherFrameWon = false;
  let cardMode = "";     // "step" | "fallback" | "wrong"
  let explainText = "";

  const send = (type, payload = {}) =>
    chrome.runtime.sendMessage({ ...payload, type }).catch(() => null);
  const norm = (s) => String(s || "").replace(/\s+/g, " ").trim().toLowerCase();

  // ------------------------------------------------------------ messages

  chrome.runtime.onMessage.addListener((msg, sender, reply) => {
    if (sender.id !== chrome.runtime.id || !msg || typeof msg.type !== "string") return;
    switch (msg.type) {
      case "overlay.show":
        start(msg.step);
        reply({ frame: TOP ? "top" : "sub" });
        return;
      case "overlay.hide":
        stop();
        reply({});
        return;
      case "overlay.targetFound":
        if (msg.token !== token) {
          otherFrameWon = true;
          clearTimeout(fallbackTimer);
          if (!target && ui) removeUi();
        }
        return;
      default:
        if (msg.type.startsWith("fill.") && globalThis.PBFill && step && api.owns) {
          globalThis.PBFill.handle(msg, api).then(reply, () => reply({ error: "fill failed" }));
          return true;
        }
    }
  });

  // ------------------------------------------------------------ lifecycle

  function start(next) {
    if (!next || typeof next !== "object") return;
    const sameSubstep = step && step.serviceId === next.serviceId && step.substepId === next.substepId;
    step = next;
    if (!sameSubstep) {
      explainText = "";
      otherFrameWon = false;
      target = null;
      globalThis.PBFill?.reset();
    }
    if (!listening) listen(true);
    if (target && target.isConnected && (!TOP || onRightPage())) {
      showCard("step");
      return;
    }
    scan();
    if (!target) {
      observe();
      if (TOP && cardMode !== "wrong") {
        clearTimeout(fallbackTimer);
        fallbackTimer = setTimeout(() => {
          if (step && !target && !otherFrameWon) showCard("fallback");
        }, 1500);
      }
    }
  }

  function stop() {
    step = null;
    target = null;
    disconnect();
    clearTimeout(fallbackTimer);
    clearTimeout(aliveTimer);
    listen(false);
    removeUi();
    globalThis.PBFill?.reset();
  }

  function onRightPage() {
    try {
      return new RegExp(step.urlMatch).test(location.href);
    } catch {
      return true;
    }
  }

  // ------------------------------------------------------------ page listeners (only while guiding)

  let listening = false;
  function listen(on) {
    if (on === listening) return;
    listening = on;
    const w = on ? window.addEventListener.bind(window) : window.removeEventListener.bind(window);
    w("scroll", queueReposition, { capture: true, passive: true });
    w("resize", queueReposition, { passive: true });
    if (TOP) {
      w("hashchange", onNavigate);
      w("popstate", onNavigate);
      if (on) document.addEventListener("visibilitychange", onVisibility);
      else document.removeEventListener("visibilitychange", onVisibility);
    }
  }

  function onNavigate() {
    if (step) start(step);
  }

  function onVisibility() {
    send("page.visibility", { hidden: document.hidden });
  }

  // ------------------------------------------------------------ target search (visible text only)

  function findTarget(t) {
    const texts = (t?.text || []).map(norm).filter(Boolean);
    const labels = (t?.label || []).map(norm).filter(Boolean);
    if (!texts.length && !labels.length) return null;
    const els = document.querySelectorAll(SEL);
    const n = Math.min(els.length, MAX_CANDIDATES);
    let best = null;
    let bestScore = 0;
    for (let i = 0; i < n; i++) {
      const el = els[i];
      const txt = norm(el.textContent);
      if (!txt || txt.length > 200) continue;
      const labelish = LABELISH.test(el.tagName) || el.getAttribute("role") === "heading";
      let score = 0;
      for (const w of texts) score = Math.max(score, match(txt, w) + (labelish ? 0 : 0.5));
      if (labelish) for (const w of labels) score = Math.max(score, match(txt, w) + 0.25);
      if (score > bestScore && el.getClientRects().length) {
        best = el;
        bestScore = score;
        if (score >= 3.5) break;
      }
    }
    return best ? highlightFor(best) : null;
  }

  function match(txt, want) {
    if (txt === want) return 3;
    if (txt.startsWith(want)) return 2;
    return want.length >= 4 && txt.includes(want) ? 1 : 0;
  }

  // For a label, highlight its field container, unless that field is a password: then the label only.
  function highlightFor(el) {
    if (!LABELISH.test(el.tagName)) return el;
    const box = el.tagName === "LEGEND" ? el.closest("fieldset") : el.closest('[class*="form-field"]') || el.parentElement;
    if (!box || box === document.body) return el;
    if (box.querySelector('input[type="password"]')) return el;
    const r = box.getBoundingClientRect();
    return r.height > 0 && r.height < innerHeight * 0.8 ? box : el;
  }

  function scan() {
    lastScan = performance.now();
    if (!step) return;
    if (TOP && !onRightPage()) {
      target = null;
      if (cardMode !== "wrong") showCard("wrong"); // the observer stays on, so SPA navigation is noticed
      return;
    }
    if (TOP && cardMode === "wrong") showCard("fallback");
    const found = findTarget(step.target);
    if (!found) return;
    target = found;
    disconnect();
    clearTimeout(fallbackTimer);
    send("overlay.targetFound", { token });
    showCard("step");
    watchAlive();
  }

  // Throttled: at most one re-scan per 500 ms. Disconnected once the target is found.
  function observe() {
    if (observer || !document.body) return;
    observer = new MutationObserver(() => {
      if (scanTimer) return;
      const wait = Math.max(0, SCAN_GAP - (performance.now() - lastScan));
      scanTimer = setTimeout(() => {
        scanTimer = 0;
        scan();
      }, wait);
    });
    observer.observe(document.body, { childList: true, subtree: true });
  }

  function disconnect() {
    observer?.disconnect();
    observer = null;
    clearTimeout(scanTimer);
    scanTimer = 0;
  }

  // The console is a single-page app: if our target disappears, start looking again.
  function watchAlive() {
    clearTimeout(aliveTimer);
    aliveTimer = setTimeout(() => {
      if (!step) return;
      if (target && target.isConnected && target.getClientRects().length) return watchAlive();
      target = null;
      if (TOP) showCard("fallback");
      else removeUi();
      observe();
    }, 1000);
  }

  // ------------------------------------------------------------ UI (Shadow DOM)

  const CSS = `
:host{all:initial}
.spot{position:fixed;pointer-events:none;border:3px solid #5EC8E5;box-shadow:0 0 0 9999px rgba(7,10,22,.74);transition:all .12s;z-index:1;display:none}
.card{position:fixed;z-index:2;width:300px;max-width:calc(100vw - 24px);box-sizing:border-box;background:#141B2D;color:#EAF2FF;border:3px solid #5EC8E5;box-shadow:6px 6px 0 #0F1626;padding:12px;font:14px/1.4 Inter,system-ui,sans-serif}
.lbl{font:10px/1.6 "Press Start 2P",ui-monospace,monospace;color:#5EC8E5;text-transform:uppercase;margin-bottom:6px}
.txt{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;margin:0 0 8px}
.txt.open{display:block}
.resp{font-size:12px;color:#9FB0CC;margin:0 0 8px}
.warn{border-left:3px solid #F2A33A;padding-left:8px;margin:0 0 8px;color:#F2D3A0}
.explain{font-size:13px;margin:0 0 8px;color:#CFE6F2;max-height:180px;overflow:auto}
.row{display:flex;flex-wrap:wrap;gap:6px}
button{font:12px Inter,system-ui,sans-serif;background:#0F1626;color:#EAF2FF;border:2px solid #3B6FD8;padding:5px 8px;cursor:pointer;border-radius:0}
button.primary{background:#3B6FD8;border-color:#3B6FD8}
button.keep{border-color:#F2A33A}
button:focus-visible{outline:2px solid #5EC8E5;outline-offset:2px}
.fill{font-size:13px;margin:0 0 8px}
.fill li{list-style:none}
.ok{color:#5BD18B}.no{color:#F2A33A}
@media (prefers-reduced-motion:reduce){.spot{transition:none}}
`;

  function ensureUi() {
    if (ui) return ui;
    const host = document.createElement("pb-guide");
    host.style.cssText = "position:fixed;top:0;left:0;width:0;height:0;z-index:2147483647";
    const root = host.attachShadow({ mode: "closed" });
    const style = document.createElement("style");
    style.textContent = CSS;
    const spot = document.createElement("div");
    spot.className = "spot";
    const card = document.createElement("div");
    card.className = "card";
    card.setAttribute("role", "dialog");
    card.setAttribute("aria-label", "ProfessionalBeginner guide");
    root.append(style, spot, card);
    document.documentElement.appendChild(host);
    ui = { host, root, spot, card };
    return ui;
  }

  function removeUi() {
    ui?.host.remove();
    ui = null;
    cardMode = "";
  }

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }

  function button(label, onClick, cls) {
    const b = el("button", cls, label);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }

  function showCard(mode) {
    if (!step) return;
    if (!TOP && mode !== "step") return; // sub-frames only draw when they own the target
    cardMode = mode;
    const { card } = ensureUi();
    card.replaceChildren();

    if (mode === "wrong") {
      card.append(
        el("div", "lbl", step.title),
        el("p", "txt", `This isn't the ${step.title} page yet.`),
        el("div", "row"),
      );
      card.lastChild.append(button("Open the right page", () => send("overlay.openPage"), "primary"));
      position();
      return;
    }

    card.append(el("div", "lbl", `Step ${step.index + 1}/${step.total} · ${step.title}`));
    if (mode === "fallback") {
      const want = [...(step.target?.text || []), ...(step.target?.label || [])][0] || "the next button";
      card.append(el("p", "txt", step.hint ? `Can't see it yet. ${step.hint}` : `Look for: ${want}`));
    }
    const txt = el("p", "txt", step.text);
    txt.addEventListener("click", () => txt.classList.toggle("open"));
    card.append(txt);
    if (step.awsHandles) card.append(el("p", "resp", `AWS handles ${step.awsHandles} · You handle ${step.youHandle}`));

    if (step.warn) {
      const w = el("p", "warn", step.warn.text);
      card.append(w);
    }
    if (explainText) card.append(el("div", "explain", explainText));
    const fillBox = el("div", "fill");
    card.append(fillBox);
    globalThis.PBFill?.render(fillBox, api);

    const row = el("div", "row");
    row.append(button("Done", () => send("guide.done"), "primary"));
    if (step.fill?.length && globalThis.PBFill) row.append(button("Fill it for me", () => globalThis.PBFill.preview(step, api)));
    row.append(button("Explain more", onExplain));
    row.append(button("Skip", () => send("guide.skip")));
    if (step.warn?.canKeep) row.append(button("Keep anyway", () => send("guide.keepAnyway", { check: step.warn.check }), "keep"));
    card.append(row);
    position();
  }

  async function onExplain() {
    explainText = "Thinking…";
    showCard(cardMode || "step");
    const res = await send("guide.explain", { depth: step?.mode === "pro" ? "short" : "deep" });
    explainText = res?.ok ? res.data.text : (res?.error || "Couldn't explain right now.");
    if (step) showCard(cardMode || "step");
  }

  // ------------------------------------------------------------ positioning (rAF-batched)

  function queueReposition() {
    if (rafPending || !ui) return;
    rafPending = true;
    requestAnimationFrame(() => {
      rafPending = false;
      position();
    });
  }

  function position() {
    if (!ui) return;
    const { spot, card } = ui;
    // Reads first, then writes: no layout thrash.
    const r = cardMode === "step" && target?.isConnected ? target.getBoundingClientRect() : null;
    const cw = card.offsetWidth || 300;
    const ch = card.offsetHeight || 160;
    const vw = innerWidth;
    const vh = innerHeight;
    if (!r || (r.width === 0 && r.height === 0)) {
      spot.style.display = "none";
      card.style.left = `${Math.max(12, vw - cw - 16)}px`;
      card.style.top = "16px";
      return;
    }
    const pad = 6;
    spot.style.display = "block";
    spot.style.left = `${r.left - pad}px`;
    spot.style.top = `${r.top - pad}px`;
    spot.style.width = `${r.width + pad * 2}px`;
    spot.style.height = `${r.height + pad * 2}px`;
    let left = r.right + 16;
    let top = r.top;
    if (left + cw > vw - 12) {
      left = Math.min(Math.max(12, r.left), vw - cw - 12);
      top = r.bottom + 16;
      if (top + ch > vh - 12) top = r.top - ch - 16;
    }
    card.style.left = `${Math.max(12, left)}px`;
    card.style.top = `${Math.max(12, Math.min(top, vh - ch - 12))}px`;
  }

  // Small surface the fill module (content/fill.js) uses. No values are ever read through it.
  const api = {
    send,
    get step() { return step; },
    get owns() { return Boolean(target) || (TOP && !otherFrameWon); }, // only one frame fills
    rerender: () => step && showCard(cardMode || "step"),
    reposition: queueReposition,
  };
})();
