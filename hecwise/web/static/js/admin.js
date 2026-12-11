// Administrator pages: RAGOps dashboard, user management, knowledge-base management,
// system health & evaluations. All data comes from the server; empty data shows empty states.
import { html, useState, useEffect, useStore, store, api, toast, fmt, QUALITY, COLLECTIONS } from "./lib.js";
import { Icon } from "./icons.js";
import { BarList, StackedDays, LineDays, Proportion, SOURCE_META } from "./charts.js";

const Stat = ({ k, v, d, tip }) => html`<div class="card stat"><div class="k" data-tip=${tip || null}>${k}${tip && html` <${Icon} name="info" cls="sm" />`}</div><div class="v tnum">${v}</div>${d && html`<div class="d">${d}</div>`}</div>`;
const Card = ({ title, sub, children, style }) => html`<div class="card card-pad" style=${style}><h3>${title}</h3>${sub && html`<p class="card-sub">${sub}</p>`}${children}</div>`;
const AGENT = { orchestrator: "Orchestrator", research: "Research Agent", verifier: "Independent Verifier", web: "Web worker", utility: "Ingestion (vision)", judge: "Evaluation judge" };
const SCOPE = { in_scope: "In scope", conversational: "Conversational", out_of_scope: "Out of scope", needs_clarification: "Clarification", insufficient_evidence: "Insufficient evidence", unauthorized: "Unauthorized", error: "Error", unknown: "Unknown" };

// ------------------------------------------------------------------ RAGOps
function TurnDetail({ turn, onClose }) {
  const [d, setD] = useState(null);
  useEffect(() => { api(`/api/admin/ragops/turns/${turn.turn_id}`).then(setD).catch(e => toast(e.message, "bad")); }, [turn.turn_id]);
  return html`<div class="overlay" onClick=${e => e.target === e.currentTarget && onClose()}><div class="modal wide" role="dialog" aria-modal="true">
    <div class="modal-head"><div><h2>Turn ${turn.turn_id}</h2><p>${fmt.date(turn.ts)} · ${turn.user || "CLI / local"} · ${SOURCE_META[turn.source] ? SOURCE_META[turn.source].label : turn.source}</p></div>
      <button class="icon-btn" aria-label="Close" onClick=${onClose}><${Icon} name="x" /></button></div>
    <div class="modal-body">
      <p class="hint">Technical log only: no question text or document content is stored in RAGOps (privacy setting log_user_text = false).</p>
      ${!d ? html`<div class="skeleton" style="height:200px"></div>` : html`
        <div class="label" style="margin:10px 0 6px">Model calls (${d.llm_calls.length})</div>
        <div class="table-wrap"><table class="table"><thead><tr><th>Agent</th><th>Model</th><th class="num">In</th><th class="num">Out</th><th class="num">Cache read</th><th class="num">Latency</th><th class="num">Cost</th><th>Stop</th></tr></thead>
          <tbody>${d.llm_calls.map(c => html`<tr><td>${AGENT[c.agent] || c.agent}</td><td>${c.served_by}</td><td class="num">${fmt.int(c.input_tokens)}</td><td class="num">${fmt.int(c.output_tokens)}</td>
            <td class="num">${fmt.int(c.cache_read)}</td><td class="num">${fmt.secs(c.latency_s)}</td><td class="num">${fmt.usd4(c.cost_usd)}</td><td>${c.stop_reason}</td></tr>`)}</tbody></table></div>
        <div class="label" style="margin:16px 0 6px">Events (${d.events.length})</div>
        <div class="joblog">${d.events.map(e => html`<div>${new Date(e.ts * 1000).toLocaleTimeString()} <b>${e.kind}</b> ${e.detail}</div>`)}</div>
        ${d.verification && html`<div class="label" style="margin:16px 0 6px">Verification</div>
          <dl class="kv small">${Object.entries(d.verification).map(([k, val]) => html`<dt>${k.replace(/_/g, " ")}</dt><dd>${typeof val === "object" ? JSON.stringify(val) : String(val)}</dd>`)}</dl>`}
        ${d.evidence_refs && d.evidence_refs.length > 0 && html`<div class="label" style="margin:16px 0 6px">Evidence delivered</div><div class="small">${d.evidence_refs.join(" · ")}</div>`}`}
    </div></div></div>`;
}

