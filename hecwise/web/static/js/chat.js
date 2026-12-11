// Conversation view: welcome screen, thread, live execution, composer with Web / Workflow toggles.
import { html, useState, useEffect, useRef, useLayoutEffect, useStore, store, api, go, toast, fmt, greeting, QUALITY, copyText } from "./lib.js";
import { Icon } from "./icons.js";
import { renderMarkdown, enhance } from "./markdown.js";
import { Trace, liveLabel } from "./trace.js";
import { savePrefs, refreshConversations } from "./actions.js";
import { openAttachment, attIcon, DELETED_NOTE } from "./sources.js";

// Accepted attachment types (validated again, by content, on the server).
const ATT_EXT = ["pdf", "docx", "xlsx", "csv", "txt", "md", "png", "jpg", "jpeg", "webp", "gif"];
const ATT_ACCEPT = ".pdf,.docx,.xlsx,.csv,.txt,.md,.png,.jpg,.jpeg,.webp,.gif";
const ATT_MAX_MB = 20, ATT_MAX = 10;
const DEFAULT_ATT_PROMPT = "Please analyse the attached file(s): summarize the key content and anything relevant to the course.";
const extOf = n => (n.includes(".") ? n.split(".").pop() : "").toLowerCase();
const kindOf = ext => ["png", "jpg", "jpeg", "webp", "gif"].includes(ext) ? "image" : ext === "xlsx" ? "xlsx" : ext === "csv" ? "csv" : ext === "pdf" ? "pdf" : ext === "docx" ? "docx" : "text";
const attUrl = (cid, id) => `/api/conversations/${encodeURIComponent(cid)}/attachments/${id}/file`;
let attSeq = 0;

const pendingRuns = {};   // convId -> {runId, userText} handed over when a new chat is created

const SUGGESTIONS = [
  { icon: "book", title: "Explore a course concept", text: "Explain the difference between generative AI and AI agents as presented in the course, with an accounting example." },
  { icon: "paper", title: "Analyze a scientific paper", text: "Analyse Kokina et al. (2025): research question, method, main results and limitations, with page references." },
  { icon: "layers", title: "Compare research", text: "Compare what Lebovitz et al. (2022) and Cao et al. (2024) say about how AI changes professional expertise." },
  { icon: "workflow", title: "Design an agentic workflow", text: "Design an agentic workflow for monthly variance analysis in a controlling team, using the course's seven-step method." },
  { icon: "briefcase", title: "Prepare the Lilli case", text: "Using the Lilli case brief, what decision do McKinsey's Senior Partners face, and what are the main options?" },
  { icon: "calculator", title: "Run a financial calculation", text: "An AI project costs CHF 200,000 and saves CHF 70,000 per year for 5 years. What are the NPV at 8% and the payback period?" },
];

// ------------------------------------------------------------------ message pieces
function QualityBadge({ status }) {
  const q = QUALITY[status] || { label: status, kind: "neutral", icon: "info", tip: "" };
  return html`<span class=${"quality " + q.kind} data-tip=${q.tip || null}><${Icon} name=${q.icon} cls="sm" />${q.label}</span>`;
}

function SourceChips({ msg }) {
  const src = msg.sources || [];
  const att = src.filter(s => s.kind === "attachment").length;
  const kb = src.filter(s => s.kind === "kb").length, web = src.filter(s => s.kind === "web").length, calc = src.filter(s => s.kind === "calc").length;
  const open = () => store.set({ panel: { kind: "sources", msg, sel: src[0] && src[0].id } });
  return html`
    ${att > 0 && html`<button class="src-chip att" onClick=${open}><${Icon} name="clip" cls="sm" /><span class="n">${att}</span> attachment source${att > 1 ? "s" : ""}</button>`}
    ${kb > 0 && html`<button class="src-chip" onClick=${open}><${Icon} name="book" cls="sm" /><span class="n">${kb}</span> course source${kb > 1 ? "s" : ""}</button>`}
    ${web > 0 && html`<button class="src-chip" onClick=${open}><${Icon} name="globe" cls="sm" /><span class="n">${web}</span> web source${web > 1 ? "s" : ""}</button>`}
    ${calc > 0 && html`<button class="src-chip" onClick=${open}><${Icon} name="calculator" cls="sm" /><span class="n">${calc}</span> calculation${calc > 1 ? "s" : ""}</button>`}`;
}

