const SVG = "http://www.w3.org/2000/svg";
const LIQUID = ["#3B6FD8", "#5EC8E5"];
const FILL_STYLE = `
  .pb-beaker-fill {
    transform-box: fill-box;
    transform-origin: center bottom;
    animation: pb-beaker-fill 320ms ease-out both;
  }
  @keyframes pb-beaker-fill {
    from { transform: scaleY(0); }
    to { transform: scaleY(1); }
  }
  @media (prefers-reduced-motion: reduce) {
    .pb-beaker-fill { animation: none; }
  }
`;

function svgNode(svgRoot, tag, attributes = {}) {
  const node = svgRoot.ownerDocument.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, String(value));
  return node;
}

export function renderBeaker(svgRoot, { total, done, current }) {
  const count = Number.isInteger(total) ? Math.max(0, Math.min(12, total)) : 0;
  const complete = Number.isInteger(done) ? Math.max(0, Math.min(count, done)) : 0;
  const active = complete < count && Number.isInteger(current) && current >= 0 && current < count
    ? Math.max(current, complete)
    : -1;
  svgRoot.setAttribute("viewBox", "0 0 48 56");
  svgRoot.setAttribute("role", "img");
  svgRoot.setAttribute("aria-label", `${complete} of ${count} services completed`);
  svgRoot.setAttribute("shape-rendering", "crispEdges");

  const style = svgNode(svgRoot, "style");
  style.textContent = FILL_STYLE;
  const glass = svgNode(svgRoot, "path", {
    d: "M16 8H32V16H36V20H40V24H44V50H40V54H8V50H4V24H8V20H12V16H16Z",
    fill: "#EAF2FF",
  });
  const inside = svgNode(svgRoot, "path", {
    d: "M20 12H28V17H32V20H36V24H40V50H8V24H12V20H16V17H20Z",
    fill: "#141B2D",
  });
  const cork = svgNode(svgRoot, "path", {
    d: "M15 2H33V8H30V10H18V8H15Z",
    fill: "#E89A6B",
  });
  const layers = svgNode(svgRoot, "g", { "aria-hidden": "true" });
  for (let i = 0; i < count; i += 1) {
    const bottom = 49 - Math.round(i * 24 / count);
    const top = 49 - Math.round((i + 1) * 24 / count);
    const group = svgNode(svgRoot, "g");
    group.append(svgNode(svgRoot, "rect", { x: 9, y: top, width: 30, height: bottom - top - 1, fill: "#293956" }));
    if (i < complete || i === active) {
      const height = bottom - top - 1;
      const liquidHeight = i === active ? Math.max(1, Math.ceil(height / 2)) : height;
      const y = bottom - 1 - liquidHeight;
      const fill = svgNode(svgRoot, "g", { class: "pb-beaker-fill" });
      fill.append(svgNode(svgRoot, "rect", { x: 9, y, width: 30, height: liquidHeight, fill: LIQUID[i % 2] }));
      if (i === active) {
        fill.append(svgNode(svgRoot, "rect", { x: 16, y, width: 2, height: 1, fill: "#EAF2FF" }),
          svgNode(svgRoot, "rect", { x: 27, y: y + liquidHeight - 1, width: 1, height: 1, fill: "#EAF2FF" }));
      }
      group.append(fill);
    }
    layers.append(group);
  }
  svgRoot.replaceChildren(style, glass, inside, cork, layers);
}
