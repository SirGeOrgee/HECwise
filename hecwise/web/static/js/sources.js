// Right-hand source panel: the evidence behind an answer, and an integrated document viewer.
// Everything shown comes from the server (stored evidence, authorized documents); nothing is generated here.
import { html, useState, useEffect, useRef, useStore, store, api, COLLECTIONS, fmt, toast } from "./lib.js";
import { Icon } from "./icons.js";
import { renderSource } from "./markdown.js";

const esc = s => s.replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

// Marks the cited passage inside the rendered page text. It works on the rendered text nodes, so
// the passage is found even when it runs across table cells; only text nodes are wrapped.
const plainWords = t => (t || "").replace(/<br\s*\/?>/gi, " ").replace(/<\/?[a-z][^>]*>/gi, " ")
  .replace(/[|*#`]+|-{3,}/g, " ").replace(/\s+/g, " ").trim().split(" ").filter(w => w.length > 1);
const rxEsc = w => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
function markPassage(root, passage) {
  const words = plainWords(passage);
  if (!root || words.length < 4) return;
  const nodes = []; let full = "";
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) { nodes.push([walker.currentNode, full.length]); full += walker.currentNode.nodeValue + " "; }
  let start = -1, end = -1;
  for (const n of [10, 6, 4]) {
    if (words.length < n) continue;
    const m = new RegExp(words.slice(0, n).map(rxEsc).join("\\s+")).exec(full);
    if (!m) continue;
    start = m.index;
    const tail = new RegExp(words.slice(-4).map(rxEsc).join("\\s+")).exec(full.slice(start));
    end = tail && tail.index < passage.length * 2 ? start + tail.index + tail[0].length : Math.min(full.length, start + passage.length);
    break;
  }
  if (start < 0) return;
  let first = null;
  for (const [node, off] of nodes) {
    const t = node.nodeValue, a = Math.max(start, off) - off, b = Math.min(end, off + t.length) - off;
    if (a >= b || !t.slice(a, b).trim() || /^(TABLE|THEAD|TBODY|TR)$/.test(node.parentNode.nodeName)) continue;
    const mark = document.createElement("mark");
    mark.textContent = t.slice(a, b);
    const frag = document.createDocumentFragment();
    if (a > 0) frag.append(t.slice(0, a));
    frag.append(mark);
    if (b < t.length) frag.append(t.slice(b));
    node.replaceWith(frag);
    first = first || mark;
  }
  if (first) first.scrollIntoView({ block: "center" });
}

// Attachments (user files of any format) stay plain text: escaped, passage marked.
function highlightPlain(pageText, passage) {
  const safe = esc(pageText || "");
  if (!passage) return safe;
  const words = passage.replace(/\s+/g, " ").trim().split(" ").filter(w => w.length > 1);
  for (const n of [10, 6, 4]) {
    if (words.length < n) continue;
    const m = new RegExp(words.slice(0, n).map(w => rxEsc(esc(w))).join("\\s+")).exec(safe);
    if (m) {
      const em = new RegExp(words.slice(-4).map(w => rxEsc(esc(w))).join("\\s+")).exec(safe.slice(m.index));
      const end = em && em.index < passage.length * 2 ? m.index + em.index + em[0].length : m.index + Math.min(safe.length - m.index, passage.length);
      return safe.slice(0, m.index) + "<mark>" + safe.slice(m.index, end) + "</mark>" + safe.slice(end);
    }
  }
  return safe;
}

// Page text as formatted Markdown (tables, lists, headings), with the cited passage marked.
function SourceText({ text, passage }) {
  const ref = useRef();
  useEffect(() => {
    if (!ref.current) return;
    ref.current.innerHTML = renderSource(text);
    if (passage) markPassage(ref.current, passage);
  }, [text, passage]);
  return html`<div class="src-md" ref=${ref}></div>`;
}

// Display-only clean-up of extracted text (markdown markers, stray tags, private-use glyphs from PDF fonts).
// The stored passage is unchanged.
export const cleanText = t => (t || "").replace(/<br\s*\/?>/gi, "\n").replace(/<\/?[a-z][^>]*>/gi, "")
  .replace(/^\s{0,3}#{1,6}\s+/gm, "").replace(/\*\*([^*]+)\*\*/g, "$1").replace(/\*\*/g, "")
  .replace(/[\uE000-\uF8FF\uFFFD]/g, "•").replace(/\n{3,}/g, "\n\n").trim();

const currentConv = () => { const r = store.get().route; return r.name === "c" ? r.parts[1] : null; };
export const DELETED_NOTE = "This attachment was deleted. The answer may still contain information that was derived from it.";
export const attIcon = kind => kind === "image" ? "image" : kind === "xlsx" || kind === "csv" ? "sheet" : "file";
export function openAttachment(att_id, page, passage) {
  const cid = currentConv(); if (!cid) return;
  store.set(st => ({ panel: { kind: "att", cid, att_id, page: page || 1, passage, back: st.panel && st.panel.kind === "sources" ? st.panel : null } }));
}

function SourceCard({ s, selected, onSelect }) {
  const coll = COLLECTIONS[s.collection] || {};
  if (s.kind === "attachment") return html`<div class=${"src-card" + (selected ? " sel" : "")} onClick=${onSelect} id=${"src-" + s.id}>
    <div class="top">
      <span class="cite att">${s.id}</span>
      <span class="badge att"><${Icon} name="lock" cls="sm" />Private attachment</span>
      ${s.media === "image" ? html`<span class="badge">image</span>` : s.page && html`<span class="badge">p. ${s.page}</span>`}
      ${s.unavailable && html`<span class="badge warn">deleted</span>`}
    </div>
    <div class="ttl">${s.title}</div>
    ${selected && s.unavailable && html`<div class="notice info" style="margin-top:8px"><${Icon} name="info" />${DELETED_NOTE}</div>`}
    ${selected && !s.unavailable && s.passage && s.media !== "image" && html`<div class="passage">${cleanText(s.passage)}</div>`}
    ${selected && !s.unavailable && html`<div class="src-actions">
      <button class="btn sm" onClick=${e => { e.stopPropagation(); openAttachment(s.doc_id, s.page, s.passage); }}><${Icon} name=${s.media === "image" ? "image" : "file"} cls="sm" />${s.media === "image" ? "View image" : `Open attachment${s.page ? ` at p. ${s.page}` : ""}`}</button>
    </div>`}
  </div>`;
  const openDoc = e => { e.stopPropagation(); store.set(st => ({ panel: { kind: "doc", doc_id: s.doc_id, page: s.page, passage: s.passage, back: st.panel } })); };
  return html`<div class=${"src-card" + (selected ? " sel" : "")} onClick=${onSelect} id=${"src-" + s.id}>
    <div class="top">
      <span class=${"cite " + (s.kind === "web" ? "web" : s.kind === "calc" ? "calc" : "")}>${s.id}</span>
      ${s.kind === "kb" && html`<span class="badge"><span class="coll-dot" style=${`--c:${coll.color}`}></span>${coll.label || s.collection}</span>`}
      ${s.kind === "kb" && html`<span class="badge">p. ${s.page}</span>`}
      ${s.kind === "web" && html`<span class="badge web"><${Icon} name="globe" cls="sm" />External web source</span>`}
      ${s.kind === "calc" && html`<span class="badge accent"><${Icon} name="calculator" cls="sm" />Deterministic calculation</span>`}
      ${s.derived && html`<span class="badge warn" data-tip="This page is image-only; its text is a model-generated description.">visual page</span>`}
    </div>
    ${s.kind === "kb" && html`<div class="ttl">${s.title}</div><div class="cit">${s.citation}</div>`}
    ${s.kind === "web" && html`<div class="ttl">${s.title || s.url}</div><div class="cit">${s.url}</div>`}
    ${selected && s.passage && html`<div class="passage src-md" dangerouslySetInnerHTML=${{ __html: renderSource(s.passage) }}></div>`}
    ${selected && html`<div class="src-actions">
      ${s.kind === "kb" && html`<button class="btn sm" onClick=${openDoc}><${Icon} name="file" cls="sm" />Open document at p. ${s.page}</button>`}
      ${s.kind === "web" && s.url && /^https?:/i.test(s.url) && html`<a class="btn sm" href=${s.url} target="_blank" rel="noopener noreferrer"><${Icon} name="external" cls="sm" />Open website</a>`}
      ${s.origin && s.origin !== "orchestrator" && html`<span class="badge">retrieved by ${s.origin === "research" ? "Research Agent" : s.origin}</span>`}
    </div>`}
  </div>`;
}

function SourcesList({ panel }) {
  const { msg, sel } = panel;
  const src = msg.sources || [];
  useEffect(() => { const el = document.getElementById("src-" + sel); if (el) el.scrollIntoView({ block: "nearest", behavior: "smooth" }); }, [sel]);
  const groups = [["attachment", "Your attachments (private)", "clip"], ["kb", "Internal course sources", "book"], ["web", "External web sources", "globe"], ["calc", "Calculations", "calculator"]];
  return html`<div class="panel-body">
    ${src.length === 0 && html`<div class="empty"><${Icon} name="book" /><b>No sources</b>This answer does not cite any source.</div>`}
    ${groups.map(([k, label, icon]) => {
      const items = src.filter(s => s.kind === k);
      if (!items.length) return null;
      return html`<div class="src-group"><${Icon} name=${icon} cls="sm" />${label} · ${items.length}</div>
        ${items.map(s => html`<${SourceCard} key=${s.id} s=${s} selected=${s.id === sel}
          onSelect=${() => store.set({ panel: { ...panel, sel: s.id } })} />`)}`;
    })}
    <p class="hint" style="margin-top:16px">${src.some(s => s.kind === "attachment") ? "Attachments are files you shared in this conversation; they stay private and are never added to the course knowledge base. " : ""}Internal sources are authorized course documents. External sources come from public web search and are only used when Web access is on.</p>
  </div>`;
}

function DocViewer({ panel, wide, setWide }) {
  const [meta, setMeta] = useState(null);
  const [err, setErr] = useState("");
  const [tab, setTab] = useState("pdf");
  const [page, setPage] = useState(panel.page || 1);
  const [pageText, setPageText] = useState(null);
  useEffect(() => {
    setMeta(null); setErr("");
    api(`/api/documents/${encodeURIComponent(panel.doc_id)}`).then(m => { setMeta(m); if (!m.has_file) setTab("text"); }).catch(e => setErr(e.message));
  }, [panel.doc_id]);
  useEffect(() => { setPage(panel.page || 1); }, [panel.page, panel.doc_id]);
  useEffect(() => {
    if (tab !== "text") return;
    setPageText(null);
    api(`/api/documents/${encodeURIComponent(panel.doc_id)}/pages/${page}`).then(setPageText).catch(e => setPageText({ text: e.message, error: true }));
  }, [tab, page, panel.doc_id]);
  if (err) return html`<div class="panel-body"><div class="notice bad"><${Icon} name="lock" />${err}</div></div>`;
  if (!meta) return html`<div class="panel-body"><div class="skeleton" style="height:22px;width:60%"></div><div class="skeleton" style="height:400px;margin-top:14px"></div></div>`;
  const total = meta.pages.length;
  const m = meta.metadata;
  const pageInfo = meta.pages.find(p => p.page === page);
  return html`<div class="viewer">
    <div style="padding:12px 18px 0">
      <div class="small muted">${(COLLECTIONS[meta.collection] || {}).label || meta.collection}${m.year ? ` · ${m.year}` : ""}${m.venue ? ` · ${m.venue}` : ""}</div>
      <div style="font:600 15px/1.35 var(--font-serif);margin-top:2px">${meta.title}</div>
      <div class="small muted">${(m.authors || []).join(", ")}</div>
      ${m.license_note && html`<div class="license"><${Icon} name="info" cls="sm" /> ${m.license_note}</div>`}
    </div>
    <div class="panel-tabs">
      ${meta.has_file && html`<button class=${tab === "pdf" ? "on" : ""} onClick=${() => setTab("pdf")}>PDF</button>`}
      <button class=${tab === "text" ? "on" : ""} onClick=${() => setTab("text")}>Page text</button>
    </div>
    <div class="pagebar">
      <button class="icon-btn" aria-label="Previous page" disabled=${page <= 1} onClick=${() => setPage(Math.max(1, page - 1))}><${Icon} name="chevron-left" cls="sm" /></button>
      Page <input class="input" type="number" min="1" max=${total} value=${page} onChange=${e => setPage(Math.min(total, Math.max(1, +e.target.value || 1)))} /> of ${total}
      <button class="icon-btn" aria-label="Next page" disabled=${page >= total} onClick=${() => setPage(Math.min(total, page + 1))}><${Icon} name="chevron-right" cls="sm" /></button>
      ${pageInfo && pageInfo.derived && html`<span class="badge warn" data-tip="Image-only page: the indexed text is a model-generated description.">visual page</span>`}
      <span style="flex:1"></span>
      <button class="icon-btn" aria-label=${wide ? "Narrow panel" : "Widen panel"} data-tip=${wide ? "Narrow" : "Widen"} onClick=${() => setWide(!wide)}><${Icon} name="sidebar" cls="sm" /></button>
    </div>
    ${tab === "pdf"
      ? html`<iframe key=${panel.doc_id + ":" + page} title=${"PDF: " + meta.title} src=${`/api/documents/${encodeURIComponent(panel.doc_id)}/file#page=${page}&view=FitH`}></iframe>`
      : html`<div class="pagetext">${!pageText ? html`<div class="skeleton" style="height:300px"></div>`
          : html`<${SourceText} text=${pageText.text} passage=${page === panel.page ? panel.passage : null} />`}</div>`}
  </div>`;
}

function AttachmentViewer({ panel, wide, setWide }) {
  const [meta, setMeta] = useState(null);
  const [err, setErr] = useState("");
  const [tab, setTab] = useState("preview");
  const [page, setPage] = useState(panel.page || 1);
  const [pageText, setPageText] = useState(null);
  const base = `/api/conversations/${encodeURIComponent(panel.cid)}/attachments/${encodeURIComponent(panel.att_id)}`;
  useEffect(() => {
    setMeta(null); setErr("");
    api(`/api/conversations/${encodeURIComponent(panel.cid)}/attachments`).then(r => {
      const m = (r.attachments || []).find(a => a.id === panel.att_id);
      if (!m) { setErr("Attachment not found."); return; }
      setMeta(m); setTab(m.deleted ? "none" : m.kind === "pdf" || m.kind === "image" ? "preview" : "text");
    }).catch(e => setErr(e.message));
  }, [panel.cid, panel.att_id]);
  useEffect(() => { setPage(panel.page || 1); }, [panel.page, panel.att_id]);
  useEffect(() => {
    if (tab !== "text" || !meta || meta.deleted) return;
    setPageText(null);
    api(`${base}/pages/${page}`).then(setPageText).catch(e => setPageText({ text: e.message, error: true }));
  }, [tab, page, meta]);
  if (err) return html`<div class="panel-body"><div class="notice bad"><${Icon} name="lock" />${err}</div></div>`;
  if (!meta) return html`<div class="panel-body"><div class="skeleton" style="height:22px;width:60%"></div><div class="skeleton" style="height:400px;margin-top:14px"></div></div>`;
  const total = meta.pages || 1;
  return html`<div class="viewer">
    <div style="padding:12px 18px 0">
      <div class="small muted"><span class="badge att"><${Icon} name="lock" cls="sm" />Private attachment</span> ${meta.ext.toUpperCase()} · ${fmt.kb(meta.size)}${meta.kind !== "image" ? ` · ${total} page${total === 1 ? "" : "s"}` : meta.width ? ` · ${meta.width}×${meta.height}` : ""}</div>
      <div style="font:600 15px/1.35 var(--font-serif);margin-top:4px;word-break:break-word">${meta.name}</div>
      ${(meta.warnings || []).map(w => html`<div class="license"><${Icon} name="info" cls="sm" /> ${w}</div>`)}
    </div>
    ${meta.deleted ? html`<div class="panel-body"><div class="notice info"><${Icon} name="info" />${DELETED_NOTE}</div></div>` : html`
    ${meta.kind !== "image" && html`<div class="panel-tabs">
      ${meta.kind === "pdf" && html`<button class=${tab === "preview" ? "on" : ""} onClick=${() => setTab("preview")}>PDF</button>`}
      <button class=${tab === "text" ? "on" : ""} onClick=${() => setTab("text")}>${meta.kind === "xlsx" ? "Sheet text" : "Extracted text"}</button>
    </div>`}
    ${meta.kind !== "image" && html`<div class="pagebar">
      <button class="icon-btn" aria-label="Previous page" disabled=${page <= 1} onClick=${() => setPage(Math.max(1, page - 1))}><${Icon} name="chevron-left" cls="sm" /></button>
      ${meta.kind === "xlsx" ? "Sheet" : "Page"} <input class="input" type="number" min="1" max=${total} value=${page} onChange=${e => setPage(Math.min(total, Math.max(1, +e.target.value || 1)))} /> of ${total}
      <button class="icon-btn" aria-label="Next page" disabled=${page >= total} onClick=${() => setPage(Math.min(total, page + 1))}><${Icon} name="chevron-right" cls="sm" /></button>
      <span style="flex:1"></span>
      <a class="icon-btn" aria-label="Download original" data-tip="Download original" href=${base + "/file"} download><${Icon} name="download" cls="sm" /></a>
      <button class="icon-btn" aria-label=${wide ? "Narrow panel" : "Widen panel"} data-tip=${wide ? "Narrow" : "Widen"} onClick=${() => setWide(!wide)}><${Icon} name="sidebar" cls="sm" /></button>
    </div>`}
    ${meta.kind === "image" ? html`<div class="att-image"><img src=${base + "/file"} alt=${meta.name} /></div>`
      : tab === "preview" ? html`<iframe key=${panel.att_id + ":" + page} title=${"Attachment: " + meta.name} src=${`${base}/file#page=${page}&view=FitH`}></iframe>`
      : html`<div class="pagetext">${!pageText ? html`<div class="skeleton" style="height:300px"></div>`
          : html`<div style="white-space:pre-wrap" dangerouslySetInnerHTML=${{ __html: highlightPlain(pageText.text, page === panel.page ? panel.passage : null) }}></div>`}</div>`}`}
  </div>`;
}

// All files attached to the current conversation, with removal.
function AttachmentList({ panel }) {
  const [items, setItems] = useState(null);
  const [busy, setBusy] = useState("");
  const load = () => api(`/api/conversations/${encodeURIComponent(panel.cid)}/attachments`).then(r => setItems(r.attachments || [])).catch(e => toast(e.message, "bad"));
  useEffect(() => { load(); }, [panel.cid, panel.nonce]);
  async function remove(a) {
    if (!confirm(`Delete “${a.name}”?\n\nThe original file, its extracted text and its stored passages are removed. Earlier answers stay in the conversation but may still contain information derived from this file.`)) return;
    setBusy(a.id);
    try { await api(`/api/conversations/${encodeURIComponent(panel.cid)}/attachments/${a.id}`, { method: "DELETE" }); toast("Attachment deleted"); load(); store.set({ attNonce: Date.now() }); }
    catch (e) { toast(e.message, "bad"); } finally { setBusy(""); }
  }
  const shown = (items || []).filter(a => !(a.deleted && a.turn == null));
  return html`<div class="panel-body">
    ${items === null && html`<div class="skeleton" style="height:120px"></div>`}
    ${items && !shown.length && html`<div class="empty"><${Icon} name="clip" /><b>No attachments</b>Files you attach in this conversation appear here.</div>`}
    ${shown.map(a => html`<div class=${"src-card" + (a.deleted ? " deleted" : "")} onClick=${() => !a.deleted && openAttachment(a.id, 1)}>
      <div class="top"><${Icon} name=${attIcon(a.kind)} cls="sm" /><span class="ttl" style="margin:0;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${a.name}</span>
        ${!a.deleted && html`<button class="icon-btn" aria-label=${"Delete " + a.name} data-tip="Delete" disabled=${busy === a.id} onClick=${e => { e.stopPropagation(); remove(a); }}><${Icon} name="trash" cls="sm" /></button>`}</div>
      <div class="cit">${a.ext.toUpperCase()} · ${fmt.kb(a.size)}${a.kind !== "image" ? ` · ${a.pages} page${a.pages === 1 ? "" : "s"}` : ""} · ${a.turn == null ? "not sent yet" : `sent with message ${a.turn + 1}`}</div>
      ${a.deleted && html`<div class="hint">${DELETED_NOTE}</div>`}
    </div>`)}
    <p class="hint" style="margin-top:16px">Attachments are private to this conversation and your account. They are never added to the shared course knowledge base. They are kept until you delete them or the conversation.</p>
  </div>`;
}

export function SourcePanel() {
  const panel = useStore(s => s.panel);
  const [wide, setWide] = useState(false);
  useEffect(() => { if (panel && panel.kind !== "doc" && panel.kind !== "att") setWide(false); }, [panel && panel.kind]);
  if (!panel) return null;
  const title = panel.kind === "doc" ? "Document viewer" : panel.kind === "att" ? "Your attachment" : panel.kind === "atts" ? "Attachments in this conversation" : "Sources";
  return html`<aside class=${"panel" + (wide ? " wide" : "")} aria-label=${title}>
    <div class="panel-head">
      ${panel.back && html`<button class="icon-btn" aria-label="Back to sources" onClick=${() => store.set({ panel: panel.back })}><${Icon} name="chevron-left" /></button>`}
      <h3>${title}</h3>
      <button class="icon-btn" aria-label="Close panel" onClick=${() => store.set({ panel: null })}><${Icon} name="x" /></button>
    </div>
    ${panel.kind === "doc" ? html`<${DocViewer} panel=${panel} wide=${wide} setWide=${setWide} />`
      : panel.kind === "att" ? html`<${AttachmentViewer} panel=${panel} wide=${wide} setWide=${setWide} />`
      : panel.kind === "atts" ? html`<${AttachmentList} panel=${panel} />`
      : html`<${SourcesList} panel=${panel} />`}
  </aside>`;
}