function Answer({ msg }) {
  const ref = useRef();
  const htmlStr = useState(() => renderMarkdown(msg.answer))[0];
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ids = new Set((msg.sources || []).map(s => s.id));
    el.querySelectorAll(".cite").forEach(b => {
      const id = b.dataset.cite;
      const s = (msg.sources || []).find(x => x.id === id);
      if (!ids.has(id)) { b.classList.add("missing"); b.title = "Source not available"; return; }
      b.classList.add(s.kind === "web" ? "web" : s.kind === "calc" ? "calc" : s.kind === "attachment" ? "att" : "kb");
      if (s.unavailable) b.classList.add("gone");
      b.title = s.kind === "kb" ? `${s.citation || s.title}, p. ${s.page}` : s.kind === "web" ? (s.title || s.url)
        : s.kind === "attachment" ? (s.unavailable ? `${s.title} — deleted attachment` : `Your attachment: ${s.title}${s.page ? `, p. ${s.page}` : ""}`) : "Deterministic calculation";
    });
    enhance(el);
  }, []);
  function onClick(e) {
    const b = e.target.closest(".cite");
    if (b && !b.classList.contains("missing")) store.set({ panel: { kind: "sources", msg, sel: b.dataset.cite } });
  }
  return html`<div class="prose" ref=${ref} onClick=${onClick} dangerouslySetInnerHTML=${{ __html: htmlStr }}></div>`;
}

function MsgAttachments({ items, cid }) {
  if (!items || !items.length) return null;
  return html`<div class="msg-atts">${items.map(a => html`<button class=${"att-chip sent" + (a.deleted ? " deleted" : "")} disabled=${a.deleted || !cid}
      data-tip=${a.deleted ? DELETED_NOTE : "Open attachment"} onClick=${() => openAttachment(a.id, 1)}>
    ${a.kind === "image" && !a.deleted && cid ? html`<img class="thumb" src=${attUrl(cid, a.id)} alt="" loading="lazy" />` : html`<${Icon} name=${attIcon(a.kind)} cls="sm" />`}
    <span class="nm">${a.name}</span>${a.deleted && html`<span class="st">deleted</span>`}</button>`)}</div>`;
}

function UserMessage({ msg, busy, onEdit, cid }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(msg.user_text);
  if (editing) return html`<div class="msg-user"><div class="edit-box">
    <textarea class="textarea" value=${text} onInput=${e => setText(e.target.value)} maxlength="8000" autofocus></textarea>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:8px">
      <button class="btn sm ghost" onClick=${() => { setEditing(false); setText(msg.user_text); }}>Cancel</button>
      <button class="btn sm primary" disabled=${!text.trim() || busy} onClick=${() => { setEditing(false); onEdit(text.trim()); }}>Save & regenerate</button>
    </div></div></div>`;
  return html`<div class="msg-user">
    <${MsgAttachments} items=${msg.attachments} cid=${cid} />
    <div class="uacts">${!busy && html`<button class="icon-btn" aria-label="Edit message" data-tip="Edit and regenerate" onClick=${() => setEditing(true)}><${Icon} name="edit" cls="sm" /></button>`}</div>
    <div class="bubble">${msg.user_text}</div></div>`;
}

function AssistantMessage({ msg, flowOn, busy, isLast, onRegenerate, onFeedback }) {
  const [showTrace, setShowTrace] = useState(null);
  const traceVisible = showTrace === null ? flowOn : showTrace;
  return html`<div class="msg-ai">
    <img class="ai-mark" src="/static/img/mark.svg" alt="HECwise" />
    <div class="ai-body">
      <${Answer} msg=${msg} />
      <div class="ai-meta">
        <${QualityBadge} status=${msg.quality_status} />
        <${SourceChips} msg=${msg} />
        ${!!msg.web_enabled && html`<span class="badge web" data-tip="Web access was on for this answer"><${Icon} name="globe" cls="sm" />Web on</span>`}
        ${(msg.warnings || []).length > 0 && html`<span class="badge warn" data-tip=${msg.warnings.join(" ")}><${Icon} name="alert" cls="sm" />Note</span>`}
      </div>
      ${traceVisible && html`<${Trace} events=${msg.trace || []} running=${false} msg=${msg} />`}
      <div class="ai-actions">
        <button class="icon-btn" aria-label="Copy answer" data-tip="Copy" onClick=${() => copyText(msg.answer)}><${Icon} name="copy" cls="sm" /></button>
        <button class="icon-btn" aria-label="Regenerate" data-tip=${isLast ? "Regenerate" : "Regenerate (removes the later messages)"} disabled=${busy}
          onClick=${() => onRegenerate(msg.turn_index, isLast)}><${Icon} name="refresh" cls="sm" /></button>
        <button class=${"icon-btn" + (traceVisible ? " active" : "")} aria-label="Execution trace" data-tip="Execution trace" onClick=${() => setShowTrace(!traceVisible)}><${Icon} name="flow" cls="sm" /></button>
        <span class="sep"></span>
        <button class=${"icon-btn" + (msg.feedback === "up" ? " active" : "")} aria-label="Good answer" data-tip="Good answer" onClick=${() => onFeedback(msg, msg.feedback === "up" ? null : "up")}><${Icon} name="up" cls="sm" /></button>
        <button class=${"icon-btn" + (msg.feedback === "down" ? " active" : "")} aria-label="Bad answer" data-tip="Bad answer" onClick=${() => onFeedback(msg, msg.feedback === "down" ? null : "down")}><${Icon} name="down" cls="sm" /></button>
        <span class="cost">${fmt.secs(msg.latency_s)} · ${fmt.usd(msg.cost_usd)}</span>
      </div>
    </div></div>`;
}

