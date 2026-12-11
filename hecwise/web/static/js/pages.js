// Student-facing pages: Prompt Library, Knowledge Base, Skills & Capabilities, Settings.
import { html, useState, useEffect, useMemo, useRef, useStore, store, api, go, toast, fmt, COLLECTIONS, QUALITY } from "./lib.js";
import { Icon } from "./icons.js";
import { applyTheme, savePrefs } from "./actions.js";
import { BarList } from "./charts.js";

export function launch(text, send = false) {
  store.set({ composeDraft: { text, send }, newChatNonce: Date.now() });
  go("#/");
}

const PH_RX = /\[([^\]\n]{2,90})\]/g;
const withPlaceholders = t => {
  const out = []; let last = 0;
  t.replace(PH_RX, (m, inner, idx) => { out.push(t.slice(last, idx)); out.push(html`<span class="ph">[${inner}]</span>`); last = idx + m.length; return m; });
  out.push(t.slice(last));
  return out;
};

// ------------------------------------------------------------------ prompt library
function PromptModal({ p, onClose }) {
  const [text, setText] = useState(p.template);
  const remaining = (text.match(PH_RX) || []).length;
  return html`<div class="overlay" onClick=${e => e.target === e.currentTarget && onClose()}>
    <div class="modal wide" role="dialog" aria-modal="true" aria-label=${p.title}>
      <div class="modal-head"><div><h2>${p.title}</h2><p>${p.description}</p></div>
        <button class="icon-btn" aria-label="Close" onClick=${onClose}><${Icon} name="x" /></button></div>
      <div class="modal-body">
        <div class="field"><label for="tpl">Prompt — replace the text in [brackets]</label>
          <textarea id="tpl" class="textarea" style="min-height:170px" value=${text} onInput=${e => setText(e.target.value)} autofocus></textarea></div>
        ${remaining > 0 ? html`<div class="notice warn"><${Icon} name="edit" />${remaining} placeholder${remaining > 1 ? "s" : ""} still to replace (shown in [brackets]).</div>`
          : html`<div class="notice good"><${Icon} name="check" />Ready to send.</div>`}
        ${p.skill && html`<p class="hint" style="margin-top:12px">Usually handled with the <b>${p.skill}</b> skill — HECwise still chooses its methods automatically.</p>`}
      </div>
      <div class="modal-foot">
        <button class="btn" onClick=${() => { onClose(); launch(text, false); }}>Edit in composer</button>
        <button class="btn primary" disabled=${!text.trim()} onClick=${() => { onClose(); launch(text, true); }}><${Icon} name="send" cls="sm" />Start conversation</button>
      </div>
    </div></div>`;
}

export function LibraryPage() {
  const [data, setData] = useState(null);
  const [cat, setCat] = useState(null);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(null);
  useEffect(() => { api("/api/prompts").then(d => { setData(d); setCat(d.categories[0] && d.categories[0].id); }).catch(e => toast(e.message, "bad")); }, []);
  if (!data) return html`<div class="view"><div class="page"><div class="skeleton" style="height:300px"></div></div></div>`;
  const ql = q.trim().toLowerCase();
  const matches = ql ? data.categories.flatMap(c => c.prompts.filter(p => (p.title + p.description + p.template).toLowerCase().includes(ql)).map(p => ({ ...p, cat: c }))) : null;
  const current = data.categories.find(c => c.id === cat) || data.categories[0];
  const card = p => html`<div class="prompt-card" key=${p.id} onClick=${() => setOpen(p)} tabindex="0" role="button"
    onKeyDown=${e => e.key === "Enter" && setOpen(p)}><b>${p.title}</b><p>${p.description}</p><div class="tpl">${withPlaceholders(p.template)}</div></div>`;
  return html`<div class="view"><div class="page">
    <div class="page-head"><div><div class="eyebrow">Prompt Library</div><h1>Start from a proven prompt</h1>
      <p>Ready-to-use prompts for the course's typical tasks. Pick one, replace the placeholders, and launch — no prompt engineering needed.</p></div>
      <div class="searchbox"><${Icon} name="search" /><input class="input" placeholder="Search prompts" value=${q} onInput=${e => setQ(e.target.value)} /></div></div>
    ${matches ? html`<div class="grid c3">${matches.length ? matches.map(card) : html`<div class="empty"><b>No prompt found</b>Try other words.</div>`}</div>`
      : html`<div class="lib">
        <nav class="lib-cats">${data.categories.map(c => html`<button class=${c.id === current.id ? "on" : ""} onClick=${() => setCat(c.id)}>
          <${Icon} name=${c.icon} cls="sm" />${c.title}<span class="n">${c.prompts.length}</span></button>`)}</nav>
        <div>
          <div class="cat-head"><span class="ic"><${Icon} name=${current.icon} /></span><div><h2>${current.title}</h2><p>${current.description}</p></div></div>
          <div class="grid c2">${current.prompts.map(card)}</div>
        </div></div>`}
    ${open && html`<${PromptModal} p=${open} onClose=${() => setOpen(null)} />`}
  </div></div>`;
}

