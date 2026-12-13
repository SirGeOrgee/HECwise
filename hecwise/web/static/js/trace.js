// Execution trace: turns the real event stream of a turn into a pipeline graph and an
// expandable timeline. Only operations that actually happened are shown as executed;
// nothing here is reconstructed or simulated. No hidden reasoning is exposed — only
// operations, parameters, evidence and outcomes.
import { html, useState, store, fmt, QUALITY } from "./lib.js";
import { Icon } from "./icons.js";

const TOOL_META = {
  search_knowledge_base: { icon: "search", title: "Hybrid RAG retrieval" },
  read_document_pages: { icon: "file", title: "Read document pages" },
  list_documents: { icon: "library", title: "List documents" },
  get_document_info: { icon: "info", title: "Document metadata" },
  explore_concepts: { icon: "map", title: "Concept map lookup" },
  calculate: { icon: "calculator", title: "Deterministic calculation" },
  load_skill: { icon: "skills", title: "Skill activated" },
  delegate_research: { icon: "agent", title: "Delegated to Research Agent" },
  web_research: { icon: "globe", title: "External web research" },
  save_artifact: { icon: "download", title: "Saved artifact" },
  read_attachment: { icon: "clip", title: "Read your attachment" },
  submit_findings: { icon: "check", title: "Findings submitted" },
};
const AGENT_NAMES = { orchestrator: "Orchestrator", research: "Research Agent", verifier: "Independent Verifier", web: "Web worker" };
const SCOPE_LABEL = {
  in_scope: "In scope", conversational: "Conversational", out_of_scope: "Out of scope", needs_clarification: "Clarification needed",
  insufficient_evidence: "Insufficient evidence", unauthorized: "Unauthorized request", unknown: "Not declared",
};
const short = (s, n = 80) => !s ? "" : s.length > n ? s.slice(0, n) + "…" : s;

export function liveLabel(events) {
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    switch (e.type) {
      case "cancelling": return "Stopping…";
      case "tool_start": {
        const a = e.args || {};
        if (e.tool === "search_knowledge_base") return `Searching the course materials: “${short((a.queries || [])[0], 60)}”`;
        if (e.tool === "read_document_pages") return `Reading ${a.doc_id} p. ${(a.pages || []).join(", ")}`;
        if (e.tool === "load_skill") return `Applying the ${a.name} skill`;
        if (e.tool === "calculate") return "Running a deterministic calculation";
        if (e.tool === "delegate_research") return "Delegating to the Research Agent";
        if (e.tool === "web_research") return "Researching public web sources";
        if (e.tool === "read_attachment") return "Reading your attachment";
        return (TOOL_META[e.tool] || {}).title || "Working";
      }
      case "verify_start": return "Independent verification of the cited claims";
      case "revision_start": return "Correcting statements flagged by verification";
      case "final_gate": return "Final quality gate";
      case "checks": return "Validating citations and quotations";
      case "llm_start": return e.agent === "verifier" ? "Verifying claims" : e.agent === "research" ? "Research Agent analysing sources"
        : e.agent === "web" ? "Searching the web" : "Reasoning about your request";
      case "agent_start": return e.agent === "research" ? "Research Agent working" : "Web research in progress";
      case "attachments": return "Preparing your attachments";
      case "verify_images": return "Verifier inspecting the original images";
      case "turn_start": return "Understanding your request";
    }
  }
  return "Starting";
}