function LiveTurn({ run, flowOn, onStop, onRetry, cid }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 500); return () => clearInterval(t); }, []);
  const elapsed = (now - run.started) / 1000;
  return html`<div class="turn">
    <div class="msg-user"><${MsgAttachments} items=${run.atts} cid=${cid} /><div class="bubble">${run.userText}</div></div>
    <div class="msg-ai"><img class="ai-mark" src="/static/img/mark.svg" alt="" />
      <div class="ai-body">
        ${run.status === "running" && html`<div class="live" aria-live="polite">
          <span class="live-dots"><i></i><i></i><i></i></span>
          <span class="label" key=${liveLabel(run.events)}>${liveLabel(run.events)}</span>
          <span class="elapsed">${elapsed.toFixed(0)} s</span></div>
          <div class="hint" style="margin-top:4px">The answer is shown once its checks are complete — drafts are never presented as verified.</div>`}
        ${run.status === "error" && html`<div class="err-box" role="alert"><${Icon} name="alert" /><div>${run.error}</div>
          <button class="btn sm" onClick=${onRetry}><${Icon} name="refresh" cls="sm" />Retry</button></div>`}
        ${run.status === "cancelled" && html`<div class="notice info"><${Icon} name="info" />Stopped. No answer was saved for this message.
          <button class="btn sm" style="margin-left:auto" onClick=${onRetry}>Send again</button></div>`}
        ${flowOn && run.events.length > 0 && html`<${Trace} events=${run.events} running=${run.status === "running"} />`}
      </div></div></div>`;
}

// ------------------------------------------------------------------ composer
function AttachChip({ a, cid, onRemove }) {
  const thumb = a.kind === "image" ? (a.thumb || (a.id && cid ? attUrl(cid, a.id) : null)) : null;
  const status = a.status === "uploading" ? "Uploading & extracting…" : a.status === "error" ? a.error
    : a.kind === "image" ? (a.width ? `${a.width}×${a.height}` : "image") : `${a.pages || 1} ${a.kind === "xlsx" ? "sheet" : "page"}${(a.pages || 1) === 1 ? "" : "s"}`;
  return html`<div class=${"att-chip " + a.status} title=${a.status === "error" ? a.error : (a.warnings || []).join(" ") || a.name}>
    ${thumb ? html`<img class="thumb" src=${thumb} alt="" />` : html`<span class="ic"><${Icon} name=${a.status === "error" ? "alert" : attIcon(a.kind)} cls="sm" /></span>`}
    <span class="meta"><span class="nm">${a.name}</span><span class="st">${a.status === "uploading" && html`<span class="spinner"></span>`}${status}${(a.warnings || []).length > 0 && a.status === "ready" ? " · note" : ""}</span></span>
    <button class="x" aria-label=${"Remove " + a.name} disabled=${a.status === "uploading"} onClick=${() => onRemove(a)}><${Icon} name="x" cls="sm" /></button>
  </div>`;
}

function PrivacyNotice({ onAccept, onCancel }) {
  return html`<div class="overlay" onClick=${e => e.target === e.currentTarget && onCancel()}><div class="modal" role="dialog" aria-modal="true" aria-labelledby="att-notice-h">
    <div class="modal-head"><div><h2 id="att-notice-h">Before you attach files</h2><p>How HECwise handles your attachments</p></div></div>
    <div class="modal-body"><ul class="notice-list">
      <li><b>Private to you.</b> Files stay in this conversation and your account. They are never added to the shared course knowledge base, and other users cannot see them.</li>
      <li><b>Processed by external AI.</b> To answer, the extracted text and images are sent to the AI model provider (Anthropic) together with your question, like your messages are.</li>
      <li><b>No confidential material you are not allowed to share.</b> Do not upload documents whose licence or confidentiality terms forbid external AI processing. Restricted course cases are blocked automatically.</li>
      <li><b>Web search is filtered.</b> When Web access is on, queries containing details from your files are blocked before they reach the search provider.</li>
      <li><b>You stay in control.</b> Files are kept until you delete them or the conversation. Deleting removes the file, its extracted text and stored passages; earlier answers may still contain information derived from it.</li>
    </ul></div>
    <div class="modal-foot"><button class="btn ghost" onClick=${onCancel}>Cancel</button><button class="btn primary" onClick=${onAccept}>I understand, continue</button></div>
  </div></div>`;
}