export function RagopsPage() {
  const [range, setRange] = useState("7d");
  const [sources, setSources] = useState(["web", "cli"]);
  const [data, setData] = useState(null);
  const [turns, setTurns] = useState([]);
  const [evals, setEvals] = useState([]);
  const [sel, setSel] = useState(null);
  const [err, setErr] = useState("");
  async function load() {
    setErr("");
    const qs = `range=${range}&sources=${sources.join(",")}`;
    try {
      const [d, t] = await Promise.all([api(`/api/admin/ragops?${qs}`), api(`/api/admin/ragops/turns?${qs}`)]);
      setData(d); setTurns(t);
    } catch (e) { setErr(e.message); }
  }
  useEffect(() => { load(); }, [range, sources.join(",")]);
  useEffect(() => { api("/api/admin/evaluations").then(setEvals).catch(() => {}); }, []);
  const toggleSrc = s => setSources(sources.includes(s) ? sources.filter(x => x !== s) : [...sources, s]);
  const u = data && data.usage, p = data && data.performance, c = data && data.cost, v = data && data.verification;
  const latest = evals[0];
  return html`<div class="view"><div class="page">
    <div class="page-head"><div><div class="eyebrow">Administration</div><h1>RAGOps</h1>
      <p>Operational monitoring from real recorded executions. Traffic sources are kept apart: real web usage, CLI, automated tests and evaluation runs.</p></div>
      <button class="btn" onClick=${load}><${Icon} name="refresh" cls="sm" />Refresh</button></div>
    <div class="toolbar">
      <div class="segmented">${[["24h", "24 h"], ["7d", "7 days"], ["30d", "30 days"], ["all", "All time"]].map(([k, l]) => html`<button class=${range === k ? "on" : ""} onClick=${() => setRange(k)}>${l}</button>`)}</div>
      <span class="muted small" style="margin-left:8px">Traffic:</span>
      ${Object.entries(SOURCE_META).map(([k, m]) => html`<button class=${"chip" + (sources.includes(k) ? " on" : "")} onClick=${() => toggleSrc(k)}>
        <span class="dot" style=${`background:${m.color}`}></span>${m.label}</button>`)}
    </div>
    ${err && html`<div class="notice bad"><${Icon} name="alert" />${err}</div>`}
    ${!data ? html`<div class="grid c4">${[1, 2, 3, 4].map(() => html`<div class="skeleton" style="height:96px"></div>`)}</div>` : html`
    <div class="grid c4" style="margin-bottom:16px">
      <${Stat} k="Registered users" v=${fmt.int(u.registered_users)} d=${`${u.admins} administrator${u.admins === 1 ? "" : "s"}`} />
      <${Stat} k="Active users (web)" v=${fmt.int(u.active_users_web)} d=${`${fmt.int(u.web_prompts)} prompts · ${u.prompts_per_active_user ?? "–"} per user`} tip="Distinct accounts that sent at least one message in the web app in this period." />
      <${Stat} k="Answered questions" v=${fmt.int(u.turns)} d=${`${fmt.int(u.conversations)} conversations`} tip="Turns recorded in RAGOps for the selected traffic sources." />
      <${Stat} k="Estimated API cost" v=${fmt.usd(c.llm_cost_usd)} d=${`${fmt.usd(c.avg_cost_per_turn)} per question`} tip="Computed from recorded token usage and the configured price table." />
      <${Stat} k="Avg latency" v=${fmt.secs(p.avg_latency_s)} d=${`p50 ${fmt.secs(p.p50_latency_s)} · p95 ${fmt.secs(p.p95_latency_s)}`} />
      <${Stat} k="Error rate" v=${fmt.pct(p.error_rate)} d=${`${p.error_turns} turn(s) with errors`} />
      <${Stat} k="Claims verified" v=${fmt.int(v.claims_supported)} d=${`of ${fmt.int(v.claims_checked)} checked · ${v.claims_corrected} corrected`} />
      <${Stat} k="Tokens" v=${fmt.tokens(c.input_tokens + c.output_tokens)} d=${`${fmt.tokens(c.input_tokens)} in (${fmt.tokens(c.cache_read_tokens)} cached) · ${fmt.tokens(c.output_tokens)} out`} />
    </div>
    <div class="grid c2" style="margin-bottom:16px">
      <${Card} title="Questions per day" sub="Stacked by traffic source."><${StackedDays} timeline=${data.timeline} /><//>
      <${Card} title="Average latency per day" sub="Seconds from question to delivered answer."><${LineDays} label="Average latency (s)" format=${x => `${Math.round(x)} s`}
        points=${data.timeline.map(d => ({ day: d.day, v: d.avg_latency }))} /><//>
    </div>
    <div class="grid c3" style="margin-bottom:16px">
      <${Card} title="Agent usage" sub="Turns in which each agent ran."><${BarList} data=${Object.fromEntries(Object.entries(data.agents).map(([k, n]) => [AGENT[k] || k, n]))} /><//>
      <${Card} title="Skill activation" sub="Skills loaded by the orchestrator."><${BarList} data=${data.skills} /><//>
      <${Card} title="Tool usage" sub="Tool calls across all agents."><${BarList} data=${data.tools} /><//>
    </div>
    <div class="grid c3" style="margin-bottom:16px">
      <${Card} title="Verification outcomes" sub="Final quality status of answers.">
        <${Proportion} parts=${[["verified", "var(--good)"], ["verified_after_correction", "color-mix(in srgb, var(--good) 60%, var(--surface))"], ["deterministic_only", "var(--info)"],
          ["partially_verified", "var(--warn)"], ["not_verified", "var(--bad)"], ["general_knowledge", "var(--ink-3)"], ["no_claims", "var(--line-strong)"]]
          .map(([k, col]) => ({ label: (QUALITY[k] || {}).label || k, v: v.quality[k] || 0, color: col }))} />
        <dl class="kv small" style="margin-top:14px"><dt>Claims checked</dt><dd>${v.claims_checked}</dd><dt>Corrected</dt><dd>${v.claims_corrected}</dd>
          <dt>Unresolved (caveated)</dt><dd>${v.claims_unresolved}</dd><dt>Answers revised</dt><dd>${v.answers_revised}</dd>
          <dt>Invalid citations removed</dt><dd>${v.invalid_citations_removed}</dd><dt>Verifier failures</dt><dd>${v.verification_failures}</dd></dl><//>
      <${Card} title="Scope Gate" sub="How requests were classified.">
        <${BarList} data=${Object.fromEntries(Object.entries(data.scope.distribution).map(([k, n]) => [SCOPE[k] || k, n]))} />
        <dl class="kv small" style="margin-top:14px"><dt>Refusals</dt><dd>${data.scope.refusals}</dd><dt>Clarifications</dt><dd>${data.scope.clarifications}</dd>
          <dt>Access denied (code)</dt><dd>${data.scope.access_denied}</dd><dt>Restricted-document mentions</dt><dd>${data.scope.restricted_references}</dd></dl><//>
      <${Card} title="Retrieval" sub="Hybrid search over the knowledge base.">
        <dl class="kv small"><dt>Search calls</dt><dd>${data.retrieval.search_calls}</dd><dt>Page reads</dt><dd>${data.retrieval.page_reads}</dd>
          <dt>Avg sources per answer</dt><dd>${fmt.num(data.retrieval.avg_cited_sources_per_turn)}</dd><dt>Avg tool calls per answer</dt><dd>${fmt.num(data.retrieval.avg_tool_calls_per_turn)}</dd>
          <dt>Degraded (keyword-only)</dt><dd>${data.retrieval.degraded_turns}</dd></dl>
        <div class="label" style="margin:14px 0 8px">Most cited documents</div><${BarList} data=${data.retrieval.top_documents} max=${6} /><//>
    </div>
    <div class="grid c3" style="margin-bottom:16px">
      <${Card} title="Web research" sub="Only when users enable Web access.">
        <dl class="kv small"><dt>Turns with web on</dt><dd>${data.web.turns_with_web_on}</dd><dt>Web research runs</dt><dd>${data.web.web_research_runs}</dd>
          <dt>Searches executed</dt><dd>${data.web.searches}</dd><dt>Queries blocked (privacy filter)</dt><dd>${data.web.outbound_blocked}</dd><dt>Web calls refused (web off)</dt><dd>${data.web.web_blocked}</dd></dl><//>
      ${data.attachments && html`<${Card} title="Attachments" sub="Private files users attached to conversations (never added to the KB).">
        <dl class="kv small"><dt>Uploaded</dt><dd>${data.attachments.uploaded}${Object.keys(data.attachments.by_kind || {}).length ? ` (${Object.entries(data.attachments.by_kind).map(([k, n]) => `${n} ${k}`).join(", ")})` : ""}</dd>
          <dt>Rejected at upload</dt><dd>${data.attachments.rejected}${data.attachments.restricted_blocked ? ` · ${data.attachments.restricted_blocked} restricted document(s) blocked` : ""}</dd>
          <dt>Pages / images extracted</dt><dd>${fmt.int(data.attachments.pages)} / ${fmt.int(data.attachments.images)}</dd>
          <dt>Avg processing time</dt><dd>${data.attachments.avg_processing_ms == null ? "–" : fmt.ms(data.attachments.avg_processing_ms)}</dd>
          <dt>Turns using attachments</dt><dd>${data.attachments.turns_with_attachments}</dd><dt>On-demand page reads</dt><dd>${data.attachments.attachment_reads}</dd>
          <dt>Deleted by users</dt><dd>${data.attachments.deleted}</dd></dl><//>`}
      <${Card} title="Reliability" sub="Retries, fallbacks and safeguards.">
        <dl class="kv small"><dt>User regenerations</dt><dd>${data.reliability.regenerations}</dd><dt>Edited & re-run</dt><dd>${data.reliability.edits}</dd>
          <dt>Stopped by users</dt><dd>${data.reliability.cancelled_turns}</dd><dt>Model fallbacks</dt><dd>${data.reliability.model_fallbacks}</dd>
          <dt>Iteration caps hit</dt><dd>${data.reliability.iteration_limits}</dd><dt>Injection warnings</dt><dd>${data.reliability.injection_warnings}</dd></dl>
        <p class="hint">Transient API retries happen inside the SDK and are not individually observable.</p><//>
      <${Card} title="Feedback & knowledge base" sub="From users and the index.">
        <dl class="kv small"><dt>Helpful</dt><dd>${(u.feedback || {}).up || 0}</dd><dt>Not helpful</dt><dd>${(u.feedback || {}).down || 0}</dd>
          <dt>Documents</dt><dd>${data.kb.documents}</dd><dt>Chunks / embedded</dt><dd>${data.kb.chunks} / ${data.kb.embedded_chunks}</dd><dt>Visual pages (described)</dt><dd>${data.kb.derived_pages}</dd></dl><//>
    </div>
    <div class="grid c2" style="margin-bottom:16px">
      <${Card} title="Model usage" sub="Calls, tokens and estimated cost per model and agent (selected traffic).">
        ${data.models.length === 0 ? html`<div class="muted small">No model calls in this period.</div>` : html`<div class="table-wrap"><table class="table"><thead><tr><th>Model</th><th>Agent</th><th class="num">Calls</th><th class="num">Tokens in</th><th class="num">Out</th><th class="num">Cost</th></tr></thead>
          <tbody>${data.models.map(m => html`<tr><td>${m.model}</td><td>${AGENT[m.agent] || m.agent}</td><td class="num">${m.calls}</td><td class="num">${fmt.tokens(m.input_tokens)}</td><td class="num">${fmt.tokens(m.output_tokens)}</td><td class="num">${fmt.usd(m.cost_usd)}</td></tr>`)}</tbody></table></div>`}<//>
      <${Card} title="Evaluation (A/B/C)" sub="Latest offline evaluation run — LLM-judged, not real usage.">
        ${!latest ? html`<div class="muted small">No evaluation results found.</div>` : html`
          <p class="small muted" style="margin-top:-6px">Run ${latest.run} · ${latest.items} questions · ${latest.human_validated ? "includes human review" : "human validation pending"} · cost ${fmt.usd(latest.total_cost_usd)}</p>
          <div class="table-wrap"><table class="table"><thead><tr><th>System</th><th class="num">Behaviour</th><th class="num">Correctness</th><th class="num">Source recall</th><th class="num">Latency</th><th class="num">Cost</th></tr></thead>
            <tbody>${Object.entries(latest.by_system).map(([s, a]) => html`<tr><td><b>${s}</b> <span class="muted small">${{ A: "LLM only", B: "basic RAG", C: "HECwise" }[s] || ""}</span></td>
              <td class="num">${fmt.pct(a.behavior_correct)}</td><td class="num">${fmt.num(a.correctness, 2)}</td><td class="num">${fmt.pct(a.source_recall)}</td><td class="num">${fmt.secs(a.latency_s)}</td><td class="num">${fmt.usd(a.cost_usd)}</td></tr>`)}</tbody></table></div>
          <a href="#/admin/health" class="small" style="display:inline-block;margin-top:10px">All evaluation runs →</a>`}<//>
    </div>
    <${Card} title="Recent turns" sub="Drill down into the technical log of a turn. No question text is stored.">
      ${turns.length === 0 ? html`<div class="empty" style="padding:24px"><b>No turns in this period</b>Select more traffic sources or a longer range.</div>` : html`<div class="table-wrap" style="max-height:420px"><table class="table">
        <thead><tr><th>When</th><th>User</th><th>Source</th><th>Scope</th><th>Quality</th><th>Agents</th><th class="num">Tools</th><th class="num">Latency</th><th class="num">Cost</th></tr></thead>
        <tbody>${turns.map(t => html`<tr class="clickable" onClick=${() => setSel(t)}><td>${fmt.date(t.ts)}</td><td>${t.user || html`<span class="muted">—</span>`}</td>
          <td><span class="badge"><span class="coll-dot" style=${`--c:${(SOURCE_META[t.source] || {}).color}`}></span>${(SOURCE_META[t.source] || {}).label || t.source}</span></td>
          <td>${SCOPE[t.scope] || t.scope}</td><td>${(QUALITY[t.quality_status] || {}).label || t.quality_status}</td><td class="small">${t.agents.map(a => AGENT[a] || a).join(", ")}</td>
          <td class="num">${t.tool_calls}</td><td class="num">${fmt.secs(t.latency_s)}</td><td class="num">${fmt.usd(t.cost_usd)}</td></tr>`)}</tbody></table></div>`}<//>
    `}
    ${sel && html`<${TurnDetail} turn=${sel} onClose=${() => setSel(null)} />`}
  </div></div>`;
}