// ------------------------------------------------------------------ knowledge base
function DocDrawer({ doc, onClose }) {
  return html`<div class="overlay" onClick=${e => e.target === e.currentTarget && onClose()}>
    <div class="modal" role="dialog" aria-modal="true" aria-label=${doc.title}>
      <div class="modal-head"><div><div class="small muted"><span class="coll-dot" style=${`--c:${(COLLECTIONS[doc.collection] || {}).color}`}></span>
        ${(COLLECTIONS[doc.collection] || {}).label}</div><h2 style="margin-top:4px">${doc.title}</h2>
        <p>${doc.authors.join(", ")}${doc.year ? ` (${doc.year})` : ""}${doc.venue ? ` — ${doc.venue}` : ""}</p></div>
        <button class="icon-btn" aria-label="Close" onClick=${onClose}><${Icon} name="x" /></button></div>
      <div class="modal-body">
        <dl class="kv" style="font-size:13.5px">
          <dt>Type</dt><dd>${doc.doc_type || "–"}</dd><dt>Language</dt><dd>${(doc.language || "").toUpperCase()}</dd>
          <dt>Pages</dt><dd>${doc.pages}</dd><dt>Indexed passages</dt><dd>${doc.chunks}</dd><dt>Citation</dt><dd>${doc.citation}</dd>
        </dl>
        ${doc.topics.length > 0 && html`<div class="label" style="margin:14px 0 6px">Topics</div>
          <div style="display:flex;gap:6px;flex-wrap:wrap">${doc.topics.map(t => html`<span class="badge">${t}</span>`)}</div>`}
        ${doc.license_note && html`<div class="license"><${Icon} name="info" cls="sm" /> ${doc.license_note}</div>`}
      </div>
      <div class="modal-foot">
        <button class="btn" onClick=${() => { onClose(); launch(`Give me a structured overview of “${doc.title}” and its key points, with page references.`, true); }}><${Icon} name="chat" cls="sm" />Ask about it</button>
        <button class="btn primary" onClick=${() => { onClose(); store.set({ panel: { kind: "doc", doc_id: doc.doc_id, page: 1 } }); }}><${Icon} name="file" cls="sm" />Open document</button>
      </div></div></div>`;
}