// --------------------------------------------------------------- build steps
export function buildSteps(events) {
  const steps = [];
  const open = {};           // call_id -> step
  const llmOpen = {};        // agent -> step
  let orchCalls = 0;
  let t0 = 0;
  for (const e of events) {
    const nested = e.agent === "research" || e.agent === "web";
    switch (e.type) {
      case "turn_start":
        t0 = e.t;
        steps.push({ key: "start", icon: "chat", title: "Request received", sub: `Turn ${e.turn} · web access ${e.web_enabled ? "on" : "off"}`, status: "ok", t: e.t,
          detail: { kv: [["Orchestrator model", e.model], ["Web access", e.web_enabled ? "on (server-enforced)" : "off — no web tool offered"]] } });
        break;
      case "llm_start": {
        let title = `${AGENT_NAMES[e.agent] || e.agent} reasoning`;
        let icon = "brain";
        if (e.agent === "orchestrator") {
          orchCalls++;
          title = orchCalls === 1 ? "Intent understanding & routing" : "Orchestrator reasoning";
          icon = orchCalls === 1 ? "route" : "brain";
        }
        if (e.agent === "verifier") continue;   // shown inside the verification step
        const s = { key: `llm${e.seq}`, icon, title, sub: e.model, status: "run", t: e.t, nested, agent: e.agent, detail: { kv: [["Model", e.model]] } };
        llmOpen[e.agent] = s; steps.push(s);
        break;
      }
      case "llm_end": {
        if (e.agent === "verifier") {
          const v = [...steps].reverse().find(s => s.kind === "verify");
          if (v) v.llm = e;
          continue;
        }
        const s = llmOpen[e.agent];
        if (s) {
          s.status = "ok"; s.ms = Math.round(e.latency_s * 1000);
          s.sub = `${e.served_by}${e.served_by !== e.model ? " (fallback)" : ""} · ${fmt.tokens(e.input_tokens)} in / ${fmt.tokens(e.output_tokens)} out`;
          s.detail.kv = [["Model", e.served_by], ["Input tokens", fmt.int(e.input_tokens) + (e.cached_tokens ? ` (${fmt.int(e.cached_tokens)} from cache)` : "")],
            ["Output tokens", fmt.int(e.output_tokens)], ["Stop reason", e.stop_reason === "tool_use" ? "requested tools" : e.stop_reason], ["Cost", fmt.usd4(e.cost_usd)]];
          s.cost = e.cost_usd;
          delete llmOpen[e.agent];
        }
        break;
      }
      case "tool_start": {
        const m = TOOL_META[e.tool] || { icon: "spark", title: e.tool };
        const a = e.args || {};
        let sub = "";
        if (e.tool === "search_knowledge_base") sub = (a.queries || []).map(q => `“${short(q, 50)}”`).join(" · ");
        else if (e.tool === "read_document_pages") sub = `${a.doc_id} · p. ${(a.pages || []).join(", ")}`;
        else if (e.tool === "load_skill") sub = a.name;
        else if (e.tool === "calculate") sub = a.label || a.expression;
        else if (e.tool === "delegate_research") sub = short(a.task, 90);
        else if (e.tool === "web_research") sub = short(a.question, 90);
        else if (e.tool === "get_document_info") sub = a.doc_id;
        else if (e.tool === "explore_concepts") sub = a.term;
        else if (e.tool === "read_attachment") sub = (a.pages || []).length ? `p. ${a.pages.join(", ")}` : "";
        const s = { key: `tool${e.seq}`, icon: m.icon, title: m.title, sub, status: "run", t: e.t, nested, agent: e.agent, tool: e.tool, args: a, detail: {} };
        open[e.call_id] = s; steps.push(s);
        break;
      }
      case "tool_end": {
        const s = open[e.call_id];
        if (!s) break;
        s.status = e.ok ? (e.detail && e.detail.access_denied ? "warn" : "ok") : "err";
        s.ms = e.ms; s.result = e.detail || {}; s.error = e.error;
        if (e.tool === "search_knowledge_base" && s.result.hits) s.sub2 = `${s.result.hits.length} passages · ${s.result.mode}`;
        if (e.tool === "load_skill" && s.result.title) s.sub = s.result.title;
        if (e.tool === "read_attachment" && s.result.attachment) {
          const r = s.result.attachment;
          s.sub = r.kind === "image" ? `${r.name} · image ${r.evidence_id}` : `${r.name}${(r.pages || []).length ? ` · p. ${r.pages.join(", ")} of ${r.of}` : ""}`;
        }
        if (e.detail && e.detail.access_denied) s.sub2 = `access denied: ${e.detail.access_denied}`;
        delete open[e.call_id];
        break;
      }
      case "agent_start":
        steps.push({ key: `agent${e.seq}`, icon: e.agent === "web" ? "globe" : "agent", status: "run", t: e.t, kind: "agent", agent: e.agent, nested: true,
          title: e.agent === "web" ? (e.private_filter ? "Web worker (isolated · attachment privacy filter on)" : "Web worker (isolated)") : "Research Agent (own context)",
          sub: e.agent === "web" ? short(e.question, 90) : short(e.task, 90), detail: { start: e } });
        break;
      case "agent_end": {
        const s = [...steps].reverse().find(x => x.kind === "agent" && x.agent === e.agent && x.status === "run");
        if (s) {
          s.status = e.ok ? "ok" : (e.blocked ? "warn" : "err"); s.ms = Math.round((e.t - s.t) * 1000); s.detail.end = e;
          s.sub2 = e.agent === "web"
            ? (e.blocked ? `blocked by the privacy filter: ${e.reason}` : e.ok ? `${e.sources_returned} pages returned · ${e.findings_kept} findings kept · ${e.findings_dropped} dropped` : e.error)
            : (e.ok ? (e.structured ? `${e.findings} findings · ${e.dropped} without valid evidence dropped · ${e.gaps} gaps` : "unstructured notes") : e.error);
        }
        break;
      }
      case "attachments": {
        const items = e.items || [];
        const ms = items.reduce((a, x) => a + (x.processing_ms || 0), 0);
        steps.push({ key: `att${e.seq}`, icon: "clip", title: "Private attachments prepared", kind: "attachments", t: e.t, status: items.some(x => (x.warnings || []).length) ? "warn" : "ok",
          sub: items.map(x => x.name).join(" · "), items,
          detail: { kv: [["Attachments", String(items.length)], ["Stored", "private to this conversation — never added to the shared knowledge base"],
            ["Extraction time (at upload)", fmt.ms(ms) || "–"]] } });
        break;
      }
      case "verify_images": {
        const v = [...steps].reverse().find(x => x.kind === "verify" && x.status === "run");
        if (v) v.images = e.evidence_ids || [];
        break;
      }
      case "scope":
        steps.push({ key: `scope${e.seq}`, icon: "gate", title: "Scope Gate outcome", t: e.t,
          sub: `${SCOPE_LABEL[e.scope] || e.scope}${e.verify_flag && e.verify_flag !== "auto" ? ` · verification ${e.verify_flag}` : ""}`,
          status: ["out_of_scope", "unauthorized"].includes(e.scope) ? "warn" : "ok", scope: e.scope,
          detail: { kv: [["Decision", SCOPE_LABEL[e.scope] || e.scope], ["Declared by", "Orchestrator (machine-readable tag, parsed in code)"],
            ["Tool rounds", String(e.iterations)], ...(e.hit_limit ? [["Limit", "iteration cap reached: answer forced from gathered evidence"]] : [])] } });
        break;
      case "checks":
        steps.push({ key: `checks${e.seq}`, icon: "cite", title: e.stage === "revised" ? "Citation re-check (after correction)" : "Citation & quotation validation", t: e.t,
          status: e.invalid.length || e.quote_failures ? "warn" : "ok",
          sub: `${e.cited.length} cited evidence ID${e.cited.length === 1 ? "" : "s"} · ${e.invalid.length} invalid · ${e.quote_failures} quotation issue${e.quote_failures === 1 ? "" : "s"}`,
          detail: { kv: [["Cited", e.cited.join(", ") || "none"], ["Invalid IDs", e.invalid.join(", ") || "none"], ["Quotation mismatches", String(e.quote_failures)], ["Method", "deterministic code (no model)"]] } });
        break;
      case "verify_decision":
        if (!e.verify) steps.push({ key: `vd${e.seq}`, icon: "check-shield", title: "Independent verification not run", sub: e.reason, status: "skip", t: e.t, detail: { kv: [["Reason", e.reason]] } });
        break;
      case "verify_start":
        steps.push({ key: `verify${e.seq}`, icon: "check-shield", title: "Independent verification", kind: "verify", status: "run", t: e.t,
          sub: `Fresh-context verifier · ${e.evidence_ids.length} evidence item${e.evidence_ids.length === 1 ? "" : "s"}`, detail: {} });
        break;
      case "verify_end": {
        const s = [...steps].reverse().find(x => x.kind === "verify" && x.status === "run");
        if (s) {
          s.ms = Math.round((e.t - s.t) * 1000);
          if (!e.ok) { s.status = "err"; s.sub = `Verifier unavailable: ${e.error}`; break; }
          const v = e.verdicts || {};
          const bad = (v.unsupported || 0) + (v.partially_supported || 0) + (v.contradicted || 0);
          s.status = bad ? "warn" : "ok";
          s.sub = Object.entries(v).map(([k, n]) => `${n} ${k.replace(/_/g, " ")}`).join(" · ") || "no checkable claims";
          s.claims = e.claims; s.uncited = e.uncited;
          if ((s.images || []).length) s.sub2 = `inspected ${s.images.length} original image${s.images.length === 1 ? "" : "s"}`;
        }
        break;
      }
      case "revision_start":
        steps.push({ key: `rev${e.seq}`, icon: "edit", title: e.deterministic ? "Correction (citation problems)" : "Correction & retry", kind: "revision", status: "run", t: e.t,
          sub: `${e.flagged} issue${e.flagged === 1 ? "" : "s"} sent back to the orchestrator`, detail: {} });
        break;
      case "revision_end": {
        const s = [...steps].reverse().find(x => x.kind === "revision" && x.status === "run");
        if (s) { s.status = e.revised ? "ok" : "warn"; s.ms = Math.round((e.t - s.t) * 1000); s.sub2 = e.revised ? "answer revised" : "no revision produced"; }
        break;
      }
      case "final_gate": {
        const q = QUALITY[e.status] || { label: e.status };
        steps.push({ key: `gate${e.seq}`, icon: "shield", title: "Final Quality Gate", t: e.t, kind: "gate", qstatus: e.status,
          status: ["partially_verified", "not_verified", "corrected_not_rechecked"].includes(e.status) ? "warn" : "ok",
          sub: q.label, detail: { kv: [["Outcome", q.label], ["Sources delivered", String(e.sources)], ["Claims corrected", String(e.corrected)],
            ["Unresolved (caveated)", String(e.unresolved)], ["Invalid citations removed", (e.invalid_removed || []).join(", ") || "none"]] } });
        break;
      }
      case "done":
        steps.push({ key: "done", icon: "deliver", title: "Response delivered", t: e.t, status: "ok",
          sub: e.message ? `${fmt.secs(e.message.latency_s)} · ${fmt.usd(e.message.cost_usd)}` : "" });
        break;
      case "cancelled":
        steps.push({ key: "cancelled", icon: "stop", title: "Stopped by the user", t: e.t, status: "warn", sub: "no answer saved" });
        break;
      case "error":
        steps.push({ key: "error", icon: "alert", title: "Turn failed", t: e.t, status: "err", sub: e.error });
        break;
    }
  }
  return steps;
}