// ------------------------------------------------------------------ users
function UserModal({ onClose, onDone }) {
  const [f, setF] = useState({ username: "", display_name: "", role: "student", password: "" });
  const [err, setErr] = useState("");
  async function submit(e) {
    e.preventDefault(); setErr("");
    try { await api("/api/admin/users", { method: "POST", body: f }); toast("User created"); onDone(); onClose(); }
    catch (ex) { setErr(ex.message); }
  }
  return html`<div class="overlay" onClick=${e => e.target === e.currentTarget && onClose()}><form class="modal" onSubmit=${submit} role="dialog" aria-modal="true">
    <div class="modal-head"><div><h2>New user</h2><p>Share the initial password through a secure channel; the user can change it in Settings.</p></div>
      <button type="button" class="icon-btn" aria-label="Close" onClick=${onClose}><${Icon} name="x" /></button></div>
    <div class="modal-body">
      <div class="grid c2"><div class="field"><label>Username</label><input class="input" value=${f.username} onInput=${e => setF({ ...f, username: e.target.value })} required pattern="[A-Za-z0-9._-]{3,32}" /></div>
        <div class="field"><label>Display name</label><input class="input" value=${f.display_name} onInput=${e => setF({ ...f, display_name: e.target.value })} /></div></div>
      <div class="grid c2"><div class="field"><label>Role</label><select class="select" value=${f.role} onChange=${e => setF({ ...f, role: e.target.value })}><option value="student">Student</option><option value="admin">Administrator</option></select></div>
        <div class="field"><label>Initial password</label><input class="input" type="text" autocomplete="off" value=${f.password} onInput=${e => setF({ ...f, password: e.target.value })} required minlength="10" /></div></div>
      ${err && html`<p class="error-text">${err}</p>`}
    </div>
    <div class="modal-foot"><button type="button" class="btn ghost" onClick=${onClose}>Cancel</button><button class="btn primary">Create user</button></div></form></div>`;
}