function Composer({ value, setValue, onSend, onStop, busy, webOn, onWeb, flowOn, onFlow, webAllowed, inputRef, atts, cid, onFiles, onRemoveAtt }) {
  const fileRef = useRef();
  const uploading = atts.some(a => a.status === "uploading");
  const ready = atts.some(a => a.status === "ready");
  const canSend = (value.trim() || ready) && !uploading;
  function onPaste(e) {
    const files = [...(e.clipboardData && e.clipboardData.files || [])];
    if (!files.length) return;
    if (!e.clipboardData.getData("text/plain")) e.preventDefault();
    onFiles(files, true);
  }
  useLayoutEffect(() => {
    const el = inputRef.current; if (!el) return;
    el.style.height = "auto"; el.style.height = Math.min(el.scrollHeight, 260) + "px";
  }, [value]);
  const tooLong = value.length > 8000;
  return html`<div class="composer-wrap"><div class="composer">
    ${atts.length > 0 && html`<div class="att-row" aria-label="Attached files">${atts.map(a => html`<${AttachChip} key=${a.key} a=${a} cid=${cid} onRemove=${onRemoveAtt} />`)}</div>`}
    <textarea ref=${inputRef} rows="1" placeholder=${atts.length ? "Ask about your file(s), or press Enter to analyse them…" : "Ask about the course, a paper, a method, the Lilli case… (FR / EN)"} value=${value}
      onInput=${e => setValue(e.target.value)} aria-label="Message" onPaste=${onPaste}
      onKeyDown=${e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!busy && canSend && !tooLong) onSend(); } }}></textarea>
    <div class="composer-bar">
      <input type="file" ref=${fileRef} multiple accept=${ATT_ACCEPT} hidden onChange=${e => { onFiles([...e.target.files]); e.target.value = ""; }} />
      <button class="toggle-pill attach" aria-label="Attach files" disabled=${busy}
        data-tip="Attach PDF, Word, Excel, CSV, text or images (max 20 MB each). You can also drop files here or paste a screenshot."
        onClick=${() => fileRef.current && fileRef.current.click()}><${Icon} name="clip" cls="sm" /><span class="lbl">Attach</span></button>
      <button class=${"toggle-pill web" + (webOn ? " on" : "")} onClick=${onWeb} disabled=${!webAllowed && !webOn} aria-pressed=${webOn}
        data-tip=${!webAllowed ? "Web access has been disabled by an administrator." : webOn ? "Web on: HECwise may add public web sources, always labelled as external. Course content is never sent to web search." : "Web off: answers use the course knowledge base only (and general knowledge, labelled as such)."}>
        <${Icon} name="globe" cls="sm" /><span class="lbl">Web</span><span class="state">${webOn ? "On" : "Off"}</span></button>
      <button class=${"toggle-pill flow" + (flowOn ? " on" : "")} onClick=${onFlow} aria-pressed=${flowOn}
        data-tip="Show the real execution behind each answer: scope decision, agents, retrieval, tools, verification and the final quality gate.">
        <${Icon} name="flow" cls="sm" /><span class="lbl">Workflow</span><span class="state">${flowOn ? "On" : "Off"}</span></button>
      <span class="grow"></span>
      ${value.length > 6000 && html`<span class="count" style=${tooLong ? "color:var(--bad)" : ""}>${value.length}/8000</span>`}
      ${busy ? html`<button class="send stop" aria-label="Stop generating" data-tip="Stop" onClick=${onStop}><${Icon} name="stop" cls="sm" /></button>`
        : html`<button class="send" aria-label="Send" disabled=${!canSend || tooLong} data-tip=${uploading ? "Wait for the upload to finish" : null} onClick=${onSend}><${Icon} name="send" /></button>`}
    </div></div>
    <div class="composer-foot">HECwise can make mistakes. Check important information in the cited sources.</div>
  </div>`;
}

