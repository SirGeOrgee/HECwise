// Answer rendering: Markdown -> sanitized HTML with clickable citations, KaTeX math,
// highlighted code and Mermaid diagrams. Model output is untrusted: everything goes
// through DOMPurify; links open in a new tab without referrer.
import { marked, Marked } from "../vendor/marked.esm.js";
import DOMPurify from "../vendor/purify.es.mjs";

const CITE_RX = /^\[((?:[EWCA]\d+)(?:\s*[,;]\s*[EWCA]\d+)*)\]/;

marked.use({
  gfm: true, breaks: false,
  extensions: [{
    name: "cite", level: "inline",
    start(src) { const i = src.search(/\[[EWCA]\d/); return i < 0 ? undefined : i; },
    tokenizer(src) {
      const m = CITE_RX.exec(src);
      if (m) return { type: "cite", raw: m[0], ids: m[1].split(/\s*[,;]\s*/) };
    },
    renderer(tok) {
      return tok.ids.map(id => `<button type="button" class="cite" data-cite="${id}">${id}</button>`).join("");
    },
  }],
});

DOMPurify.addHook("afterSanitizeAttributes", node => {
  if (node.tagName === "A" && node.getAttribute("href")) {
    const href = node.getAttribute("href");
    if (/^https?:/i.test(href)) { node.setAttribute("target", "_blank"); node.setAttribute("rel", "noopener noreferrer"); }
    else if (!href.startsWith("#")) node.removeAttribute("href");
  }
});

function protectMath(src) {
  const store = [];
  const put = (tex, display) => { store.push({ tex, display }); return `@@HWMATH${store.length - 1}@@`; };
  // never touch code fences / inline code
  const parts = src.split(/(```[\s\S]*?```|`[^`\n]*`)/g);
  const out = parts.map((p, i) => {
    if (i % 2 === 1) return p;
    return p
      .replace(/\$\$([\s\S]+?)\$\$/g, (_, t) => put(t, true))
      .replace(/\\\[([\s\S]+?)\\\]/g, (_, t) => put(t, true))
      .replace(/\\\(([\s\S]+?)\\\)/g, (_, t) => put(t, false));
  }).join("");
  return { text: out, store };
}

function renderMath(htmlStr, store) {
  return htmlStr.replace(/@@HWMATH(\d+)@@/g, (_, i) => {
    const m = store[+i];
    if (!m) return "";
    if (window.katex) {
      try { return window.katex.renderToString(m.tex, { displayMode: m.display, throwOnError: false, trust: false, strict: "ignore" }); }
      catch { /* fall through */ }
    }
    return `<code>${m.tex.replace(/[<>&]/g, c => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;" }[c]))}</code>`;
  });
}

export function renderMarkdown(src) {
  const { text, store } = protectMath(src || "");
  const raw = marked.parse(text);
  const out = DOMPurify.sanitize(renderMath(raw, store), { ADD_ATTR: ["target"], FORBID_TAGS: ["style", "form", "input"] });
  // the verification note the quality gate appends is a blockquote: give it its own style
  return out.replace(/<blockquote>(\s*<p><strong>Verification note:<\/strong>)/, '<blockquote class="vnote">$1');
}

// Course evidence (page text extracted from PDFs as Markdown): rendered for reading, never rewritten.
// A separate Marked instance (no citation extension, no math), line breaks kept as in the source, and
// the PDF's layout indentation is not turned into code blocks. Sanitized like answers; no images.
const sourceMd = new Marked({ gfm: true, breaks: true });
export function renderSource(src) {
  const text = (src || "").replace(/[-�]/g, "•")
    .split(/(```[\s\S]*?```)/g)
    .map((part, i) => i % 2 ? part : part.replace(/^[ \t]{4,}/gm, "   "))
    .join("");
  return DOMPurify.sanitize(sourceMd.parse(text), { ADD_ATTR: ["target"], FORBID_TAGS: ["style", "form", "input", "img"], FORBID_ATTR: ["style"] });
}

const MERMAID_START = /^\s*(?:flowchart|graph|sequenceDiagram|stateDiagram(?:-v2)?|classDiagram|erDiagram|gantt|journey|pie|mindmap|timeline|quadrantChart|gitGraph)\b/;
function isMermaid(lang, code) {
  if (lang) return lang.toLowerCase() === "mermaid";
  return MERMAID_START.test(code);   // an unlabelled fence that is clearly a diagram
}

let mermaidPromise = null;
function loadMermaid() {
  if (!mermaidPromise) {
    mermaidPromise = new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = "/static/vendor/mermaid.min.js";
      s.onload = () => resolve(window.mermaid);
      s.onerror = reject;
      document.head.appendChild(s);
    });
  }
  return mermaidPromise;
}

