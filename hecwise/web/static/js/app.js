// HECwise web application: shell, authentication, navigation, history, onboarding.
import { html, render, useState, useEffect, useRef, useStore, store, api, go, toast, fmt, initials, useClickOutside } from "./lib.js";
import { Icon } from "./icons.js";
import { applyTheme, savePrefs, refreshConversations } from "./actions.js";
import { ChatView } from "./chat.js";
import { SourcePanel } from "./sources.js";
import { LibraryPage, KnowledgePage, SkillsPage, SettingsPage } from "./pages.js";
import { RagopsPage, UsersPage, KbAdminPage, HealthPage } from "./admin.js";

// ------------------------------------------------------------------ login
function Login() {
  const [u, setU] = useState(""); const [p, setP] = useState("");
  const [err, setErr] = useState(""); const [busy, setBusy] = useState(false);
  async function submit(e) {
    e.preventDefault(); setBusy(true); setErr("");
    try {
      const r = await api("/api/auth/login", { method: "POST", body: { username: u, password: p } });
      applyTheme(r.preferences.theme);
      store.set({ user: r.user, prefs: r.preferences, flags: r.flags });
      refreshConversations();
    } catch (ex) { setErr(ex.message); } finally { setBusy(false); }
  }
  return html`<div class="login">
    <section class="login-art">
      <div class="brand-lg"><img src="/static/img/mark.svg" alt="" /><b>HECwise</b></div>
      <div>
        <h1>Learn. <em>Analyze.</em> Apply.</h1>
        <p class="lead">An AI assistant for <b>AI in Accounting, Control and Finance</b>: grounded in the course materials,
          transparent about its sources, and checked before it answers.</p>
        <div class="pillars">
          <div class="pillar"><b>Grounded</b><span>Hybrid search over slides, readings and methods</span></div>
          <div class="pillar"><b>Verified</b><span>An independent agent checks important claims</span></div>
          <div class="pillar"><b>Transparent</b><span>Citations, pages and the full execution trace</span></div>
        </div>
      </div>
      <p class="foot">Independent academic prototype developed by students. Not an official product of, nor endorsed by, HEC Lausanne or the University of Lausanne.</p>
    </section>
    <section class="login-form">
      <form class="login-card" onSubmit=${submit}>
        <h2>Welcome back</h2>
        <p class="sub">Sign in to continue to HECwise.</p>
        <div class="field"><label for="u">Username</label>
          <input id="u" class="input" autocomplete="username" value=${u} onInput=${e => setU(e.target.value)} required autofocus /></div>
        <div class="field"><label for="p">Password</label>
          <input id="p" class="input" type="password" autocomplete="current-password" value=${p} onInput=${e => setP(e.target.value)} required /></div>
        ${err && html`<p class="error-text" role="alert">${err}</p>`}
        <button class="btn primary" disabled=${busy}>${busy ? html`<span class="spinner"></span>` : "Sign in"}</button>
        <div class="note"><b>Accounts</b> are created by an administrator. First run: <code>python -m hecwise users init</code> creates a student and an administrator account.</div>
      </form>
    </section>
  </div>`;
}

// ------------------------------------------------------------------ sidebar
function groupConversations(list) {
  const now = new Date(); const start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() / 1000;
  const groups = [["Today", []], ["Yesterday", []], ["Previous 7 days", []], ["Older", []]];
  for (const c of list) {
    const t = c.updated;
    (t >= start ? groups[0] : t >= start - 86400 ? groups[1] : t >= start - 7 * 86400 ? groups[2] : groups[3])[1].push(c);
  }
  return groups.filter(g => g[1].length);
}