// pipeline stages derived from executed steps (never assumed)
function pipeline(steps, events, running) {
  const has = f => steps.some(f);
  const st = f => { const s = steps.filter(f); if (!s.length) return null; if (s.some(x => x.status === "run")) return "active";
    if (s.some(x => x.status === "err")) return "bad"; if (s.some(x => x.status === "warn")) return "warn"; return "done"; };
  const scope = steps.find(s => s.key.startsWith("scope"));
  const gate = steps.find(s => s.kind === "gate");
  const nodes = [
    ...(has(s => s.kind === "attachments" || s.tool === "read_attachment")
      ? [{ id: "att", icon: "clip", name: "Attachments", state: st(s => s.kind === "attachments" || s.tool === "read_attachment") }] : []),
    { id: "intent", icon: "route", name: "Intent & routing", state: st(s => s.icon === "route") },
    { id: "skills", icon: "skills", name: "Skills", state: st(s => s.tool === "load_skill") },
    { id: "rag", icon: "search", name: "Hybrid RAG", state: st(s => ["search_knowledge_base", "read_document_pages"].includes(s.tool)) },
    { id: "research", icon: "agent", name: "Research Agent", state: st(s => s.kind === "agent" && s.agent === "research") },
    { id: "web", icon: "globe", name: "Web research", state: st(s => s.kind === "agent" && s.agent === "web") },
    { id: "tools", icon: "calculator", name: "Calculator", state: st(s => s.tool === "calculate") },
    { id: "scope", icon: "gate", name: "Scope Gate", state: scope ? (scope.status === "warn" ? "warn" : "done") : null, label: scope ? (SCOPE_LABEL[scope.scope] || "") : null },
    { id: "cite", icon: "cite", name: "Citation check", state: st(s => s.key.startsWith("checks")) },
    { id: "verify", icon: "check-shield", name: "Verifier", state: st(s => s.kind === "verify") },
    { id: "revise", icon: "edit", name: "Correction", state: st(s => s.kind === "revision") },
    { id: "gate", icon: "shield", name: "Quality Gate", state: gate ? (gate.status === "warn" ? "warn" : "done") : null },
    { id: "deliver", icon: "deliver", name: "Delivered", state: has(s => s.key === "done") ? "done" : null },
  ];
  const finished = !running;
  return nodes.map(n => ({ ...n, state: n.state || (finished ? "skipped" : "pending") }))
    .filter(n => n.state !== "skipped" || ["intent", "rag", "scope", "cite", "verify", "gate", "deliver", "research", "web"].includes(n.id));
}