let mermaidSeq = 0;
// Post-process a rendered answer element (code highlighting, diagrams, copy buttons).
export async function enhance(el) {
  if (!el) return;
  el.querySelectorAll("pre > code").forEach(code => {
    const lang = (code.className.match(/language-([\w-]+)/) || [])[1];
    const pre = code.parentElement;
    if (isMermaid(lang, code.textContent)) {
      const box = document.createElement("div");
      box.className = "mermaid-box";
      box.dataset.src = code.textContent;
      box.textContent = "Rendering diagram…";
      pre.replaceWith(box);
      return;
    }
    if (window.hljs && !code.dataset.hl) {
      try { window.hljs.highlightElement(code); } catch { /* ignore */ }
      code.dataset.hl = "1";
    }
    if (!pre.querySelector(".copy-code")) {
      const b = document.createElement("button");
      b.className = "btn sm copy-code";
      b.type = "button";
      b.textContent = "Copy";
      b.onclick = () => navigator.clipboard.writeText(code.textContent).then(() => { b.textContent = "Copied"; setTimeout(() => b.textContent = "Copy", 1400); });
      pre.appendChild(b);
    }
  });
  const boxes = [...el.querySelectorAll(".mermaid-box[data-src]")];
  if (!boxes.length) return;
  boxes.forEach(box => { mermaidSources.set(box, box.dataset.src); delete box.dataset.src; });
  await renderBoxes(boxes);
}

// ------------------------------------------------------------------ Mermaid diagrams
// Rendering stays strict: securityLevel "strict", text labels only (no HTML in SVG) and the
// produced SVG is sanitized by DOMPurify before it reaches the page. Colours come from the
// HECwise theme; diagrams are re-rendered when the user switches between light and dark.
const mermaidSources = new WeakMap();   // box -> Mermaid source
const DISPLAY_SCALE = 0.85;             // natural display size
const MIN_FIT_SCALE = 0.65;             // a wide diagram shrinks to fit the column down to this; beyond, it scrolls
const fitObserver = typeof ResizeObserver === "function" ? new ResizeObserver(entries => entries.forEach(e => fitSvg(e.target))) : null;

function fitSvg(scroll) {
  const svg = scroll.querySelector("svg");
  const vb = svg && svg.viewBox && svg.viewBox.baseVal;
  if (!vb || !vb.width || !scroll.clientWidth) return;
  const avail = scroll.clientWidth - 8;
  sizeSvg(svg, Math.max(MIN_FIT_SCALE, Math.min(DISPLAY_SCALE, avail / vb.width)));
}
let renderQueue = Promise.resolve();

function cssVar(name, fallback) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return /^#[0-9a-f]{3,8}$/i.test(v) ? v : fallback;
}

function mermaidConfig() {
  const dark = document.documentElement.dataset.theme === "dark";
  const surface = cssVar("--surface", dark ? "#101b30" : "#ffffff");
  const ink = cssVar("--ink", dark ? "#e7ecf4" : "#142039");
  return {
    // htmlLabels must be false at the root: this Mermaid version ignores the flowchart-level flag
    // and would emit <foreignObject> labels, which DOMPurify strips (blank nodes).
    startOnLoad: false, securityLevel: "strict", theme: "base", darkMode: dark, htmlLabels: false,
    fontFamily: "Inter, system-ui, 'Segoe UI', sans-serif", fontSize: 15,
    flowchart: { curve: "basis", htmlLabels: false, padding: 12, nodeSpacing: 40, rankSpacing: 46 },
    themeVariables: {
      background: surface, mainBkg: cssVar("--primary-soft", dark ? "#1a2945" : "#e8edf6"),
      primaryColor: cssVar("--primary-soft", dark ? "#1a2945" : "#e8edf6"),
      primaryBorderColor: cssVar("--navy-2", dark ? "#a9c3f0" : "#1e3d72"),
      primaryTextColor: ink, textColor: ink, nodeTextColor: ink,
      secondaryColor: cssVar("--accent-soft", dark ? "#2a2516" : "#f4ecdc"),
      tertiaryColor: cssVar("--surface-2", dark ? "#132038" : "#faf9f6"),
      lineColor: cssVar("--ink-2", dark ? "#aab5c7" : "#47536a"),
      clusterBkg: cssVar("--surface-2", dark ? "#132038" : "#faf9f6"),
      clusterBorder: cssVar("--line-strong", dark ? "#2b3a57" : "#d2cdc0"),
      edgeLabelBackground: surface, titleColor: ink, fontSize: "16px",
    },
  };
}

