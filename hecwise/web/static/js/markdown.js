// Answer rendering: Markdown -> sanitized HTML with clickable citations, KaTeX math,
// highlighted code and Mermaid diagrams. Model output is untrusted: everything goes
// through DOMPurify; links open in a new tab without referrer.
import { marked } from "../vendor/marked.esm.js";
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
  return DOMPurify.sanitize(renderMath(raw, store), { ADD_ATTR: ["target"], FORBID_TAGS: ["style", "form", "input"] });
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
    if (lang === "mermaid") {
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
  const boxes = el.querySelectorAll(".mermaid-box[data-src]");
  if (!boxes.length) return;
  try {
    const mermaid = await loadMermaid();
    const dark = document.documentElement.dataset.theme === "dark";
    mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme: dark ? "dark" : "neutral",
      fontFamily: "Inter, system-ui, sans-serif", flowchart: { curve: "basis", htmlLabels: false } });
    for (const box of boxes) {
      const src = box.dataset.src;
      delete box.dataset.src;
      try {
        const { svg } = await mermaid.render(`hwm${++mermaidSeq}`, src);
        box.innerHTML = DOMPurify.sanitize(svg, { USE_PROFILES: { svg: true, svgFilters: true } });
      } catch {
        box.innerHTML = "";
        const pre = document.createElement("pre");
        pre.textContent = src;
        box.appendChild(pre);
      }
    }
  } catch {
    boxes.forEach(b => { b.textContent = b.dataset.src || ""; });
  }
}