function Catalog() {
  const [data, setData] = useState(null);
  const [q, setQ] = useState(""); const [coll, setColl] = useState("all"); const [open, setOpen] = useState(null);
  useEffect(() => { api("/api/documents").then(setData).catch(e => toast(e.message, "bad")); }, []);
  if (!data) return html`<div class="grid c3">${[1, 2, 3, 4, 5, 6].map(() => html`<div class="skeleton" style="height:150px"></div>`)}</div>`;
  const ql = q.trim().toLowerCase();
  const docs = data.documents.filter(d => (coll === "all" || d.collection === coll) &&
    (!ql || [d.title, d.authors.join(" "), d.topics.join(" "), d.venue || ""].join(" ").toLowerCase().includes(ql)));
  const counts = data.documents.reduce((a, d) => (a[d.collection] = (a[d.collection] || 0) + 1, a), {});
  return html`<div>
    <div class="toolbar">
      <div class="searchbox"><${Icon} name="search" /><input class="input" placeholder="Search title, author, topic…" value=${q} onInput=${e => setQ(e.target.value)} /></div>
      <button class=${"chip" + (coll === "all" ? " on" : "")} onClick=${() => setColl("all")}>All · ${data.documents.length}</button>
      ${data.collections.filter(c => counts[c]).map(c => html`<button class=${"chip" + (coll === c ? " on" : "")} onClick=${() => setColl(c)}>
        <span class="dot" style=${`background:${COLLECTIONS[c].color}`}></span>${COLLECTIONS[c].label} · ${counts[c]}</button>`)}
    </div>
    ${docs.length === 0 ? html`<div class="empty"><${Icon} name="search" /><b>No document matches</b>Try another search or collection.</div>`
      : html`<div class="grid c3">${docs.map(d => html`<div class="doc-card" key=${d.doc_id} style=${`--c:${COLLECTIONS[d.collection].color}`}
          onClick=${() => setOpen(d)} tabindex="0" role="button" onKeyDown=${e => e.key === "Enter" && setOpen(d)}>
          <div class="small muted" style="display:flex;align-items:center;gap:6px"><span class="coll-dot" style=${`--c:${COLLECTIONS[d.collection].color}`}></span>${COLLECTIONS[d.collection].label}</div>
          <div class="ttl">${d.title}</div>
          <div class="by">${d.authors.slice(0, 3).join(", ")}${d.authors.length > 3 ? " et al." : ""}${d.year ? ` · ${d.year}` : ""}</div>
          <div class="tags">${d.topics.slice(0, 3).map(t => html`<span>${t}</span>`)}</div>
          <div class="foot"><span>${d.pages} pages</span><span>${(d.language || "").toUpperCase()}</span>${d.license_note && html`<span title=${d.license_note}>licence note</span>`}</div>
        </div>`)}</div>`}
    <p class="hint" style="margin-top:18px"><${Icon} name="lock" cls="sm" /> Only documents authorized for this course are listed. Restricted materials are never indexed or shown.</p>
    ${open && html`<${DocDrawer} doc=${open} onClose=${() => setOpen(null)} />`}
  </div>`;
}

function layout(nodes, edges, w, h) {
  const idx = Object.fromEntries(nodes.map((n, i) => [n.id, i]));
  const P = nodes.map((n, i) => ({ x: w / 2 + Math.cos(i * 2.4) * (120 + (i % 7) * 30), y: h / 2 + Math.sin(i * 2.4) * (100 + (i % 5) * 26), vx: 0, vy: 0 }));
  const E = edges.map(e => [idx[e.source], idx[e.target]]).filter(([a, b]) => a != null && b != null);
  for (let it = 0; it < 420; it++) {
    const k = 1 - it / 420;
    for (let i = 0; i < P.length; i++) for (let j = i + 1; j < P.length; j++) {
      let dx = P[j].x - P[i].x, dy = P[j].y - P[i].y; const d2 = dx * dx + dy * dy + 0.01; const d = Math.sqrt(d2);
      const f = 9000 / d2; dx /= d; dy /= d;
      P[i].vx -= f * dx; P[i].vy -= f * dy; P[j].vx += f * dx; P[j].vy += f * dy;
    }
    for (const [a, b] of E) {
      const dx = P[b].x - P[a].x, dy = P[b].y - P[a].y; const d = Math.sqrt(dx * dx + dy * dy) + 0.01;
      const f = (d - 120) * 0.03; P[a].vx += f * dx / d; P[a].vy += f * dy / d; P[b].vx -= f * dx / d; P[b].vy -= f * dy / d;
    }
    for (const p of P) {
      p.vx += (w / 2 - p.x) * 0.004; p.vy += (h / 2 - p.y) * 0.004;
      p.x += Math.max(-12, Math.min(12, p.vx)) * k; p.y += Math.max(-12, Math.min(12, p.vy)) * k; p.vx *= 0.5; p.vy *= 0.5;
    }
  }
  // Fit into the canvas, leaving room for labels on the right and the legend at the bottom.
  const xs = P.map(p => p.x), ys = P.map(p => p.y);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
  const sx = (w - 230) / Math.max(1, x1 - x0), sy = (h - 90) / Math.max(1, y1 - y0);
  return P.map(p => ({ x: 30 + (p.x - x0) * sx, y: 28 + (p.y - y0) * sy }));
}