export function UsersPage() {
  const me = useStore(s => s.user);
  const [users, setUsers] = useState(null);
  const [modal, setModal] = useState(false);
  const [audit, setAudit] = useState([]);
  const load = () => { api("/api/admin/users").then(setUsers).catch(e => toast(e.message, "bad")); api("/api/admin/audit").then(setAudit).catch(() => {}); };
  useEffect(load, []);
  async function patch(u, body, msg) { try { await api(`/api/admin/users/${u.id}`, { method: "PATCH", body }); toast(msg); load(); } catch (e) { toast(e.message, "bad"); } }
  async function reset(u) {
    const pw = prompt(`New password for ${u.username} (at least 10 characters):`);
    if (!pw) return;
    try { await api(`/api/admin/users/${u.id}/password`, { method: "POST", body: { password: pw } }); toast("Password reset; the user's sessions were ended"); } catch (e) { toast(e.message, "bad"); }
  }
  async function del(u) {
    if (!confirm(`Delete ${u.username} and all their conversations? This cannot be undone.`)) return;
    try { await api(`/api/admin/users/${u.id}`, { method: "DELETE" }); toast("User deleted"); load(); } catch (e) { toast(e.message, "bad"); }
  }
  return html`<div class="view"><div class="page">
    <div class="page-head"><div><div class="eyebrow">Administration</div><h1>Users</h1><p>Accounts, roles and access. Administrators cannot read students' conversations from here.</p></div>
      <button class="btn primary" onClick=${() => setModal(true)}><${Icon} name="plus" cls="sm" />New user</button></div>
    ${!users ? html`<div class="skeleton" style="height:200px"></div>` : html`<div class="table-wrap"><table class="table">
      <thead><tr><th>User</th><th>Role</th><th>Status</th><th class="num">Conversations</th><th class="num">Messages</th><th>Last active</th><th></th></tr></thead>
      <tbody>${users.map(u => html`<tr>
        <td><div style="display:flex;align-items:center;gap:10px"><span class="avatar" style="width:28px;height:28px;font-size:11px">${(u.display_name || "?").slice(0, 2).toUpperCase()}</span>
          <div><b>${u.display_name}</b><div class="small muted">${u.username}${u.id === me.id ? " · you" : ""}</div></div></div></td>
        <td><select class="select" style="width:auto;padding:5px 8px" value=${u.role} disabled=${u.id === me.id} onChange=${e => patch(u, { role: e.target.value }, "Role updated")}>
          <option value="student">Student</option><option value="admin">Administrator</option></select></td>
        <td>${u.active ? html`<span class="badge good">Active</span>` : html`<span class="badge">Disabled</span>`}</td>
        <td class="num">${u.n_conversations}</td><td class="num">${u.n_messages}</td><td>${fmt.ago(u.last_seen || u.last_login)}</td>
        <td style="text-align:right;white-space:nowrap">
          ${u.id !== me.id && html`<button class="btn sm ghost" onClick=${() => patch(u, { active: !u.active }, u.active ? "User disabled" : "User enabled")}>${u.active ? "Disable" : "Enable"}</button>`}
          <button class="btn sm ghost" onClick=${() => reset(u)}>Reset password</button>
          ${u.id !== me.id && html`<button class="icon-btn" aria-label="Delete user" onClick=${() => del(u)}><${Icon} name="trash" cls="sm" /></button>`}</td></tr>`)}</tbody></table></div>`}
    <div class="card card-pad" style="margin-top:20px"><h3>Audit log</h3><p class="card-sub">Administrative actions and sign-ins.</p>
      ${audit.length === 0 ? html`<div class="muted small">No entries.</div>` : html`<div class="joblog" style="max-height:280px">${audit.map(a => html`<div>${fmt.date(a.ts)} · <b>${a.action}</b> ${a.target} <span class="muted">${a.actor ? "by " + a.actor : ""} ${a.detail && a.detail !== "{}" ? a.detail : ""}</span></div>`)}</div>`}</div>
    ${modal && html`<${UserModal} onClose=${() => setModal(false)} onDone=${load} />`}
  </div></div>`;
}

