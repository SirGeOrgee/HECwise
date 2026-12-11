// Right-hand source panel: the evidence behind an answer, and an integrated document viewer.
// Everything shown comes from the server (stored evidence, authorized documents); nothing is generated here.
import { html, useState, useEffect, useStore, store, api, COLLECTIONS } from "./lib.js";
import { Icon } from "./icons.js";

const esc = s => s.replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

function highlight(pageText, passage) {
  const safe = esc(pageText || "");
  if (!passage) return safe;
  const words = passage.replace(/\s+/g, " ").trim().split(" ").filter(w => w.length > 1);
  // locate the passage by its first words (whitespace-insensitive)
  for (const n of [10, 6, 4]) {
    if (words.length < n) continue;
    const pattern = words.slice(0, n).map(w => esc(w).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+");
    const m = new RegExp(pattern).exec(safe);
    if (m) {
      const endWords = words.slice(-4).map(w => esc(w).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+");
      const rest = safe.slice(m.index);
      const em = new RegExp(endWords).exec(rest);
      const end = em && em.index < passage.length * 2 ? m.index + em.index + em[0].length : m.index + Math.min(rest.length, passage.length);
      return safe.slice(0, m.index) + "<mark>" + safe.slice(m.index, end) + "</mark>" + safe.slice(end);
    }
  }
  return safe;
}

// Display-only clean-up of extracted text (markdown markers, stray tags, private-use glyphs from PDF fonts).
// The stored passage is unchanged.
export const cleanText = t => (t || "").replace(/<br\s*\/?>/gi, "\n").replace(/<\/?[a-z][^>]*>/gi, "")
  .replace(/^\s{0,3}#{1,6}\s+/gm, "").replace(/\*\*([^*]+)\*\*/g, "$1").replace(/\*\*/g, "")
  .replace(/[\uE000-\uF8FF\uFFFD]/g, "•").replace(/\n{3,}/g, "\n\n").trim();

function SourceCard({ s, selected, onSelect }) {
  const coll = COLLECTIONS[s.collection] || {};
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
    ${selected && s.passage && html`<div class="passage">${cleanText(s.passage)}</div>`}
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
  const groups = [["kb", "Internal course sources", "book"], ["web", "External web sources", "globe"], ["calc", "Calculations", "calculator"]];
  return html`<div class="panel-body">
    ${src.length === 0 && html`<div class="empty"><${Icon} name="book" /><b>No sources</b>This answer does not cite any source.</div>`}
    ${groups.map(([k, label, icon]) => {
      const items = src.filter(s => s.kind === k);
      if (!items.length) return null;
      return html`<div class="src-group"><${Icon} name=${icon} cls="sm" />${label} · ${items.length}</div>
        ${items.map(s => html`<${SourceCard} key=${s.id} s=${s} selected=${s.id === sel}
          onSelect=${() => store.set({ panel: { ...panel, sel: s.id } })} />`)}`;
    })}
    <p class="hint" style="margin-top:16px">Internal sources are authorized course documents. External sources come from public web search and are only used when Web access is on.</p>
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
          : html`<div style="white-space:pre-wrap" dangerouslySetInnerHTML=${{ __html: highlight(pageText.text, page === panel.page ? panel.passage : null) }}></div>`}</div>`}
  </div>`;
}

export function SourcePanel() {
  const panel = useStore(s => s.panel);
  const [wide, setWide] = useState(false);
  useEffect(() => { if (panel && panel.kind !== "doc") setWide(false); }, [panel && panel.kind]);
  if (!panel) return null;
  const title = panel.kind === "doc" ? "Document viewer" : "Sources";
  return html`<aside class=${"panel" + (wide ? " wide" : "")} aria-label=${title}>
    <div class="panel-head">
      ${panel.back && html`<button class="icon-btn" aria-label="Back to sources" onClick=${() => store.set({ panel: panel.back })}><${Icon} name="chevron-left" /></button>`}
      <h3>${title}</h3>
      <button class="icon-btn" aria-label="Close panel" onClick=${() => store.set({ panel: null })}><${Icon} name="x" /></button>
    </div>
    ${panel.kind === "doc" ? html`<${DocViewer} panel=${panel} wide=${wide} setWide=${setWide} />` : html`<${SourcesList} panel=${panel} />`}
  </aside>`;
}