// Decisions (diamonds) take the brass accent so branches stand out in both themes.
function styleDecisions(svg) {
  const fill = cssVar("--accent-soft", "#f4ecdc"), stroke = cssVar("--accent", "#a8823f");
  svg.querySelectorAll("g.node polygon").forEach(p => { p.style.fill = fill; p.style.stroke = stroke; });
}

function sizeSvg(svg, scale) {
  const vb = svg.viewBox && svg.viewBox.baseVal;
  if (!vb || !vb.width) return;
  svg.removeAttribute("width"); svg.removeAttribute("height");
  svg.style.maxWidth = "none";
  svg.style.width = `${Math.round(vb.width * scale)}px`;
  svg.style.height = `${Math.round(vb.height * scale)}px`;
}

function button(label, title, onClick) {
  const b = document.createElement("button");
  b.type = "button"; b.className = "btn sm"; b.textContent = label; b.title = title; b.setAttribute("aria-label", title);
  b.onclick = onClick;
  return b;
}

function copyButton(text) {
  const b = button("Copy", "Copy the Mermaid source", () =>
    navigator.clipboard.writeText(text).then(() => { b.textContent = "Copied"; setTimeout(() => b.textContent = "Copy", 1400); }));
  return b;
}

function showFallback(box, src) {
  box.innerHTML = "";
  box.classList.add("failed");
  const head = document.createElement("div");
  head.className = "mermaid-note";
  head.textContent = "This diagram could not be displayed (invalid Mermaid syntax). Source:";
  const pre = document.createElement("pre");
  pre.textContent = src;
  const copy = copyButton(src);
  copy.classList.add("copy-code");
  pre.appendChild(copy);
  box.append(head, pre);
}

// Model output is untrusted: tag-like text in a diagram (e.g. a label "<img onerror=…>") is turned into
// literal text before Mermaid parses it, so no HTML element is ever created from it, not even while
// Mermaid measures labels. <br> (line break) and arrows such as <--> or <<interface>> are kept.
function neutralizeTags(src) {
  return src.replace(/(?<!<)<(?!br\s*\/?>)(\/?[a-z][^<>\n]*>)/gi, "#lt;$1");
}

async function renderBoxes(boxes) {
  const job = async () => {
    let mermaid;
    try { mermaid = await loadMermaid(); } catch { boxes.forEach(b => showFallback(b, mermaidSources.get(b) || "")); return; }
    mermaid.initialize(mermaidConfig());
    for (const box of boxes) {
      const src = mermaidSources.get(box);
      if (src == null || !box.isConnected) continue;
      const id = `hwm${++mermaidSeq}`;
      try {
        const { svg } = await mermaid.render(id, neutralizeTags(src));
        const clean = DOMPurify.sanitize(svg, { USE_PROFILES: { svg: true, svgFilters: true } });
        box.classList.remove("failed");
        const previous = box.querySelector(".mermaid-scroll");
        if (previous && fitObserver) fitObserver.unobserve(previous);
        box.innerHTML = "";
        const scroll = document.createElement("div");
        scroll.className = "mermaid-scroll";
        scroll.innerHTML = clean;
        const el = scroll.querySelector("svg");
        if (!el) throw new Error("no svg");
        styleDecisions(el);
        sizeSvg(el, DISPLAY_SCALE);
        const bar = document.createElement("div");
        bar.className = "mermaid-bar";
        bar.append(button("Expand", "Open the diagram full screen", () => openViewer(box)),
          button("SVG", "Download as SVG", () => downloadSvg(el)),
          button("PNG", "Download as PNG", () => downloadPng(el)));
        box.append(bar, scroll);
        fitSvg(scroll);
        if (fitObserver) fitObserver.observe(scroll);
      } catch {
        // Mermaid leaves its error graphic in <body> when parsing fails: remove it.
        for (const leftover of [id, `d${id}`]) document.getElementById(leftover)?.remove();
        showFallback(box, src);
      }
    }
  };
  renderQueue = renderQueue.then(job, job);
  return renderQueue;
}