// ------------------------------------------------------------------ view
export function ChatView({ convId }) {
  const { prefs, flags, user, newChatNonce, composeDraft } = useStore(s => ({ prefs: s.prefs, flags: s.flags, user: s.user, newChatNonce: s.newChatNonce, composeDraft: s.composeDraft }));
  const [conv, setConv] = useState(null);
  const [messages, setMessages] = useState([]);
  const [loading, setLoading] = useState(false);
  const [notFound, setNotFound] = useState(false);
  const [run, setRun] = useState(null);
  const [text, setText] = useState("");
  const [localWeb, setLocalWeb] = useState(!!prefs.web_default);
  const [editingTitle, setEditingTitle] = useState(false);
  const [scrolled, setScrolled] = useState(false);
  const [atts, setAtts] = useState([]);            // composer chips: not yet sent
  const [convAtts, setConvAtts] = useState([]);    // every attachment of the conversation
  const [dragging, setDragging] = useState(false);
  const [notice, setNotice] = useState(null);      // files waiting for the privacy notice
  const draftConv = useRef(null);                  // conversation created by an upload in a new chat
  const dragDepth = useRef(0);
  const attNonce = useStore(s => s.attNonce);
  const esRef = useRef(null);
  const viewRef = useRef();
  const inputRef = useRef();
  const flowOn = !!prefs.show_workflow;
  const webOn = conv ? !!conv.web_enabled : localWeb;

  const scrollDown = (smooth = true) => requestAnimationFrame(() => {
    const v = viewRef.current; if (v) v.scrollTo({ top: v.scrollHeight, behavior: smooth ? "smooth" : "auto" });
  });

  function closeStream() { if (esRef.current) { esRef.current.close(); esRef.current = null; } }

  function attach(runId, userText, cid, after = 0, existing = null, atts = null) {
    closeStream();
    const state = existing || { id: runId, userText, atts: atts || [], events: [], status: "running", started: Date.now() };
    setRun({ ...state });
    store.set(s => ({ runs: { ...s.runs, [cid]: runId } }));
    const es = new EventSource(`/api/runs/${runId}/events?after=${after}`);
    esRef.current = es;
    let last = after;
    es.onmessage = ev => {
      const e = JSON.parse(ev.data); last = e.n || last + 1;
      if (e.type === "done") {
        closeStream(); setRun(null); clearRun(cid);
        setMessages(ms => [...ms.filter(m => m.turn_index < e.message.turn_index), e.message]);
        refreshConversations(); scrollDown();
        api(`/api/conversations/${cid}/attachments`).then(r => setConvAtts(r.attachments || [])).catch(() => {});
        if (e.message.turn_index === 0) api(`/api/conversations/${cid}`).then(c => setConv(cv => cv && cv.id === cid ? { ...cv, title: c.conversation.title } : cv)).catch(() => {});
        return;
      }
      if (e.type === "error" || e.type === "cancelled") {
        closeStream(); clearRun(cid);
        setRun(r => r && { ...r, status: e.type, error: e.error || "", events: [...r.events, e] });
        return;
      }
      setRun(r => r && { ...r, events: [...r.events, e] });
    };
    es.onerror = () => {
      // reconnect from the last received event if the stream dropped while running
      closeStream();
      setRun(r => {
        if (r && r.status === "running") setTimeout(() => attach(runId, userText, cid, last, { ...r }), 1500);
        return r;
      });
    };
  }
  function clearRun(cid) { store.set(s => { const runs = { ...s.runs }; delete runs[cid]; return { runs }; }); }

  async function load(id) {
    setLoading(true); setNotFound(false);
    try {
      const r = await api(`/api/conversations/${id}`);
      setConv(r.conversation); setMessages(r.messages); syncAtts(r.attachments || []);
      const pend = pendingRuns[id]; delete pendingRuns[id];
      const turnAtts = n => (r.attachments || []).filter(a => a.turn === n);
      if (r.active_run) attach(r.active_run.id, r.active_run.user_text, id, 0, null, turnAtts(r.messages.length));
      else if (pend) attach(pend.runId, pend.userText, id, 0, null, pend.atts);
      scrollDown(false);
    } catch (e) {
      if (e.status === 404) setNotFound(true); else toast(e.message, "bad");
    } finally { setLoading(false); }
  }

  useEffect(() => {
    closeStream(); setRun(null); setEditingTitle(false);
    if (convId) load(convId);
    else { setConv(null); setMessages([]); setNotFound(false); setLocalWeb(!!store.get().prefs.web_default); setAtts([]); setConvAtts([]); draftConv.current = null; }
    return closeStream;
  }, [convId]);

  useEffect(() => { if (!convId) { setText(""); setAtts([]); draftConv.current = null; inputRef.current && inputRef.current.focus(); } }, [newChatNonce]);

  // an attachment was deleted from the panel: refresh chips and the stored messages (sources are scrubbed)
  useEffect(() => {
    if (!attNonce || !convId) return;
    api(`/api/conversations/${convId}`).then(r => { setMessages(r.messages); syncAtts(r.attachments || []); }).catch(() => {});
  }, [attNonce]);

  // ---------------------------------------------------------------- attachments
  function syncAtts(list) {
    setConvAtts(list);
    setAtts(cur => {
      const server = list.filter(a => a.turn == null && !a.deleted).map(a => ({ ...a, key: a.id, status: "ready" }));
      const local = cur.filter(a => a.status !== "ready" || !server.some(x => x.id === a.id));
      return [...server, ...local.filter(a => a.status !== "ready")];
    });
  }
  const targetConv = () => convId || draftConv.current;

  async function onFiles(files, pasted = false) {
    if (!files.length) return;
    if (run && run.status === "running") { toast("Wait for the current answer to finish before attaching files.", "bad"); return; }
    if (!store.get().prefs.attach_notice_ack) { setNotice(files.map(f => ({ f, pasted }))); return; }
    uploadAll(files.map(f => ({ f, pasted })));
  }

  async function uploadAll(list) {
    const live = convAtts.filter(a => !a.deleted).length + atts.filter(a => a.status === "uploading" || a.status === "ready").filter(a => !convAtts.some(c => c.id === a.id)).length;
    let room = ATT_MAX - live;
    let cid = targetConv();
    for (const { f, pasted } of list) {
      let name = f.name || "file";
      if (pasted && (/^image\.\w+$/i.test(name) || !f.name)) {
        const d = new Date(), z = n => String(n).padStart(2, "0");
        name = `screenshot-${d.getFullYear()}${z(d.getMonth() + 1)}${z(d.getDate())}-${z(d.getHours())}${z(d.getMinutes())}${z(d.getSeconds())}.${extOf(f.name || "x.png") || "png"}`;
      }
      const ext = extOf(name), key = "u" + (++attSeq);
      const chip = { key, name, size: f.size, kind: kindOf(ext), status: "uploading", thumb: kindOf(ext) === "image" ? URL.createObjectURL(f) : null };
      const fail = msg => setAtts(a => [...a.filter(x => x.key !== key), { ...chip, status: "error", error: msg }]);
      if (!ATT_EXT.includes(ext)) { fail(ext === "doc" || ext === "xls" ? `.${ext} is not supported: save it as .${ext}x and attach it again.` : ext === "heic" ? "HEIC photos are not supported: export as JPEG or PNG." : "Unsupported file type."); continue; }
      if (f.size > ATT_MAX_MB * 1048576) { fail(`Larger than ${ATT_MAX_MB} MB.`); continue; }
      if (room <= 0) { fail(`A conversation can hold at most ${ATT_MAX} attachments.`); continue; }
      room--;
      setAtts(a => [...a, chip]);
      try {
        if (!cid) {
          const c = await api("/api/conversations", { method: "POST", body: { web_enabled: localWeb } });
          cid = draftConv.current = c.id;
        }
        const fd = new FormData(); fd.append("file", f, name);
        const meta = await api(`/api/conversations/${cid}/attachments`, { method: "POST", form: fd });
        setAtts(a => a.map(x => x.key === key ? { ...meta, key, thumb: chip.thumb, status: "ready" } : x));
        setConvAtts(c => [...c, meta]);
      } catch (e) {
        if (e.status === 428) store.set(s => ({ prefs: { ...s.prefs, attach_notice_ack: false } }));
        fail(e.message);
      }
    }
  }

  async function removeAtt(a) {
    if (a.status !== "ready" || !a.id) { setAtts(x => x.filter(y => y.key !== a.key)); return; }
    try {
      await api(`/api/conversations/${targetConv()}/attachments/${a.id}`, { method: "DELETE" });
      setAtts(x => x.filter(y => y.key !== a.key));
      setConvAtts(c => c.map(y => y.id === a.id ? { ...y, deleted: true } : y));
      if (a.thumb) URL.revokeObjectURL(a.thumb);
    } catch (e) { toast(e.message, "bad"); }
  }

  function dragEvt(e, kind) {
    if (!e.dataTransfer || ![...e.dataTransfer.types].includes("Files")) return;
    e.preventDefault();
    if (kind === "enter") { dragDepth.current++; setDragging(true); }
    else if (kind === "leave") { if (--dragDepth.current <= 0) { dragDepth.current = 0; setDragging(false); } }
    else if (kind === "drop") { dragDepth.current = 0; setDragging(false); if (!busy) onFiles([...e.dataTransfer.files]); }
  }

  // drafts launched from the Prompt Library / Skills pages
  useEffect(() => {
    if (!composeDraft || convId) return;
    store.set({ composeDraft: null });
    if (composeDraft.send) sendText(composeDraft.text);
    else { setText(composeDraft.text); setTimeout(() => inputRef.current && inputRef.current.focus(), 50); }
  }, [composeDraft]);

  async function sendText(t, retryAtts = null) {
    const sendAtts = retryAtts || atts.filter(a => a.status === "ready");
    if (!retryAtts && atts.some(a => a.status === "uploading")) return;
    const msg = (t ?? text).trim() || (sendAtts.length ? DEFAULT_ATT_PROMPT : "");
    if (!msg || run && run.status === "running") return;
    const ids = sendAtts.map(a => a.id);
    const summary = sendAtts.map(a => ({ id: a.id, name: a.name, kind: a.kind, ext: a.ext, size: a.size, pages: a.pages }));
    setText("");
    if (!retryAtts) setAtts(a => a.filter(x => x.status !== "ready" && x.status !== "error"));
    try {
      const body = { text: msg, attachment_ids: ids };
      if (!convId) {
        const cid = draftConv.current || (await api("/api/conversations", { method: "POST", body: { web_enabled: localWeb } })).id;
        const r = await api(`/api/conversations/${cid}/messages`, { method: "POST", body });
        pendingRuns[cid] = { runId: r.run_id, userText: msg, atts: summary };
        draftConv.current = null;
        refreshConversations();
        go(`#/c/${cid}`);
      } else {
        const r = await api(`/api/conversations/${convId}/messages`, { method: "POST", body });
        attach(r.run_id, msg, convId, 0, null, summary); scrollDown();
        setConvAtts(c => c.map(a => ids.includes(a.id) ? { ...a, turn: messages.length } : a));
      }
    } catch (e) { toast(e.message, "bad"); setText(t ?? text); if (!retryAtts) setAtts(a => [...sendAtts, ...a]); }
  }

  async function stop() {
    if (!run) return;
    try { await api(`/api/runs/${run.id}/cancel`, { method: "POST" }); } catch (e) { toast(e.message, "bad"); }
  }

  function retry() {
    const t = run && run.userText, a = run && run.atts || [];
    setRun(null);
    if (t) sendText(t, a.length ? a.filter(x => convAtts.some(c => c.id === x.id && !c.deleted)) : null);
  }

  async function regenerate(turnIndex, isLast) {
    if (!isLast && !confirm("Regenerating this answer removes the messages that follow it. Continue?")) return;
    try {
      const target = messages.find(m => m.turn_index === turnIndex);
      const r = await api(`/api/conversations/${convId}/regenerate`, { method: "POST", body: { turn_index: turnIndex } });
      setMessages(ms => ms.filter(m => m.turn_index < turnIndex));
      attach(r.run_id, target.user_text, convId); scrollDown();
    } catch (e) { toast(e.message, "bad"); }
  }

  async function editMessage(turnIndex, newText) {
    try {
      const r = await api(`/api/conversations/${convId}/edit`, { method: "POST", body: { turn_index: turnIndex, text: newText } });
      setMessages(ms => ms.filter(m => m.turn_index < turnIndex));
      attach(r.run_id, newText, convId); scrollDown();
    } catch (e) { toast(e.message, "bad"); }
  }

  async function feedback(msg, rating) {
    try {
      await api(`/api/messages/${msg.id}/feedback`, { method: "POST", body: { rating } });
      setMessages(ms => ms.map(m => m.id === msg.id ? { ...m, feedback: rating } : m));
      if (rating) toast("Thanks for your feedback");
    } catch (e) { toast(e.message, "bad"); }
  }

  async function toggleWeb() {
    const next = !webOn;
    if (!conv) { setLocalWeb(next); return; }
    try { setConv(await api(`/api/conversations/${conv.id}/web`, { method: "PUT", body: { enabled: next } })); toast(next ? "Web access on for this conversation" : "Web access off"); }
    catch (e) { toast(e.message, "bad"); }
  }

  async function saveTitle(t) {
    setEditingTitle(false);
    if (!t.trim() || t === conv.title) return;
    try { setConv(await api(`/api/conversations/${conv.id}`, { method: "PATCH", body: { title: t.trim() } })); refreshConversations(); }
    catch (e) { toast(e.message, "bad"); }
  }

  const busy = !!(run && run.status === "running");
  const composer = html`<${Composer} value=${text} setValue=${setText} onSend=${() => sendText()} onStop=${stop} busy=${busy}
    webOn=${webOn} onWeb=${toggleWeb} flowOn=${flowOn} onFlow=${() => savePrefs({ show_workflow: !flowOn })}
    webAllowed=${flags.web_allowed !== false} inputRef=${inputRef} atts=${atts} cid=${targetConv()} onFiles=${onFiles} onRemoveAtt=${removeAtt} />`;
  const shownAtts = convAtts.filter(a => !(a.deleted && a.turn == null));

  if (notFound) return html`<div class="view"><div class="page narrow"><div class="empty"><${Icon} name="chat" />
    <b>Conversation not found</b>It may have been deleted, or it belongs to another account.<br /><br />
    <a class="btn" href="#/">Start a new chat</a></div></div></div>`;

  const empty = !convId && !run;
  return html`<div class=${"view" + (dragging ? " dropping" : "")} ref=${viewRef} onScroll=${e => setScrolled(e.target.scrollTop > 8)}
    onDragEnter=${e => dragEvt(e, "enter")} onDragOver=${e => dragEvt(e, "over")} onDragLeave=${e => dragEvt(e, "leave")} onDrop=${e => dragEvt(e, "drop")}>
    ${dragging && html`<div class="drop-overlay" aria-hidden="true"><div><${Icon} name="clip" /><b>Drop files to attach</b><span>PDF, Word, Excel, CSV, text or images · private to this conversation</span></div></div>`}
    ${notice && html`<${PrivacyNotice} onCancel=${() => setNotice(null)}
      onAccept=${async () => { const files = notice; setNotice(null); await savePrefs({ attach_notice_ack: true }); uploadAll(files); }} />`}
    <div class="chat">
      ${!empty && html`<div class=${"chat-head" + (scrolled ? " scrolled" : "")}>
        ${conv && (editingTitle
          ? html`<input class="title-edit" value=${conv.title} autofocus maxlength="120" onBlur=${e => saveTitle(e.target.value)}
              onKeyDown=${e => { if (e.key === "Enter") saveTitle(e.target.value); if (e.key === "Escape") setEditingTitle(false); }} />`
          : html`<div class="title" title="Rename" onClick=${() => setEditingTitle(true)}>${conv.title}</div>`)}
        <span class="spacer"></span>
        ${shownAtts.length > 0 && html`<button class="badge att btnlike" data-tip="Files attached to this conversation (private)"
          onClick=${() => store.set({ panel: { kind: "atts", cid: convId, nonce: Date.now() } })}><${Icon} name="clip" cls="sm" />${shownAtts.filter(a => !a.deleted).length} attachment${shownAtts.filter(a => !a.deleted).length === 1 ? "" : "s"}</button>`}
        ${webOn && html`<span class="badge web"><${Icon} name="globe" cls="sm" />Web access on</span>`}
      </div>`}
      ${empty ? html`<div class="welcome">
          <img class="mark" src="/static/img/mark.svg" alt="" />
          <h1>${greeting()}, <em>${(user.display_name || "").split(" ")[0]}</em>.</h1>
          <p class="sub">What would you like to learn, analyze or apply today?</p>
          <div class="suggestions">${SUGGESTIONS.map((s, i) => html`<button class="suggestion" style=${`animation-delay:${0.12 + i * 0.04}s`}
            onClick=${() => { setText(s.text); inputRef.current && inputRef.current.focus(); }}>
            <span class="ic"><${Icon} name=${s.icon} /></span><b>${s.title}</b><span>${s.text}</span></button>`)}</div>
        </div>`
      : html`<div class="thread">
          ${loading && !messages.length && html`<div class="skeleton" style="height:80px;margin:20px 0"></div><div class="skeleton" style="height:160px"></div>`}
          ${messages.map((m, i) => html`<div class="turn" key=${m.id}>
            <${UserMessage} msg=${m} busy=${busy} cid=${convId} onEdit=${t => editMessage(m.turn_index, t)} />
            <${AssistantMessage} msg=${m} flowOn=${flowOn} busy=${busy} isLast=${i === messages.length - 1}
              onRegenerate=${regenerate} onFeedback=${feedback} /></div>`)}
          ${run && html`<${LiveTurn} run=${run} flowOn=${flowOn} onStop=${stop} onRetry=${retry} cid=${convId} />`}
        </div>`}
      ${composer}
    </div></div>`;
}