// ------------------------------------------------------------------ knowledge base management
const STATE_LABEL = { indexed: "Indexed", pending_index: "Not indexed yet", partial_embeddings: "Partial embeddings", disabled: "Disabled", restricted: "Restricted", pending_authorization: "Awaiting authorization" };

function UploadModal({ onClose, onDone }) {
  const [f, setF] = useState({ title: "", collection: "academic_readings", authors: "", year: "", language: "en", doc_type: "article", topics: "" });
  const [file, setFile] = useState(null); const [auth, setAuth] = useState(false); const [err, setErr] = useState(""); const [busy, setBusy] = useState(false);
  async function submit(e) {
    e.preventDefault(); setErr(""); setBusy(true);
    const form = new FormData();
    form.append("file", file); Object.entries(f).forEach(([k, v]) => form.append(k, v)); form.append("authorization", auth ? "confirmed" : "");
    try { const r = await api("/api/admin/kb/upload", { method: "POST", form }); toast(`Registered ${r.doc_id}. Run indexing to make it searchable.`); onDone(r.kb); onClose(); }
    catch (ex) { setErr(ex.message); } finally { setBusy(false); }
  }
  return html`<div class="overlay" onClick=${e => e.target === e.currentTarget && onClose()}><form class="modal wide" onSubmit=${submit} role="dialog" aria-modal="true">
    <div class="modal-head"><div><h2>Add a document</h2><p>PDF only, max 40 MB. It is registered in the manifest and indexed on the next indexing run.</p></div>
      <button type="button" class="icon-btn" aria-label="Close" onClick=${onClose}><${Icon} name="x" /></button></div>
    <div class="modal-body">
      <div class="field"><label>PDF file</label><input class="input" type="file" accept="application/pdf,.pdf" onChange=${e => setFile(e.target.files[0])} required /></div>
      <div class="field"><label>Title</label><input class="input" value=${f.title} onInput=${e => setF({ ...f, title: e.target.value })} required maxlength="200" /></div>
      <div class="grid c3">
        <div class="field"><label>Collection</label><select class="select" value=${f.collection} onChange=${e => setF({ ...f, collection: e.target.value })}>
          ${Object.entries(COLLECTIONS).map(([k, c]) => html`<option value=${k}>${c.label}</option>`)}</select></div>
        <div class="field"><label>Language</label><select class="select" value=${f.language} onChange=${e => setF({ ...f, language: e.target.value })}><option value="en">English</option><option value="fr">Français</option><option value="de">Deutsch</option><option value="it">Italiano</option></select></div>
        <div class="field"><label>Year</label><input class="input" value=${f.year} onInput=${e => setF({ ...f, year: e.target.value })} inputmode="numeric" maxlength="4" /></div>
      </div>
      <div class="grid c2">
        <div class="field"><label>Authors (separated by ;)</label><input class="input" value=${f.authors} onInput=${e => setF({ ...f, authors: e.target.value })} /></div>
        <div class="field"><label>Topics (separated by ,)</label><input class="input" value=${f.topics} onInput=${e => setF({ ...f, topics: e.target.value })} /></div>
      </div>
      <label class="checkbox"><input type="checkbox" checked=${auth} onChange=${e => setAuth(e.target.checked)} />
        <span>I confirm that this document may be processed by external AI services (Anthropic, OpenAI) under the course licence and that it is not a restricted or confidential document.</span></label>
      ${err && html`<p class="error-text" style="margin-top:10px">${err}</p>`}
    </div>
    <div class="modal-foot"><button type="button" class="btn ghost" onClick=${onClose}>Cancel</button>
      <button class="btn primary" disabled=${!auth || !file || busy}>${busy ? html`<span class="spinner"></span>` : "Register document"}</button></div></form></div>`;
}