function ConvItem({ c, active, live }) {
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(c.title);
  async function save() {
    setEditing(false);
    if (title.trim() && title !== c.title) {
      try { await api(`/api/conversations/${c.id}`, { method: "PATCH", body: { title: title.trim() } }); refreshConversations(); }
      catch (e) { toast(e.message, "bad"); }
    }
  }
  async function del(e) {
    e.stopPropagation();
    if (!confirm(`Delete “${c.title}”? This cannot be undone.`)) return;
    try {
      await api(`/api/conversations/${c.id}`, { method: "DELETE" });
      if (active) go("#/");
      refreshConversations(); toast("Conversation deleted");
    } catch (ex) { toast(ex.message, "bad"); }
  }
  if (editing) return html`<div class="sb-conv active">
    <input value=${title} onInput=${e => setTitle(e.target.value)} onBlur=${save} autofocus
      onKeyDown=${e => { if (e.key === "Enter") save(); if (e.key === "Escape") { setTitle(c.title); setEditing(false); } }} maxlength="120" /></div>`;
  return html`<div class=${"sb-conv" + (active ? " active" : "")} onClick=${() => go(`#/c/${c.id}`)} title=${c.title}>
    ${live && html`<span class="live" title="Generating"></span>`}
    <span class="t">${c.title}</span>
    <span class="acts">
      <button class="icon-btn" aria-label="Rename" onClick=${e => { e.stopPropagation(); setEditing(true); }}><${Icon} name="edit" cls="sm" /></button>
      <button class="icon-btn" aria-label="Delete" onClick=${del}><${Icon} name="trash" cls="sm" /></button>
    </span></div>`;
}

function Sidebar() {
  const { user, conversations, route, collapsed, runs } = useStore(s => s);
  const [q, setQ] = useState("");
  const [menu, setMenu] = useState(false);
  const menuRef = useRef();
  useClickOutside(menuRef, () => setMenu(false));
  useEffect(() => { const t = setTimeout(() => refreshConversations(q), 220); return () => clearTimeout(t); }, [q]);
  const isAdmin = user.role === "admin";
  const activeId = route.name === "c" ? route.parts[1] : null;
  const nav = (hash, icon, label, match) => html`<a class=${"sb-item" + (match ? " active" : "")} href=${hash}
    data-tip=${collapsed ? label : null} data-tip-pos="right"><${Icon} name=${icon} /><span>${label}</span></a>`;
  async function logout() {
    await api("/api/auth/logout", { method: "POST" }).catch(() => {});
    store.set({ user: null, conversations: [] }); go("#/");
  }
  return html`<aside class="sidebar" aria-label="Navigation">
    <div class="sb-top">
      <a class="sb-brand" href="#/"><img src="/static/img/mark.svg" alt="HECwise" />
        <div class="txt"><div class="name">HECwise</div><div class="tag">Learn · Analyze · Apply</div></div></a>
      <button class="icon-btn" aria-label=${collapsed ? "Expand sidebar" : "Collapse sidebar"} onClick=${() => {
        localStorage.setItem("hw-collapsed", collapsed ? "0" : "1"); store.set({ collapsed: !collapsed }); }}><${Icon} name="sidebar" /></button>
    </div>
    <a class="sb-new" href="#/" onClick=${() => store.set({ newChatNonce: Date.now() })} data-tip=${collapsed ? "New chat" : null} data-tip-pos="right">
      <${Icon} name="plus" /><span>New chat</span><kbd>Ctrl ⇧ O</kbd></a>
    <nav class="sb-nav">
      ${nav("#/library", "sparkles", "Prompt Library", route.name === "library")}
      ${nav("#/kb", "book", "Knowledge Base", route.name === "kb")}
      ${nav("#/skills", "skills", "Skills & Capabilities", route.name === "skills")}
    </nav>
    ${isAdmin && html`<div class="sb-section">Administration</div>
      <nav class="sb-nav">
        ${nav("#/admin/ragops", "chart", "RAGOps", route.parts[1] === "ragops")}
        ${nav("#/admin/users", "users", "Users", route.parts[1] === "users")}
        ${nav("#/admin/kb", "database", "Knowledge Base Mgmt", route.parts[1] === "kb")}
        ${nav("#/admin/health", "pulse", "Health & Evaluations", route.parts[1] === "health")}
      </nav>`}
    <div class="sb-history">
      <div class="sb-search"><${Icon} name="search" /><input placeholder="Search conversations" value=${q} onInput=${e => setQ(e.target.value)} aria-label="Search conversations" /></div>
      <div class="sb-list">
        ${conversations.length === 0 && html`<div class="sb-empty">${q ? "No matching conversations." : "Your conversations will appear here."}</div>`}
        ${groupConversations(conversations).map(([label, items]) => html`<div class="sb-group">${label}</div>
          ${items.map(c => html`<${ConvItem} key=${c.id} c=${c} active=${c.id === activeId} live=${!!runs[c.id]} />`)}`)}
      </div>
    </div>
    <div class="sb-foot" ref=${menuRef}>
      ${menu && html`<div class="menu up" role="menu">
        <div class="head">${user.display_name} · ${user.role === "admin" ? "Administrator" : "Student"}</div>
        <a href="#/settings" onClick=${() => setMenu(false)}><${Icon} name="settings" /> Settings</a>
        <button onClick=${() => { setMenu(false); store.set({ onboarding: true }); }}><${Icon} name="info" /> Take the tour</button>
        <div class="sep"></div>
        <button onClick=${logout}><${Icon} name="logout" /> Sign out</button>
      </div>`}
      <button class="sb-user" onClick=${() => setMenu(!menu)} aria-haspopup="menu" aria-expanded=${menu}>
        <span class="avatar">${initials(user.display_name)}</span>
        <span class="who"><b>${user.display_name}</b><span>${user.role === "admin" ? "Administrator" : "Student"}</span></span>
        <${Icon} name="dots" />
      </button>
      <div class="sb-disclaimer">Independent academic prototype — not affiliated with or endorsed by HEC Lausanne or UNIL.</div>
    </div>
  </aside>`;
}

// ------------------------------------------------------------------ onboarding
const ONBOARDING = [
  { icon: "sparkles", title: "Welcome to HECwise", text: "Your assistant for AI in Accounting, Control and Finance. Ask in French or English about the slides, readings, methods and the Lilli case." },
  { icon: "check-shield", title: "Sources you can check", text: "Answers cite the course documents with page numbers. Click a citation to read the passage or open the PDF at that page. A badge tells you whether an answer was independently verified." },
  { icon: "globe", title: "Web access, on your terms", text: "By default HECwise only uses the course knowledge base. Turn on Web in the composer to add public sources — they are always labelled as external." },
  { icon: "flow", title: "See how it works", text: "Turn on Workflow to see the real execution behind an answer: scope decision, agents, searches, tools, verification and the final quality gate." },
  { icon: "library", title: "Start from the Prompt Library", text: "Ready-made prompts for paper analysis, literature reviews, workflow design, case work and calculations. Edit, then launch." },
];

function Onboarding() {
  const [i, setI] = useState(0);
  const step = ONBOARDING[i];
  function done() { store.set({ onboarding: false }); savePrefs({ onboarded: true }); }
  return html`<div class="overlay" role="dialog" aria-modal="true" aria-label="Introduction">
    <div class="modal">
      <div class="onb">
        <div class="art"><${Icon} name=${step.icon} /></div>
        <h2>${step.title}</h2><p>${step.text}</p>
        <div class="onb-dots">${ONBOARDING.map((_, k) => html`<i class=${k === i ? "on" : ""}></i>`)}</div>
      </div>
      <div class="modal-foot">
        <button class="btn ghost" onClick=${done}>Skip</button>
        ${i > 0 && html`<button class="btn" onClick=${() => setI(i - 1)}>Back</button>`}
        ${i < ONBOARDING.length - 1 ? html`<button class="btn primary" onClick=${() => setI(i + 1)}>Next</button>`
          : html`<button class="btn primary" onClick=${done}>Get started</button>`}
      </div>
    </div></div>`;
}

// ------------------------------------------------------------------ shell
function Toasts() {
  const toasts = useStore(s => s.toasts);
  return html`<div class="toasts" aria-live="polite">${toasts.map(t => html`<div class=${"toast " + t.kind} key=${t.id}>${t.text}</div>`)}</div>`;
}

function Forbidden() {
  return html`<div class="page narrow"><div class="empty"><${Icon} name="lock" /><b>Administrator access required</b>This section is only available to administrators.</div></div>`;
}

function Routes() {
  const { route, user } = useStore(s => ({ route: s.route, user: s.user }));
  const admin = user.role === "admin";
  switch (route.name) {
    case "c": return html`<${ChatView} convId=${route.parts[1]} />`;
    case "library": return html`<${LibraryPage} />`;
    case "kb": return html`<${KnowledgePage} tab=${route.parts[1] || "catalog"} />`;
    case "skills": return html`<${SkillsPage} />`;
    case "settings": return html`<${SettingsPage} />`;
    case "admin":
      if (!admin) return html`<${Forbidden} />`;
      if (route.parts[1] === "users") return html`<${UsersPage} />`;
      if (route.parts[1] === "kb") return html`<${KbAdminPage} />`;
      if (route.parts[1] === "health") return html`<${HealthPage} />`;
      return html`<${RagopsPage} />`;
    default: return html`<${ChatView} convId=${null} />`;
  }
}

function Shell() {
  const { collapsed, panel, mobileOpen, onboarding } = useStore(s => s);
  useEffect(() => {
    const f = e => {
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "o") { e.preventDefault(); store.set({ newChatNonce: Date.now() }); go("#/"); }
      if (e.key === "Escape" && store.get().panel) store.set({ panel: null });
    };
    window.addEventListener("keydown", f);
    return () => window.removeEventListener("keydown", f);
  }, []);
  return html`<div class=${"shell" + (collapsed ? " collapsed" : "") + (mobileOpen ? " mobile-open" : "")}>
    <${Sidebar} />
    ${mobileOpen && html`<div class="scrim" onClick=${() => store.set({ mobileOpen: false })}></div>`}
    <main class="main">
      <div class="mobile-bar">
        <button class="icon-btn" aria-label="Menu" onClick=${() => store.set({ mobileOpen: true })}><${Icon} name="menu" /></button>
        <img src="/static/img/mark.svg" alt="" /><b>HECwise</b>
      </div>
      <${Routes} />
      ${panel && html`<${SourcePanel} />`}
    </main>
    ${onboarding && html`<${Onboarding} />`}
    <${Toasts} />
  </div>`;
}

function App() {
  const user = useStore(s => s.user);
  useEffect(() => {
    api("/api/auth/session").then(r => {
      if (!r.user) { store.set({ user: null }); return; }
      applyTheme(r.preferences.theme);
      store.set({ user: r.user, prefs: r.preferences, flags: r.flags, onboarding: !r.preferences.onboarded });
      refreshConversations();
    }).catch(() => store.set({ user: null }));
  }, []);
  useEffect(() => { if (user && store.get().prefs && store.get().prefs.onboarded === false) store.set({ onboarding: true }); }, [user && user.id]);
  if (user === undefined) return html`<div class="boot"><img src="/static/img/mark.svg" alt="" width="44" height="44" /></div>`;
  if (user === null) return html`<${Login} /><${Toasts} />`;
  return html`<${Shell} />`;
}

render(html`<${App} />`, document.getElementById("app"));
