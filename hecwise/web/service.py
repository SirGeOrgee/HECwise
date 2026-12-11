"""Web service layer: binds the shared HECwise engine to users, the app database,
background runs with live execution events, and administrative jobs.

The intelligence layer is not duplicated: every chat turn goes through
`HECwise.chat` (the same pipeline the CLI uses). This module only adds ownership,
persistence per user, quotas, streaming and cancellation.
"""
from __future__ import annotations

import contextvars
import os
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime

from hecwise.agents.orchestrator import STATUS_TEXT
from hecwise.attachments import MAX_PER_CONVERSATION, AttachmentError, AttachmentMeta
from hecwise.engine import HECwise
from hecwise.ops import trace
from hecwise.security.policy import Manifest, evaluate
from hecwise.session import Conversation
from hecwise.web.appdb import AppDB

# runtime settings an administrator may change from the interface (validated)
OVERRIDE_DEFAULTS = {
    "web_allowed": True,              # global kill switch for web research
    "verification_mode": "auto",      # auto | always
    "student_daily_turns": 80,
    "student_daily_cost_usd": 5.0,
}
MAX_MESSAGE_CHARS = 8000
MAX_PARALLEL_RUNS = 4
RUN_RETENTION_S = 15 * 60


def midnight_ts() -> float:
    now = datetime.now()
    return datetime(now.year, now.month, now.day).timestamp()


# ------------------------------------------------------------------ engine
class WebEngine(HECwise):
    """HECwise with conversation state persisted in the app database, per user."""

    def __init__(self, appdb: AppDB, **kw):
        super().__init__(**kw)
        self.appdb = appdb

    def persist(self, conv: Conversation) -> None:
        self.appdb.save_state(conv.id, conv.owner, conv.to_dict(), conv.web_enabled)


# -------------------------------------------------------------------- runs
@dataclass
class Run:
    id: str
    user_id: str
    conv_id: str
    user_text: str
    status: str = "running"            # running | done | error | cancelled
    events: list = field(default_factory=list)
    cancel: threading.Event = field(default_factory=threading.Event)
    cond: threading.Condition = field(default_factory=threading.Condition)
    created: float = field(default_factory=time.time)
    finished: float | None = None

    def push(self, event: dict) -> None:
        with self.cond:
            event = dict(event)
            event["n"] = len(self.events) + 1
            self.events.append(event)
            self.cond.notify_all()

    def finish(self, status: str, **data) -> None:
        self.status = status
        self.finished = time.time()
        self.push({"type": status, **data})


class QuotaError(Exception):
    pass