export function KbAdminPage() {
  const [kb, setKb] = useState(null);
  const [upload, setUpload] = useState(false);
  const load = () => api("/api/admin/kb").then(setKb).catch(e => toast(e.message, "bad"));
  useEffect(() => { load(); }, []);
  const running = kb && kb.ingest_job && kb.ingest_job.status === "running";
  useEffect(() => { if (!running) return; const t = setInterval(load, 1500); return () => clearInterval(t); }, [running]);
  async function ingest(force) {
    if (force && !confirm("Re-parse and re-embed every eligible document? This calls the embedding API (small cost).")) return;
    try { await api("/api/admin/kb/ingest", { method: "POST", body: { force } }); toast("Indexing started"); load(); } catch (e) { toast(e.message, "bad"); }
  }
  async function toggle(d, enabled) {
    if (!enabled && !confirm(`Disable “${d.title}”? It is removed from the index immediately and can no longer be searched or cited.`)) return;
    try { setKb(await api(`/api/admin/kb/${d.doc_id}/ingest`, { method: "PUT", body: { enabled } })); toast(enabled ? "Enabled — run indexing to index it" : "Disabled and removed from the index"); }
    catch (e) { toast(e.message, "bad"); }
  }
  if (!kb) return html`<div class="view"><div class="page"><div class="skeleton" style="height:300px"></div></div></div>`;
  const s = kb.stats, job = kb.ingest_job;
  return html`<div class="view"><div class="page">
    <div class="page-head"><div><div class="eyebrow">Administration</div><h1>Knowledge Base Management</h1>
      <p>Ingestion status, eligibility and indexing. Eligibility is enforced in code: restricted documents can never be indexed from this page.</p></div>
      <div style="display:flex;gap:8px"><button class="btn" onClick=${() => setUpload(true)}><${Icon} name="upload" cls="sm" />Add document</button>
        <button class="btn" disabled=${running} onClick=${() => ingest(true)}>Force reindex</button>
        <button class="btn primary" disabled=${running} onClick=${() => ingest(false)}>${running ? html`<span class="spinner"></span> Indexing…` : html`<${Icon} name="refresh" cls="sm" /> Index changes`}</button></div></div>
    <div class="grid c4" style="margin-bottom:16px">
      <${Stat} k="Documents indexed" v=${s.documents} d=${`${kb.documents.filter(d => d.eligible).length} eligible in the manifest`} />
      <${Stat} k="Pages" v=${fmt.int(s.pages)} d=${`${s.derived_pages} visual pages described`} />
      <${Stat} k="Chunks" v=${fmt.int(s.chunks)} d=${`${fmt.int(s.embedded_chunks)} embedded`} />
      <${Stat} k="Embedding model" v=${html`<span style="font-size:16px">${kb.embedding_model}</span>`} d="semantic + BM25 hybrid" />
    </div>
    ${kb.health.length > 0 ? kb.health.map(h => html`<div class=${"notice " + (h.level === "warn" ? "warn" : "info")} style="margin-bottom:10px"><${Icon} name=${h.level === "warn" ? "alert" : "info"} />${h.text}</div>`)
      : html`<div class="notice good" style="margin-bottom:10px"><${Icon} name="check" />Knowledge base healthy: every eligible document is indexed and embedded.</div>`}
    ${job && html`<div class="card card-pad" style="margin:16px 0"><h3>Indexing ${job.status === "running" ? "in progress" : job.status === "done" ? "completed" : "failed"}</h3>
      <p class="card-sub">Started by ${job.by} · ${fmt.date(job.started)}${job.force ? " · full reindex" : " · incremental"}</p>
      <div class="joblog">${job.log.length ? job.log.map(l => html`<div>[${l.t}s] ${l.msg}</div>`) : "Waiting…"}</div>
      ${job.report && html`<p class="small" style="margin-top:10px">Indexed: <b>${job.report.indexed.join(", ") || "none"}</b> · unchanged ${job.report.unchanged} · purged ${job.report.purged.join(", ") || "none"}
        ${job.report.errors.length > 0 && html` · <span class="error-text">errors: ${job.report.errors.map(e => `${e.id}: ${e.error}`).join("; ")}</span>`}</p>`}</div>`}
    <div class="table-wrap" style="margin-top:16px"><table class="table">
      <thead><tr><th>Document</th><th>Collection</th><th>Status</th><th>Processing permission</th><th class="num">Pages</th><th class="num">Chunks</th><th>Indexed</th><th>Ingest</th></tr></thead>
      <tbody>${kb.documents.map(d => html`<tr>
        <td><b>${d.title}</b><div class="small muted">${d.doc_id}${d.license_note ? " · licence note" : ""}</div></td>
        <td><span class="badge"><span class="coll-dot" style=${`--c:${(COLLECTIONS[d.collection] || {}).color || "var(--ink-3)"}`}></span>${(COLLECTIONS[d.collection] || {}).label || d.collection}</span></td>
        <td><span class=${"badge state-badge " + d.state}>${d.state === "restricted" || d.state === "pending_authorization" ? html`<${Icon} name="lock" cls="sm" />` : null}${STATE_LABEL[d.state] || d.state}</span></td>
        <td class="small">${d.access} · external AI: ${d.external_ai_processing}<div class="muted">${d.reason}</div></td>
        <td class="num">${d.pages || "–"}</td><td class="num">${d.chunks ? `${d.chunks}${d.embedded < d.chunks ? ` (${d.embedded} emb.)` : ""}` : "–"}</td>
        <td class="small">${d.indexed_at ? fmt.day(d.indexed_at) : "–"}</td>
        <td>${d.editable ? html`<label class="switch" data-tip=${d.ingest ? "Disable: removes it from the index" : "Enable: indexed on the next run"}><input type="checkbox" checked=${d.ingest} onChange=${e => toggle(d, e.target.checked)} /><span></span></label>`
          : html`<span data-tip="Authorization must be recorded by the data owner in config/documents.yaml; it cannot be granted from the web interface."><${Icon} name="lock" cls="sm" /></span>`}</td></tr>`)}</tbody></table></div>
    <div class="grid c2" style="margin-top:16px">
      <${Card} title="Unregistered files" sub="Present under knowledge_base/ but not in the manifest: never indexed.">
        ${kb.unregistered.length === 0 ? html`<div class="muted small">None.</div>` : html`<div class="joblog">${kb.unregistered.map(f => html`<div>${f}</div>`)}</div>`}<//>
      <${Card} title="Indexing errors" sub="Recent errors recorded during ingestion.">
        ${kb.index_errors.length === 0 ? html`<div class="muted small">No indexing errors recorded.</div>` : html`<div class="joblog">${kb.index_errors.map(e => html`<div>${fmt.date(e.ts)} ${e.detail}</div>`)}</div>`}<//>
    </div>
    ${upload && html`<${UploadModal} onClose=${() => setUpload(false)} onDone=${setKb} />`}
  </div></div>`;
}