function StepDetail({ s, msg }) {
  const openSource = (id) => {
    if (msg && (msg.sources || []).some(x => x.id === id)) store.set({ panel: { kind: "sources", msg, sel: id } });
  };
  const openDoc = (doc_id, page) => store.set({ panel: { kind: "doc", doc_id, page } });
  return html`<div class="step-detail">
    ${s.detail && s.detail.kv && html`<dl class="kv">${s.detail.kv.map(([k, v]) => html`<dt>${k}</dt><dd>${v}</dd>`)}</dl>`}
    ${s.tool === "search_knowledge_base" && html`<div>
      <div class="label" style="margin-bottom:4px">Queries</div>
      <dl class="kv">${(s.args.queries || []).map((q, i) => html`<dt>#${i + 1}</dt><dd>${q}</dd>`)}
        ${s.args.collection && html`<dt>Collection</dt><dd>${s.args.collection}</dd>`}
        ${s.args.doc_ids && html`<dt>Documents</dt><dd>${s.args.doc_ids.join(", ")}</dd>`}</dl>
      ${s.result && s.result.hits && html`<div class="label" style="margin:8px 0 4px">Retrieved passages (${s.result.hits.length})</div>
        ${s.result.hits.map(h => html`<div class="hit" onClick=${() => openDoc(h.doc_id, h.page)} title="Open document at this page">
          <span class="cite">${h.id}</span><span><b>${short(h.title, 64)}</b> · p. ${h.page}${h.section ? ` · ${short(h.section, 40)}` : ""}${h.derived ? " · visual page (model description)" : ""}</span></div>`)}`}
    </div>`}
    ${s.tool === "read_document_pages" && s.result && s.result.pages_read && html`<div>${s.result.pages_read.map(p => html`<div class="hit" onClick=${() => openDoc(p.doc_id, p.page)}>
      <${Icon} name="file" cls="sm" /><span>${short(p.title, 70)} · p. ${p.page}</span></div>`)}</div>`}
    ${s.tool === "calculate" && html`<dl class="kv"><dt>Expression</dt><dd class="mono">${s.args.expression}</dd>
      ${s.args.variables && Object.keys(s.args.variables).length > 0 && html`<dt>Variables</dt><dd class="mono">${Object.entries(s.args.variables).map(([k, v]) => `${k}=${v}`).join(", ")}</dd>`}
      ${s.result && s.result.record && html`<dt>Result</dt><dd><span class="cite calc" onClick=${() => openSource(s.result.evidence_id)}>${s.result.evidence_id}</span> ${s.result.record}</dd>`}
      <dt>Engine</dt><dd>safe AST evaluator (no model arithmetic)</dd></dl>`}
    ${s.tool === "load_skill" && html`<dl class="kv"><dt>Skill</dt><dd>${s.result.title || s.args.name}</dd><dt>Loaded</dt><dd>method instructions loaded on demand (progressive disclosure)</dd></dl>`}
    ${s.kind === "agent" && s.agent === "research" && s.detail.start && html`<dl class="kv"><dt>Task</dt><dd>${s.detail.start.task}</dd>
      ${s.detail.start.skill && html`<dt>Method</dt><dd>${s.detail.start.skill}</dd>`}
      ${(s.detail.start.doc_ids || []).length > 0 && html`<dt>Focus</dt><dd>${s.detail.start.doc_ids.join(", ")}</dd>`}
      <dt>Web</dt><dd>${s.detail.start.web ? "allowed" : "internal sources only"}</dd></dl>`}
    ${s.kind === "agent" && s.agent === "web" && s.detail.end && s.detail.end.urls && html`<div>
      <div class="label" style="margin-bottom:4px">Pages returned by search</div>
      ${s.detail.end.urls.map(u => html`<div class="hit"><${Icon} name="external" cls="sm" /><a href=${u.url} target="_blank" rel="noopener noreferrer">${short(u.title || u.url, 80)}</a></div>`)}
      <div class="hint">Only findings whose URL was actually returned are kept (checked in code).</div></div>`}
    ${s.kind === "attachments" && html`<div>${s.items.map(x => html`<div class="claim">
      <span class="badge att"><${Icon} name="clip" cls="sm" />${x.kind}</span>
      <span><b>${x.name}</b> · ${x.kind === "image" ? "sent as an image to the model" : `${x.pages} page${x.pages === 1 ? "" : "s"} · ${x.mode === "inline" ? "full text in context" : "first pages + page map, the rest read on demand"}`}
        ${(x.evidence || []).length > 0 && html` · <span class="muted">${x.evidence.join(", ")}</span>`}
        ${(x.warnings || []).map(w => html`<div class="muted small">${w}</div>`)}</span></div>`)}</div>`}
    ${s.tool === "read_attachment" && s.result && s.result.attachment && html`<dl class="kv"><dt>File</dt><dd>${s.result.attachment.name}</dd>
      ${s.result.attachment.pages && html`<dt>Pages read</dt><dd>${s.result.attachment.pages.join(", ") || "first pages"} of ${s.result.attachment.of}</dd>`}
      <dt>Content</dt><dd>treated as untrusted data (screened for injected instructions)</dd></dl>`}
    ${s.kind === "agent" && s.agent === "web" && s.detail.start && s.detail.start.private_filter && html`<div class="hint">Attachment privacy filter: queries containing passages, figures, file names or identifiers from your attachments are blocked in code before reaching the search provider.</div>`}
    ${s.kind === "verify" && html`<div>
      ${(s.images || []).length > 0 && html`<div class="hint">The verifier inspected the original image(s) for ${s.images.join(", ")}. Visual readings (e.g. figures in a photo) remain a model judgement.</div>`}
      ${s.llm && html`<dl class="kv"><dt>Model</dt><dd>${s.llm.served_by}</dd><dt>Tokens</dt><dd>${fmt.tokens(s.llm.input_tokens)} in / ${fmt.tokens(s.llm.output_tokens)} out</dd><dt>Context</dt><dd>question, answer and cited evidence only — not the orchestrator's reasoning</dd></dl>`}
      ${(s.claims || []).length > 0 && html`<div class="label" style="margin:8px 0 2px">Claims checked</div>
        ${s.claims.map(c => html`<div class="claim">
          <span class=${"badge " + (c.verdict === "supported" ? "good" : c.verdict === "not_checkable" ? "" : "warn")}>${(c.verdict || "").replace(/_/g, " ")}${c.issue_type ? ` · ${c.issue_type.replace(/_/g, " ")}` : ""}</span>
          <span>${c.claim}${(c.evidence || []).length > 0 && html` <span class="muted">[${c.evidence.join(", ")}]</span>`}${c.note && html`<div class="muted small">${c.note}</div>`}</span></div>`)}`}
      ${s.uncited > 0 && html`<div class="hint">${s.uncited} material claim(s) without citation flagged.</div>`}
    </div>`}
    ${s.error && html`<div class="error-text">${s.error}</div>`}
  </div>`;
}