class Service:
    def __init__(self, engine: WebEngine, appdb: AppDB, traffic_source: str | None = None):
        self.engine = engine
        self.appdb = appdb
        self.rt = engine.runtime
        self.traffic_source = traffic_source or os.environ.get("HECWISE_TRAFFIC_SOURCE", "web")
        self.pool = ThreadPoolExecutor(max_workers=MAX_PARALLEL_RUNS, thread_name_prefix="hecwise-run")
        self.runs: dict[str, Run] = {}
        self.runs_lock = threading.Lock()
        self.ingest_job: dict | None = None
        self.ingest_lock = threading.Lock()
        self.apply_overrides()

    # ------------------------------------------------------------ overrides
    def overrides(self) -> dict:
        out = dict(OVERRIDE_DEFAULTS)
        out.update({k: v for k, v in self.appdb.get_overrides().items() if k in OVERRIDE_DEFAULTS})
        return out

    def apply_overrides(self) -> None:
        o = self.overrides()
        self.rt.settings.raw.setdefault("verification", {})["mode"] = o["verification_mode"]

    def set_override(self, key: str, value, actor: str) -> dict:
        if key not in OVERRIDE_DEFAULTS:
            raise ValueError("unknown setting")
        if key == "verification_mode" and value not in {"auto", "always"}:
            raise ValueError("verification_mode must be 'auto' or 'always'")
        if key == "web_allowed":
            value = bool(value)
        if key == "student_daily_turns":
            value = int(value)
            if not 1 <= value <= 1000:
                raise ValueError("student_daily_turns must be between 1 and 1000")
        if key == "student_daily_cost_usd":
            value = float(value)
            if not 0.1 <= value <= 100:
                raise ValueError("student_daily_cost_usd must be between 0.1 and 100")
        self.appdb.set_override(key, value, actor)
        self.appdb.audit(actor, "setting_changed", key, {"value": value})
        self.apply_overrides()
        return self.overrides()

    # -------------------------------------------------------- conversations
    def new_conversation(self, user: dict, web_enabled: bool = False) -> dict:
        conv = self.engine.new_conversation()
        conv.owner = user["id"]
        conv.web_enabled = bool(web_enabled) and self.overrides()["web_allowed"]
        return self.appdb.create_conversation(user["id"], conv.id, conv.to_dict(), conv.web_enabled)

    def load_conversation(self, conv_id: str, user: dict) -> Conversation | None:
        state = self.appdb.get_state(conv_id, user["id"])
        if state is None:
            return None
        conv = Conversation.from_dict(state)
        conv.owner = user["id"]
        return conv

    def set_web(self, conv_id: str, user: dict, enabled: bool) -> bool:
        conv = self.load_conversation(conv_id, user)
        if conv is None:
            raise KeyError(conv_id)
        if enabled and not self.overrides()["web_allowed"]:
            raise PermissionError("Web access has been disabled by an administrator.")
        if conv.web_enabled != enabled:
            scope = trace.TurnScope(user_id=user["id"], source=self.traffic_source)
            contextvars.Context().run(self._set_web_in_scope, scope, conv, enabled)
        return enabled

    def _set_web_in_scope(self, scope, conv, enabled):
        trace.activate(scope)
        self.engine.set_web(conv, enabled)   # records the human intervention + RAGOps event
        self.engine.persist(conv)

    # ---------------------------------------------------------- attachments
    def _in_scope(self, user: dict, fn, *args):
        """Run fn with a RAGOps scope labelled with the user and traffic source."""
        scope = trace.TurnScope(user_id=user["id"], source=self.traffic_source)

        def run():
            trace.activate(scope)
            return fn(*args)
        return contextvars.Context().run(run)

    def conversation_busy(self, conv_id: str, user: dict) -> bool:
        return any(r.conv_id == conv_id and r.user_id == user["id"] and r.status == "running"
                   for r in list(self.runs.values()))

    @staticmethod
    def attachment_public(m: dict) -> dict:
        keys = ("id", "name", "kind", "ext", "size", "pages", "chars", "width", "height", "warnings",
                "processing_ms", "created", "turn", "deleted")
        out = {k: m.get(k) for k in keys}
        out["preview"] = bool(m.get("images")) or m.get("kind") == "pdf"
        return out

    def list_attachments(self, conv_id: str, user: dict) -> list[dict]:
        conv = self.load_conversation(conv_id, user)
        return [self.attachment_public(a) for a in conv.attachments] if conv else []

    def add_attachment(self, user: dict, conv_id: str, filename: str, data: bytes) -> dict:
        if not self.appdb.get_preferences(user["id"]).get("attach_notice_ack"):
            raise PermissionError("Please read and accept the attachment privacy notice first.")
        conv = self.load_conversation(conv_id, user)
        if conv is None:
            raise KeyError(conv_id)
        if self.conversation_busy(conv_id, user):
            raise QuotaError("Wait for the current answer to finish before attaching files.")
        if sum(1 for a in conv.attachments if not a.get("deleted")) >= MAX_PER_CONVERSATION:
            raise AttachmentError(f"A conversation can hold at most {MAX_PER_CONVERSATION} attachments. "
                                  "Remove one or start a new conversation.")
        ext = filename.rsplit(".", 1)[-1].lower()[:8] if "." in (filename or "") else ""
        try:
            meta = self._in_scope(user, self.engine.attachments.save, user["id"], filename, data)
        except AttachmentError as exc:
            self._in_scope(user, self.rt.metrics.event, "attachment_rejected", {"ext": ext, "reason": str(exc)[:160]})
            raise
        conv.attachments.append(meta.to_dict())
        self.engine.persist(conv)
        self._in_scope(user, self.rt.metrics.event, "attachment_uploaded",
                       {"kind": meta.kind, "pages": meta.pages, "chars": meta.chars, "images": len(meta.images),
                        "size_kb": meta.size // 1024, "processing_ms": meta.processing_ms,
                        "warnings": len(meta.warnings)})
        return self.attachment_public(meta.to_dict())

    def get_attachment(self, user: dict, conv_id: str, att_id: str) -> AttachmentMeta | None:
        conv = self.load_conversation(conv_id, user)
        if conv is None:
            return None
        m = next((a for a in conv.attachments if a.get("id") == att_id), None)
        return AttachmentMeta.from_dict(m) if m and not m.get("deleted") else None

    def delete_attachment(self, user: dict, conv_id: str, att_id: str) -> dict:
        conv = self.load_conversation(conv_id, user)
        if conv is None:
            raise KeyError(conv_id)
        m = next((a for a in conv.attachments if a.get("id") == att_id), None)
        if m is None:
            raise KeyError(att_id)
        if self.conversation_busy(conv_id, user):
            raise QuotaError("Wait for the current answer to finish before removing attachments.")
        self.engine.attachments.delete(user["id"], att_id)       # original file + extracted text + images
        m["deleted"], m["images"] = True, []
        scrubbed = conv.ledger.scrub_attachment(att_id)           # retrieved passages in the conversation state
        self.engine.persist(conv)
        self.appdb.scrub_attachment(conv_id, user["id"], att_id)  # passages shown in the source panel
        self._in_scope(user, self.rt.metrics.event, "attachment_deleted",
                       {"kind": m.get("kind"), "evidence_scrubbed": scrubbed, "was_sent": m.get("turn") is not None})
        return self.attachment_public(m)

    def delete_conversation_files(self, conv_id: str, user: dict) -> None:
        conv = self.load_conversation(conv_id, user)
        for a in (conv.attachments if conv else []):
            self.engine.attachments.delete(user["id"], a["id"])

    def delete_user_files(self, uid: str) -> None:
        self.engine.attachments.delete_owner(uid)

    # ----------------------------------------------------------------- runs
    def check_quota(self, user: dict) -> None:
        with self.runs_lock:
            if any(r.user_id == user["id"] and r.status == "running" for r in self.runs.values()):
                raise QuotaError("A response is already being generated in one of your conversations. "
                                 "Wait for it to finish or stop it first.")
            if sum(1 for r in self.runs.values() if r.status == "running") >= MAX_PARALLEL_RUNS * 2:
                raise QuotaError("HECwise is busy right now. Please try again in a moment.")
        if user["role"] == "admin":
            return
        o = self.overrides()
        used = self.appdb.usage_since(user["id"], midnight_ts())
        if used["turns"] >= o["student_daily_turns"]:
            raise QuotaError(f"Daily limit reached ({o['student_daily_turns']} messages). It resets at midnight.")
        if used["cost_usd"] >= o["student_daily_cost_usd"]:
            raise QuotaError("Daily usage budget reached. It resets at midnight.")

    def start_run(self, user: dict, conv_id: str, text: str, *, truncate_at: int | None = None,
                  mode: str = "new", force_verify: bool = False, attachment_ids: list[str] | None = None) -> Run:
        text = (text or "").strip()
        if not text:
            raise ValueError("Message is empty.")
        if len(text) > MAX_MESSAGE_CHARS:
            raise ValueError(f"Message is too long (max {MAX_MESSAGE_CHARS} characters).")
        conv = self.load_conversation(conv_id, user)
        if conv is None:
            raise KeyError(conv_id)
        if truncate_at is not None and not 0 <= truncate_at <= len(conv.turns):
            raise ValueError("Invalid message position.")
        live = {a["id"] for a in conv.attachments if not a.get("deleted")}
        attachment_ids = list(dict.fromkeys(attachment_ids or []))
        if len(attachment_ids) > MAX_PER_CONVERSATION or any(a not in live for a in attachment_ids):
            raise ValueError("One of the attachments is not available in this conversation.")
        self.check_quota(user)
        # mark the files as sent now (not in the worker), so a client reloading the conversation
        # immediately does not see them as still pending in the composer
        turn_at = len(conv.turns) if truncate_at is None else truncate_at
        marked = False
        for a in conv.attachments:
            if a["id"] in attachment_ids and a.get("turn") is None:
                a["turn"], marked = turn_at, True
        if marked:
            self.engine.persist(conv)
        run = Run(id=secrets.token_urlsafe(12), user_id=user["id"], conv_id=conv_id, user_text=text)
        with self.runs_lock:
            self._gc_runs()
            self.runs[run.id] = run
        prefs = self.appdb.get_preferences(user["id"])
        # a fresh context per run: no scope can leak between users on a reused worker thread
        self.pool.submit(contextvars.Context().run, self._execute, run, user, truncate_at, mode, force_verify, prefs,
                         attachment_ids)
        return run

    def get_run(self, run_id: str, user: dict) -> Run | None:
        run = self.runs.get(run_id)
        return run if run and run.user_id == user["id"] else None

    def cancel_run(self, run_id: str, user: dict) -> bool:
        run = self.get_run(run_id, user)
        if not run or run.status != "running":
            return False
        run.cancel.set()
        run.push({"type": "cancelling"})
        return True

    def _gc_runs(self) -> None:
        now = time.time()
        for rid in [rid for rid, r in self.runs.items() if r.finished and now - r.finished > RUN_RETENTION_S]:
            del self.runs[rid]

    def _execute(self, run: Run, user: dict, truncate_at: int | None, mode: str, force_verify: bool,
                 prefs: dict, attachment_ids: list[str] | None = None) -> None:
        scope = trace.TurnScope(emit=run.push, cancel=run.cancel, user_id=user["id"], source=self.traffic_source)
        trace.activate(scope)
        try:
            conv = self.load_conversation(run.conv_id, user)
            if conv is None:
                run.finish("error", error="Conversation not found.")
                return
            if truncate_at is not None:   # regenerate / edit: drop the later turns first
                if not attachment_ids and truncate_at < len(conv.turns):   # keep the files of the re-run message
                    attachment_ids = list(conv.turns[truncate_at].attachments or [])
                conv.turns = conv.turns[:truncate_at]
                conv.pending_clarification = False
                self.appdb.delete_messages_from(conv.id, user["id"], truncate_at)
                conv.record_intervention(mode)
                self.rt.metrics.event("human_intervention", {"kind": mode})
                self.engine.persist(conv)   # state and displayed messages stay consistent even if cancelled
            if conv.web_enabled and not self.overrides()["web_allowed"]:
                conv.web_enabled = False   # global switch wins, enforced server-side
            language = prefs.get("language") if prefs.get("language") in {"fr", "en"} else None
            live = {a["id"]: a for a in conv.attachments if not a.get("deleted")}
            attachment_ids = [a for a in (attachment_ids or []) if a in live]
            for a in attachment_ids:
                if live[a].get("turn") is None:
                    live[a]["turn"] = len(conv.turns)
            result = self.engine.chat(conv, run.user_text, force_verify=force_verify,
                                      preferences={"language": language} if language else None,
                                      attachments=attachment_ids)
            if result.quality_status == "error":
                run.finish("error", error=result.answer, kind=result.error)
                return
            turn_index = len(conv.turns) - 1
            sources = [self._source_dict(e) for e in result.sources]
            events = [e for e in scope.events if e.get("type") not in {"cancelling"}]
            msg_id = self.appdb.add_message(
                conv_id=conv.id, uid=user["id"], turn_index=turn_index, turn_id=result.turn_id,
                user_text=run.user_text, answer=result.answer, scope=result.scope,
                quality_status=result.quality_status, status_text=result.status_text, sources=sources,
                verification=result.verification, trace=events, agents=result.agents, skills=result.skills,
                tools=result.tools, warnings=result.warnings, web_enabled=conv.web_enabled,
                cost_usd=result.cost_usd, latency_s=result.latency_s,
                attachments=[{k: live[a].get(k) for k in ("id", "name", "kind", "ext", "size", "pages")}
                             for a in attachment_ids])
            meta = self.appdb.get_conversation(conv.id, user["id"])
            if meta and meta["title_auto"] and turn_index == 0:
                self.appdb.rename_conversation(conv.id, user["id"], _auto_title(run.user_text), auto=True)
            run.finish("done", message=self.message_payload(self.appdb.get_message(msg_id, user["id"])))
        except trace.TurnCancelled:
            self.rt.metrics.event("turn_cancelled", {"by": "user"})
            run.finish("cancelled")
        except Exception as exc:  # never leave a run hanging
            self.rt.metrics.record_error("web_run", f"{type(exc).__name__}: {str(exc)[:200]}")
            run.finish("error", error="Something went wrong while generating the answer. Please retry.")

    @staticmethod
    def _source_dict(e) -> dict:
        return {"id": e.id, "kind": e.kind, "doc_id": e.doc_id, "page": e.page, "title": e.title,
                "citation": e.citation, "collection": e.collection, "derived": e.derived, "url": e.url,
                "origin": e.origin, "passage": "" if e.unavailable else (e.text or "")[:3000],
                "media": e.media, "unavailable": e.unavailable}

    @staticmethod
    def message_payload(m: dict | None) -> dict | None:
        if not m:
            return None
        return {k: m.get(k) for k in ("id", "turn_index", "user_text", "answer", "scope", "quality_status",
                                       "status_text", "sources", "verification", "trace", "agents", "skills",
                                       "tools", "warnings", "web_enabled", "cost_usd", "latency_s", "feedback",
                                       "feedback_note", "created", "attachments")} | {
            "status_text": m.get("status_text") or STATUS_TEXT.get(m.get("quality_status"), ""),
            "web_enabled": bool(m.get("web_enabled"))}

    # ------------------------------------------------------------ knowledge
    def document_catalog(self) -> list[dict]:
        """Documents a student may see: eligible and indexed only."""
        out = []
        for d in self.rt.store.documents():
            rec = self.rt.manifest.get(d["doc_id"])
            if rec is None or not evaluate(rec).eligible:
                continue
            m = d["metadata"]
            out.append({"doc_id": d["doc_id"], "title": d["title"], "collection": d["collection"],
                        "authors": m.get("authors") or [], "year": m.get("year"), "venue": m.get("venue"),
                        "doc_type": m.get("doc_type"), "language": m.get("language"), "topics": m.get("topics") or [],
                        "citation": m.get("citation"), "license_note": m.get("license_note"),
                        "pages": d["page_count"], "chunks": d["chunk_count"]})
        return out

    def document_for_user(self, doc_id: str) -> dict | None:
        """Deterministic access check used by every document endpoint."""
        rec = self.rt.manifest.get(doc_id)
        if rec is None or not evaluate(rec).eligible:
            if rec is not None:
                self.rt.metrics.event("access_denied", {"doc_id": doc_id, "agent": "web_viewer"})
            return None
        d = self.rt.store.document(doc_id)
        if d is None:
            return None
        return {"record": rec, "doc": d}

    def kb_admin_view(self) -> dict:
        store = self.rt.store
        indexed = {d["doc_id"]: d for d in store.documents()}
        counts = {r[0]: (r[1], r[2]) for r in store.conn.execute(
            "SELECT doc_id, COUNT(*), SUM(embedding IS NOT NULL) FROM chunks GROUP BY doc_id")}
        derived = {r[0]: r[1] for r in store.conn.execute(
            "SELECT doc_id, COUNT(*) FROM pages WHERE derived = 1 GROUP BY doc_id")}
        docs = []
        for rec in self.rt.manifest.documents.values():
            dec = evaluate(rec)
            d = indexed.get(rec.id)
            path_ok = rec.access != "restricted" and rec.abs_path.exists()  # never stat restricted files' content
            n_chunks, n_emb = counts.get(rec.id, (0, 0))
            if rec.access == "restricted" or rec.external_ai_processing != "allowed":
                state = "restricted" if rec.access == "restricted" else "pending_authorization"
            elif not dec.eligible:
                state = "disabled"
            elif d is None:
                state = "pending_index"
            elif n_emb < n_chunks:
                state = "partial_embeddings"
            else:
                state = "indexed"
            docs.append({"doc_id": rec.id, "title": rec.title, "collection": rec.collection, "access": rec.access,
                         "external_ai_processing": rec.external_ai_processing, "ingest": rec.ingest,
                         "eligible": dec.eligible, "reason": dec.reason, "state": state,
                         "file_present": path_ok if rec.access != "restricted" else None,
                         "pages": d["page_count"] if d else 0, "chunks": n_chunks, "embedded": n_emb,
                         "derived_pages": derived.get(rec.id, 0), "indexed_at": d["indexed_at"] if d else None,
                         "license_note": rec.license_note, "notes": rec.notes,
                         "editable": rec.access != "restricted" and rec.external_ai_processing == "allowed"})
        stats = store.stats()
        health = []
        if stats["chunks"] and stats["embedded_chunks"] < stats["chunks"]:
            health.append({"level": "warn", "text": f"{stats['chunks'] - stats['embedded_chunks']} chunks without "
                                                    "embeddings: semantic search incomplete."})
        pend = [d["doc_id"] for d in docs if d["state"] == "pending_index"]
        if pend:
            health.append({"level": "info", "text": f"Eligible but not indexed yet: {', '.join(pend)}. Run indexing."})
        orphans = [i for i in indexed if i not in self.rt.manifest.documents]
        if orphans:
            health.append({"level": "warn", "text": f"Indexed but not in the manifest: {', '.join(orphans)}."})
        errors = [dict(zip(("ts", "detail"), r)) for r in self.rt.metrics.conn.execute(
            "SELECT ts, detail FROM events WHERE kind = 'error' AND source = 'ingestion' ORDER BY ts DESC LIMIT 10")]
        return {"documents": docs, "stats": stats, "health": health,
                "unregistered": [str(p).replace("\\", "/") for p in self.rt.manifest.scan_unregistered()],
                "ingest_job": self.ingest_status(), "index_errors": errors,
                "embedding_model": self.rt.settings.embeddings.get("model")}

    def reload_manifest(self, manifest: Manifest | None = None) -> None:
        self.rt.manifest = manifest or Manifest()

    def purge_document(self, doc_id: str) -> None:
        if self.rt.store.document(doc_id):
            self.rt.store.delete_document(doc_id)

    # -------------------------------------------------------------- ingestion
    def ingest_status(self) -> dict | None:
        job = self.ingest_job
        if not job:
            return None
        return {k: job[k] for k in ("id", "status", "started", "finished", "log", "report", "force", "by")}

    def start_ingest(self, actor: dict, force: bool = False) -> dict:
        with self.ingest_lock:
            if self.ingest_job and self.ingest_job["status"] == "running":
                raise QuotaError("Indexing is already running.")
            job = {"id": secrets.token_hex(4), "status": "running", "started": time.time(), "finished": None,
                   "log": [], "report": None, "force": force, "by": actor["username"]}
            self.ingest_job = job
        self.appdb.audit(actor["id"], "ingest_started", "knowledge_base", {"force": force})
        threading.Thread(target=contextvars.Context().run, args=(self._ingest_worker, job, force),
                         daemon=True, name="hecwise-ingest").start()
        return self.ingest_status()

    def _ingest_worker(self, job: dict, force: bool) -> None:
        trace.activate(trace.TurnScope(source="ingestion"))
        try:
            self.reload_manifest()
            rep = self.engine.ingest(force=force, progress=lambda m: job["log"].append(
                {"t": round(time.time() - job["started"], 1), "msg": m[:200]}))
            job["report"] = {"indexed": rep.indexed, "unchanged": len(rep.unchanged), "purged": rep.purged,
                             "skipped": [{"id": i, "reason": r} for i, r in rep.skipped],
                             "duplicates": [{"id": i, "of": o} for i, o in rep.duplicates],
                             "errors": [{"id": i, "error": e[:300]} for i, e in rep.errors],
                             "metadata_updated": rep.metadata_updated, "vision_pages": len(rep.vision_pages)}
            job["status"] = "done"
        except Exception as exc:
            job["status"] = "error"
            job["log"].append({"t": round(time.time() - job["started"], 1),
                               "msg": f"failed: {type(exc).__name__}: {str(exc)[:200]}"})
            self.rt.metrics.record_error("ingestion", f"{type(exc).__name__}: {str(exc)[:200]}")
        finally:
            job["finished"] = time.time()


def _auto_title(text: str) -> str:
    t = " ".join(text.split())
    if len(t) <= 60:
        return t
    cut = t[:60].rsplit(" ", 1)[0]
    return cut + "…"