// ------------------------------------------------------------------ health & evaluations
export function HealthPage() {
  const [h, setH] = useState(null);
  const [st, setSt] = useState(null);
  const [evals, setEvals] = useState([]);
  const [events, setEvents] = useState([]);
  const [tab, setTab] = useState("health");
  const load = () => {
    api("/api/admin/health").then(setH).catch(e => toast(e.message, "bad"));
    api("/api/admin/settings").then(setSt).catch(() => {});
    api("/api/admin/evaluations").then(setEvals).catch(() => {});
    api("/api/admin/events?kinds=error,access_denied,outbound_blocked,injection_warning,model_fallback,verification_failed,turn_cancelled").then(setEvents).catch(() => {});
  };
  useEffect(load, []);
  async function setOv(key, value) {
    try { const r = await api("/api/admin/settings", { method: "PUT", body: { key, value } }); setSt({ ...st, overrides: r.overrides });
      store.set(s => ({ flags: { ...s.flags, web_allowed: r.overrides.web_allowed, verification_mode: r.overrides.verification_mode } })); toast("Setting saved"); }
    catch (e) { toast(e.message, "bad"); }
  }
  const o = st && st.overrides;
  return html`<div class="view"><div class="page">
    <div class="page-head"><div><div class="eyebrow">Administration</div><h1>Health & Evaluations</h1><p>System checks, runtime configuration, evaluation results and technical logs.</p></div>
      <button class="btn" onClick=${load}><${Icon} name="refresh" cls="sm" />Refresh</button></div>
    <div class="tabs">${[["health", "System health"], ["config", "Configuration"], ["evals", "Evaluations"], ["logs", "Technical log"]].map(([k, l]) => html`<button class=${tab === k ? "on" : ""} onClick=${() => setTab(k)}>${l}</button>`)}</div>
    ${tab === "health" && (!h ? html`<div class="skeleton" style="height:240px"></div>` : html`<div class="grid c2">
      <${Card} title="Checks">${h.checks.map(c => html`<div class="check-row"><span class=${"badge " + (c.ok ? "good" : "bad")}><${Icon} name=${c.ok ? "check" : "alert"} cls="sm" />${c.ok ? "OK" : "Check"}</span>${c.name}<span class="d">${c.detail}</span></div>`)}<//>
      <${Card} title="Runtime"><dl class="kv small">
        <dt>Version</dt><dd>${h.version} · Python ${h.python}</dd><dt>Uptime</dt><dd>${fmt.secs(h.uptime_s)}</dd><dt>Traffic label</dt><dd>${h.traffic_source}</dd>
        <dt>Active runs</dt><dd>${h.active_runs}</dd><dt>Last ingestion</dt><dd>${fmt.date(h.last_ingestion)}</dd>
        <dt>Databases</dt><dd>index ${(h.databases.index / 1e6).toFixed(1)} MB · RAGOps ${(h.databases.ragops / 1e6).toFixed(1)} MB · app ${(h.databases.app / 1e6).toFixed(1)} MB</dd>
        ${Object.entries(h.models).filter(([k]) => !k.endsWith("_effort") && typeof h.models[k] === "string").map(([k, v]) => html`<dt>${k}</dt><dd>${v}</dd>`)}
        <dt>Embeddings</dt><dd>${h.embeddings.model} (${h.embeddings.dimensions} dims)</dd></dl><//>
    </div>`)}
    ${tab === "config" && (!st ? html`<div class="skeleton" style="height:240px"></div>` : html`<div class="grid c2">
      <${Card} title="Runtime settings" sub="Enforced by the server for every user.">
        <div class="check-row"><span>Web research allowed<div class="hint">Global switch. Off: no conversation can use the web.</div></span>
          <span class="d"><label class="switch"><input type="checkbox" checked=${o.web_allowed} onChange=${e => setOv("web_allowed", e.target.checked)} /><span></span></label></span></div>
        <div class="check-row"><span>Verification mode<div class="hint">auto: proportionate · always: verify every cited answer.</div></span>
          <span class="d"><div class="segmented">${["auto", "always"].map(m => html`<button class=${o.verification_mode === m ? "on" : ""} onClick=${() => setOv("verification_mode", m)}>${m}</button>`)}</div></span></div>
        <div class="check-row"><span>Student daily message limit</span><span class="d"><input class="input" style="width:90px" type="number" min="1" max="1000" value=${o.student_daily_turns}
          onChange=${e => setOv("student_daily_turns", +e.target.value)} /></span></div>
        <div class="check-row"><span>Student daily budget (USD)</span><span class="d"><input class="input" style="width:90px" type="number" min="0.1" max="100" step="0.5" value=${o.student_daily_cost_usd}
          onChange=${e => setOv("student_daily_cost_usd", +e.target.value)} /></span></div><//>
      <${Card} title="Configuration (read-only)" sub="config/settings.yaml with environment overrides. Credentials are shown only as set / missing.">
        <pre class="joblog" style="max-height:440px">${JSON.stringify(st.config, null, 2)}</pre><//>
    </div>`)}
    ${tab === "evals" && html`<div>
      <div class="notice info" style="margin-bottom:16px"><${Icon} name="info" />Offline A/B/C evaluation on real API runs. Scores marked “LLM” are judged by a Claude model, not by humans. A = LLM without course access, B = basic RAG, C = full HECwise.</div>
      ${evals.length === 0 ? html`<div class="empty"><b>No evaluation runs</b>Run <code>python -m hecwise eval</code> (costs API credits).</div>`
        : evals.map(r => html`<div class="card card-pad" style="margin-bottom:16px"><h3>Run ${r.run}</h3>
          <p class="card-sub">${r.items} questions · total cost ${fmt.usd(r.total_cost_usd)} · judge: ${r.judge} · ${r.human_validated ? "includes human review" : "human validation pending"}</p>
          <div class="table-wrap"><table class="table"><thead><tr><th>System</th><th class="num">n</th><th class="num">Behaviour ok</th><th class="num">Correctness (LLM, 0–2)</th><th class="num">Key facts</th>
            <th class="num">Source recall</th><th class="num">Page hit</th><th class="num">Unsupported/answer (LLM)</th><th class="num">Latency</th><th class="num">Cost</th></tr></thead>
            <tbody>${Object.entries(r.by_system).map(([s, a]) => html`<tr><td><b>${s}</b></td><td class="num">${a.n}</td><td class="num">${fmt.pct(a.behavior_correct)}</td>
              <td class="num">${fmt.num(a.correctness, 2)}</td><td class="num">${fmt.pct(a.key_facts)}</td><td class="num">${fmt.pct(a.source_recall)}</td><td class="num">${fmt.pct(a.page_hit)}</td>
              <td class="num">${fmt.num(a.unsupported_claims, 2)}</td><td class="num">${fmt.secs(a.latency_s)}</td><td class="num">${fmt.usd(a.cost_usd)}</td></tr>`)}</tbody></table></div></div>`)}
    </div>`}
    ${tab === "logs" && html`<${Card} title="Technical events" sub="Errors, denied access, blocked queries, injection warnings, fallbacks. No user text or document content.">
      ${events.length === 0 ? html`<div class="muted small">No events recorded.</div>` : html`<div class="joblog" style="max-height:520px">${events.map(e => html`<div>${fmt.date(e.ts)} <span class="muted">[${e.source || "cli"}]</span> <b>${e.kind}</b> ${e.detail}</div>`)}</div>`}<//>`}
  </div></div>`;
}