// Re-render diagrams with the new colours when the theme changes.
new MutationObserver(() => {
  const boxes = [...document.querySelectorAll(".mermaid-box")].filter(b => mermaidSources.has(b));
  if (boxes.length) renderBoxes(boxes);
}).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

// ------------------------------------------------------------------ export
function exportableSvg(svg) {
  const vb = svg.viewBox.baseVal;
  const clone = svg.cloneNode(true);
  clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  clone.setAttribute("width", Math.round(vb.width));
  clone.setAttribute("height", Math.round(vb.height));
  clone.removeAttribute("style");
  const bg = document.createElementNS("http://www.w3.org/2000/svg", "rect");
  bg.setAttribute("x", vb.x); bg.setAttribute("y", vb.y);
  bg.setAttribute("width", vb.width); bg.setAttribute("height", vb.height);
  bg.setAttribute("fill", cssVar("--surface", "#ffffff"));
  clone.insertBefore(bg, clone.firstChild);
  return { text: new XMLSerializer().serializeToString(clone), width: vb.width, height: vb.height };
}

function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function downloadSvg(svg) {
  saveBlob(new Blob([exportableSvg(svg).text], { type: "image/svg+xml" }), "hecwise-diagram.svg");
}

function downloadPng(svg) {
  const { text, width, height } = exportableSvg(svg);
  const url = URL.createObjectURL(new Blob([text], { type: "image/svg+xml" }));
  const img = new Image();
  img.onload = () => {
    const k = 2;
    const canvas = document.createElement("canvas");
    canvas.width = Math.ceil(width * k); canvas.height = Math.ceil(height * k);
    const ctx = canvas.getContext("2d");
    ctx.scale(k, k);
    ctx.drawImage(img, 0, 0, width, height);
    URL.revokeObjectURL(url);
    canvas.toBlob(b => b && saveBlob(b, "hecwise-diagram.png"), "image/png");
  };
  img.onerror = () => URL.revokeObjectURL(url);
  img.src = url;
}

// ------------------------------------------------------------------ full-screen viewer
function openViewer(box) {
  const src = box.querySelector(".mermaid-scroll svg");
  if (!src) return;
  const vb = src.viewBox.baseVal;
  const overlay = document.createElement("div");
  overlay.className = "overlay mermaid-overlay";
  const panel = document.createElement("div");
  panel.className = "mermaid-viewer";
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", "Diagram");
  const stage = document.createElement("div");
  stage.className = "mermaid-stage";
  const svg = src.cloneNode(true);
  stage.appendChild(svg);
  let zoom = 1;
  const apply = () => sizeSvg(svg, zoom);
  const fit = () => {
    const w = stage.clientWidth - 32, h = stage.clientHeight - 32;
    zoom = Math.max(0.2, Math.min(2.5, w / vb.width, h / vb.height));
    apply();
  };
  const close = () => { overlay.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = e => { if (e.key === "Escape") close(); };
  const bar = document.createElement("div");
  bar.className = "mermaid-bar";
  bar.append(button("−", "Zoom out", () => { zoom = Math.max(0.2, zoom / 1.25); apply(); }),
    button("Fit", "Fit to screen", fit),
    button("+", "Zoom in", () => { zoom = Math.min(4, zoom * 1.25); apply(); }),
    button("SVG", "Download as SVG", () => downloadSvg(src)),
    button("PNG", "Download as PNG", () => downloadPng(src)),
    button("Close", "Close (Esc)", close));
  panel.append(bar, stage);
  overlay.appendChild(panel);
  overlay.addEventListener("click", e => { if (e.target === overlay) close(); });
  document.addEventListener("keydown", onKey);
  document.body.appendChild(overlay);
  fit();
}