function KnowledgeMap() {
  const [data, setData] = useState(null);
  const [sel, setSel] = useState(null);
  const [hover, setHover] = useState(null);
  const [view, setView] = useState({ x: 0, y: 0, k: 1 });
  const drag = useRef(null);
  useEffect(() => { api("/api/knowledge-map").then(setData).catch(e => toast(e.message, "bad")); }, []);
  const W = 1200, H = 720;
  const pos = useMemo(() => data ? layout(data.nodes, data.edges, W, H) : [], [data]);
  if (!data) return html`<div class="skeleton" style="height:640px"></div>`;
  if (!data.nodes.length) return html`<div class="empty"><b>No data yet</b>The knowledge base is empty.</div>`;
  const idx = Object.fromEntries(data.nodes.map((n, i) => [n.id, i]));
  const neighbors = sel ? new Set(data.edges.filter(e => e.source === sel || e.target === sel).flatMap(e => [e.source, e.target])) : null;
  const color = n => n.type === "document" ? (COLLECTIONS[n.collection] || {}).color || "var(--ink-3)" : n.type === "skill" ? "var(--accent)" : "var(--primary)";
  const selNode = sel && data.nodes[idx[sel]];
  // Greedy label placement: skills, then documents, then topics; a label that would overlap one
  // already placed is hidden (it reappears on hover, selection or when its neighbour is selected).
  const shown = new Set();
  { const boxes = [], rank = { skill: 0, document: 1, concept: 2 };
    const order = data.nodes.map((n, i) => i).sort((a, b) => rank[data.nodes[a].type] - rank[data.nodes[b].type]);
    for (const i of order) {
      const n = data.nodes[i], p = pos[i], len = Math.min(34, n.label.length);
      const bx = { x0: p.x + 10, x1: p.x + 14 + len * 6.1, y0: p.y - 8, y1: p.y + 7 };
      if (!boxes.some(o => bx.x0 < o.x1 && bx.x1 > o.x0 && bx.y0 < o.y1 && bx.y1 > o.y0)) { boxes.push(bx); shown.add(n.id); }
    } }
  const linked = sel ? data.nodes.filter(n => neighbors.has(n.id) && n.id !== sel) : [];
  return html`<div class="kmap">
    <svg viewBox=${`0 0 ${W} ${H}`} role="img" aria-label="Knowledge map of documents, shared topics and skills"
      onWheel=${e => { e.preventDefault(); setView(v => ({ ...v, k: Math.min(2.5, Math.max(0.5, v.k * (e.deltaY < 0 ? 1.1 : 0.9))) })); }}
      onPointerDown=${e => { if (e.target.tagName === "svg") drag.current = { x: e.clientX, y: e.clientY, v: view }; }}
      onPointerMove=${e => { if (drag.current) { const d = drag.current; setView({ ...d.v, x: d.v.x + (e.clientX - d.x), y: d.v.y + (e.clientY - d.y) }); } }}
      onPointerUp=${() => drag.current = null} onPointerLeave=${() => drag.current = null}>
      <g transform=${`translate(${view.x} ${view.y}) translate(${W / 2} ${H / 2}) scale(${view.k}) translate(${-W / 2} ${-H / 2})`}>
        ${data.edges.map(e => { const a = pos[idx[e.source]], b = pos[idx[e.target]]; if (!a || !b) return null;
          const on = sel && (e.source === sel || e.target === sel);
          return html`<line x1=${a.x} y1=${a.y} x2=${b.x} y2=${b.y} stroke=${on ? "var(--accent)" : "var(--line-strong)"} stroke-width=${on ? 1.8 : 1}
            stroke-dasharray=${e.kind === "draws_on" ? "4 3" : null} opacity=${sel && !on ? 0.25 : 0.9} />`; })}
        ${data.nodes.map((n, i) => { const p = pos[i]; const dim = sel && !neighbors.has(n.id);
          const r = n.type === "document" ? 8 : n.type === "skill" ? 9 : 5 + Math.min(5, n.weight || 0);
          return html`<g transform=${`translate(${p.x} ${p.y})`} style="cursor:pointer" opacity=${dim ? 0.25 : 1} onClick=${() => setSel(sel === n.id ? null : n.id)}
            onPointerEnter=${() => setHover(n.id)} onPointerLeave=${() => setHover(h => h === n.id ? null : h)}><title>${n.label}</title>
            ${n.type === "skill" ? html`<rect x=${-r} y=${-r} width=${2 * r} height=${2 * r} rx="3" fill=${color(n)} stroke="var(--surface)" stroke-width="2" />`
              : html`<circle r=${r} fill=${n.type === "concept" ? "var(--surface)" : color(n)} stroke=${n.type === "concept" ? color(n) : "var(--surface)"} stroke-width="2" />`}
            ${(shown.has(n.id) || hover === n.id || (sel && neighbors.has(n.id))) && html`<text x=${r + 5} y="4" font-size=${n.type === "concept" ? 11 : 11.5} fill="var(--ink-2)" font-weight=${n.type === "skill" ? 600 : 450}
              style="paint-order:stroke;stroke:var(--surface);stroke-width:3px">${n.label.length > 34 ? n.label.slice(0, 32) + "…" : n.label}</text>`}</g>`; })}
      </g></svg>
    <div class="legend"><span><svg width="12" height="12"><circle cx="6" cy="6" r="5" fill="var(--s1)" /></svg>Document</span>
      <span><svg width="12" height="12"><circle cx="6" cy="6" r="4.5" fill="none" stroke="var(--primary)" stroke-width="2" /></svg>Shared topic</span>
      <span><svg width="12" height="12"><rect x="1" y="1" width="10" height="10" rx="2" fill="var(--accent)" /></svg>Skill (dashed: draws on)</span></div>
    ${selNode && html`<div class="info"><div class="small muted">${selNode.type === "document" ? "Document" : selNode.type === "skill" ? "Skill" : "Topic shared by several documents"}</div>
      <b style="display:block;margin:2px 0 8px">${selNode.label}</b>
      <div class="small muted" style="margin-bottom:6px">Connected to ${linked.length}:</div>
      <div style="display:grid;gap:3px;max-height:220px;overflow:auto">${linked.map(n => html`<a href="javascript:void 0" onClick=${() => setSel(n.id)}>${n.label}</a>`)}</div>
      ${selNode.type === "document" && html`<button class="btn sm" style="margin-top:10px" onClick=${() => store.set({ panel: { kind: "doc", doc_id: selNode.doc_id, page: 1 } })}>Open document</button>`}
      ${selNode.type === "concept" && html`<button class="btn sm" style="margin-top:10px" onClick=${() => launch(`What do the course materials say about ${selNode.label}?`, true)}>Ask HECwise</button>`}
    </div>`}
  </div>`;
}