function Step({ s, msg }) {
  const [open, setOpen] = useState(false);
  const icon = s.status === "run" ? null : s.icon;
  const expandable = s.detail && (s.detail.kv || s.tool || s.kind) || s.error;
  return html`<div class=${`step ${s.status === "skip" ? "" : s.status} ${s.nested ? "nested" : ""} ${open ? "open" : ""}`}>
    <div class="step-row" onClick=${() => expandable && setOpen(!open)} role="button" aria-expanded=${open}>
      <span class="sic">${s.status === "run" ? html`<span class="spinner"></span>` : html`<${Icon} name=${icon} cls="sm" />`}</span>
      <span style="min-width:0"><div class="s-title">${s.title}</div>${(s.sub || s.sub2) && html`<div class="s-sub">${[s.sub, s.sub2].filter(Boolean).join(" — ")}</div>`}</span>
      <span class="s-meta">${s.ms != null && fmt.ms(s.ms)}${s.status === "skip" && html`<span class="badge">not needed</span>`}
        ${expandable && html`<${Icon} name="chevron-right" cls="sm chev" />`}</span>
    </div>
    ${open && html`<${StepDetail} s=${s} msg=${msg} />`}
  </div>`;
}

export function Trace({ events, running, msg }) {
  if (!events || !events.length) return html`<div class="trace"><div class="trace-note" style="padding:14px 16px">No execution trace was recorded for this message.</div></div>`;
  const steps = buildSteps(events);
  if (msg && !steps.some(s => s.key === "done")) {   // a stored message was, by definition, delivered
    steps.push({ key: "done", icon: "deliver", title: "Response delivered", status: "ok", t: msg.latency_s,
      sub: `${fmt.secs(msg.latency_s)} · ${fmt.usd(msg.cost_usd)}` });
  }
  const nodes = pipeline(steps, events, running);
  const llm = events.filter(e => e.type === "llm_end");
  const tools = events.filter(e => e.type === "tool_end").length;
  const agents = new Set(llm.map(e => e.agent));
  const total = events.length ? events[events.length - 1].t : 0;
  const cost = llm.reduce((a, e) => a + (e.cost_usd || 0), 0);
  return html`<div class="trace" aria-label="Execution trace">
    <div class="trace-head">
      <span class="ttl"><${Icon} name="flow" cls="sm" />Execution trace ${running && html`<span class="badge accent"><span class="spinner" style="width:10px;height:10px"></span>live</span>`}</span>
      <span class="stats"><span><b>${agents.size}</b> agent${agents.size === 1 ? "" : "s"}</span><span><b>${llm.length}</b> model calls</span>
        <span><b>${tools}</b> tool calls</span><span><b>${fmt.secs(total)}</b></span><span><b>${fmt.usd(cost)}</b></span></span>
    </div>
    <div class="pipeline">${nodes.map((n, i) => html`
      ${i > 0 && html`<span class=${"pedge" + (n.state === "done" || n.state === "warn" ? " done" : "")}></span>`}
      <div class=${"pnode " + n.state} title=${n.state === "skipped" ? "Not executed for this request" : ""}>
        <span class="dot"><${Icon} name=${n.icon} cls="sm" /></span><span class="nm">${n.name}</span>
        <span class="st">${n.label || (n.state === "skipped" ? "not needed" : n.state === "active" ? "running" : n.state === "pending" ? "" : "")}</span></div>`)}
    </div>
    <div class="steps">${steps.map(s => html`<${Step} key=${s.key} s=${s} msg=${msg} />`)}</div>
    <div class="trace-note">Operational trace of what actually ran: agents, tools, retrieved evidence and checks. Private model reasoning is not shown.</div>
  </div>`;
}