export function KnowledgePage({ tab }) {
  return html`<div class="view"><div class="page">
    <div class="page-head"><div><div class="eyebrow">Knowledge Base</div><h1>Course knowledge</h1>
      <p>The authorized documents HECwise searches: slides, academic readings, methodologies, examples and case materials.</p></div></div>
    <div class="tabs"><button class=${tab !== "map" ? "on" : ""} onClick=${() => go("#/kb")}>Catalogue</button>
      <button class=${tab === "map" ? "on" : ""} onClick=${() => go("#/kb/map")}>Knowledge map</button></div>
    ${tab === "map" ? html`<p class="hint" style="margin:-6px 0 12px">Built only from real metadata: each document's curated topics and the sources each skill draws on. Click a node to explore; drag to pan, scroll to zoom.</p><${KnowledgeMap} />` : html`<${Catalog} />`}
  </div></div>`;
}

// ------------------------------------------------------------------ skills
export function SkillsPage() {
  const [skills, setSkills] = useState(null);
  useEffect(() => { api("/api/skills").then(setSkills).catch(e => toast(e.message, "bad")); }, []);
  return html`<div class="view"><div class="page">
    <div class="page-head"><div><div class="eyebrow">Skills & Capabilities</div><h1>What HECwise can do</h1>
      <p>Each skill is a method HECwise loads when your request needs it. You never have to choose one: the orchestrator selects and combines them automatically. Use the examples to get started.</p></div></div>
    ${!skills ? html`<div class="grid c3">${[1, 2, 3].map(() => html`<div class="skeleton" style="height:260px"></div>`)}</div>`
      : html`<div class="grid c3">${skills.map(s => html`<div class="skill-card" key=${s.name}>
        <div style="display:flex;justify-content:space-between;gap:8px;align-items:flex-start"><h3>${s.title}</h3>
          <span class=${"badge " + (s.used_by === "Orchestrator" ? "info" : "accent")}>${s.used_by}</span></div>
        <p class="purpose">${s.purpose}</p>
        ${s.use_cases.length > 0 && html`<div><div class="label" style="margin-bottom:4px">Typical uses</div><ul>${s.use_cases.map(u => html`<li>${u}</li>`)}</ul></div>`}
        ${s.methods.length > 0 && html`<div><div class="label" style="margin-bottom:6px">Methods</div><div class="methods">${s.methods.map(m => html`<span>${m}</span>`)}</div></div>`}
        ${s.examples.length > 0 && html`<div><div class="label">Try it</div>${s.examples.map(ex => html`<button class="ex" onClick=${() => launch(ex, true)}>“${ex}”</button>`)}</div>`}
        ${s.sources.length > 0 && html`<div class="small muted" style="margin-top:auto">Grounded in: ${s.sources.map(d => d.title).join(" · ")}</div>`}
      </div>`)}</div>`}
  </div></div>`;
}

// ------------------------------------------------------------------ settings
export function SettingsPage() {
  const { user, prefs } = useStore(s => ({ user: s.user, prefs: s.prefs }));
  const [stats, setStats] = useState(null);
  const [pw, setPw] = useState({ current: "", next: "", confirm: "" });
  const [pwMsg, setPwMsg] = useState(null);
  useEffect(() => { api("/api/me/stats").then(setStats).catch(() => {}); }, []);
  async function changePw(e) {
    e.preventDefault(); setPwMsg(null);
    if (pw.next !== pw.confirm) return setPwMsg({ bad: true, text: "The new passwords do not match." });
    try { await api("/api/auth/password", { method: "POST", body: { current: pw.current, new: pw.next } }); setPw({ current: "", next: "", confirm: "" }); setPwMsg({ text: "Password changed. Other sessions were signed out." }); }
    catch (ex) { setPwMsg({ bad: true, text: ex.message }); }
  }
  const setTheme = t => { applyTheme(t); savePrefs({ theme: t }); };
  return html`<div class="view"><div class="page narrow">
    <div class="page-head"><div><div class="eyebrow">Settings</div><h1>Your preferences</h1></div></div>
    <div class="grid" style="gap:18px">
      <div class="card card-pad"><h3>Profile</h3><p class="card-sub">Managed by an administrator.</p>
        <dl class="kv"><dt>Name</dt><dd>${user.display_name}</dd><dt>Username</dt><dd>${user.username}</dd><dt>Role</dt><dd>${user.role === "admin" ? "Administrator" : "Student"}</dd></dl></div>
      <div class="card card-pad"><h3>Appearance & behaviour</h3><p class="card-sub">Saved to your account.</p>
        <div class="check-row"><span>Theme</span><span class="d"><div class="segmented">
          ${[["system", "monitor", "System"], ["light", "sun", "Light"], ["dark", "moon", "Dark"]].map(([v, ic, l]) =>
            html`<button class=${prefs.theme === v ? "on" : ""} onClick=${() => setTheme(v)}><${Icon} name=${ic} cls="sm" /> ${l}</button>`)}</div></span></div>
        <div class="check-row"><span>Preferred answer language<div class="hint">HECwise follows the language you write in; this sets the default.</div></span><span class="d"><div class="segmented">
          ${[["auto", "Automatic"], ["fr", "Français"], ["en", "English"]].map(([v, l]) => html`<button class=${prefs.language === v ? "on" : ""} onClick=${() => savePrefs({ language: v })}>${l}</button>`)}</div></span></div>
        <div class="check-row"><span>Show execution workflow by default<div class="hint">Same as the Workflow toggle in the composer.</div></span>
          <span class="d"><label class="switch"><input type="checkbox" checked=${!!prefs.show_workflow} onChange=${e => savePrefs({ show_workflow: e.target.checked })} /><span></span></label></span></div>
        <div class="check-row"><span>Web access on for new conversations<div class="hint">Off by default. Each conversation keeps its own setting.</div></span>
          <span class="d"><label class="switch"><input type="checkbox" checked=${!!prefs.web_default} onChange=${e => savePrefs({ web_default: e.target.checked })} /><span></span></label></span></div>
        <div class="check-row"><span>Introduction tour</span><span class="d"><button class="btn sm" onClick=${() => store.set({ onboarding: true })}>Replay</button></span></div>
      </div>
      <div class="card card-pad"><h3>My usage</h3><p class="card-sub">Your own activity, from real recorded executions.</p>
        ${!stats ? html`<div class="skeleton" style="height:120px"></div>` : html`
          <div class="grid c4" style="margin-bottom:16px">
            <div><div class="small muted">Questions</div><div style="font-size:22px;font-weight:600">${fmt.int(stats.turns)}</div></div>
            <div><div class="small muted">Conversations</div><div style="font-size:22px;font-weight:600">${fmt.int(stats.conversations)}</div></div>
            <div><div class="small muted">Avg response time</div><div style="font-size:22px;font-weight:600">${fmt.secs(stats.avg_latency_s)}</div></div>
            <div><div class="small muted">Claims verified</div><div style="font-size:22px;font-weight:600">${fmt.int(stats.claims_supported)}<span class="small muted"> / ${fmt.int(stats.claims_checked)}</span></div></div>
          </div>
          ${stats.limits && html`<div class="notice info" style="margin-bottom:14px"><${Icon} name="clock" />Today: ${stats.today.turns} of ${stats.limits.turns} messages used.</div>`}
          <div class="grid c2">
            <div><div class="label" style="margin-bottom:8px">Answer quality</div>
              <${BarList} data=${Object.fromEntries(Object.entries(stats.quality).map(([k, v]) => [(QUALITY[k] || {}).label || k, v]))} empty="No answers yet." /></div>
            <div><div class="label" style="margin-bottom:8px">Most cited documents</div><${BarList} data=${stats.top_documents} empty="No sources cited yet." /></div>
          </div>`}
      </div>
      <form class="card card-pad" onSubmit=${changePw}><h3>Change password</h3><p class="card-sub">At least 10 characters.</p>
        <div class="grid c3">
          <div class="field"><label>Current</label><input class="input" type="password" autocomplete="current-password" value=${pw.current} onInput=${e => setPw({ ...pw, current: e.target.value })} required /></div>
          <div class="field"><label>New</label><input class="input" type="password" autocomplete="new-password" value=${pw.next} onInput=${e => setPw({ ...pw, next: e.target.value })} required minlength="10" /></div>
          <div class="field"><label>Confirm</label><input class="input" type="password" autocomplete="new-password" value=${pw.confirm} onInput=${e => setPw({ ...pw, confirm: e.target.value })} required /></div>
        </div>
        ${pwMsg && html`<p class=${pwMsg.bad ? "error-text" : "hint"}>${pwMsg.text}</p>`}
        <button class="btn primary">Update password</button>
      </form>
      <p class="hint">HECwise is an independent academic prototype developed by students. It is not an official product of, nor endorsed by, HEC Lausanne or the University of Lausanne.</p>
    </div></div></div>`;
}
