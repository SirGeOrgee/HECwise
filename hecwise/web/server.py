"""HECwise HTTP backend (FastAPI).

Serves the single-page application and a JSON + Server-Sent-Events API. Every
security decision is enforced here or below, never only in the browser:
authentication (session cookie), roles, conversation ownership, document
eligibility, web-access permission, quotas and execution limits.

Run:  python -m hecwise web            (http://127.0.0.1:8000)
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import time
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers
from starlette.staticfiles import NotModifiedResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

import hecwise
from hecwise.attachments import MAX_BYTES as MAX_ATTACHMENT_BYTES
from hecwise.attachments import MEDIA_TYPES as ATT_MEDIA
from hecwise.attachments import AttachmentError
from hecwise.config import ROOT, load_settings
from hecwise.runtime import build_runtime
from hecwise.security.policy import evaluate
from hecwise.web import manifest_edit, ragops
from hecwise.web.appdb import AppDB
from hecwise.web.library import knowledge_map, load_prompt_library, skill_cards
from hecwise.web.passwords import password_problem
from hecwise.web.service import QuotaError, Service, WebEngine

STATIC = Path(__file__).resolve().parent / "static"
COOKIE = "hw_session"
CSRF_HEADER = "x-hecwise"
COLLECTIONS = ["course_materials", "academic_readings", "methodologies", "practical_examples", "case_materials"]
USERNAME_RX = re.compile(r"^[A-Za-z0-9._-]{3,32}$")
MAX_UPLOAD_BYTES = 40 * 1024 * 1024

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "font-src 'self' data:; connect-src 'self'; frame-src 'self'; object-src 'none'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'self'")


# ------------------------------------------------------------------ bodies
class LoginBody(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


class PasswordBody(BaseModel):
    current: str = Field(max_length=256)
    new: str = Field(max_length=256)


class PrefsBody(BaseModel):
    theme: str | None = None
    language: str | None = None
    show_workflow: bool | None = None
    onboarded: bool | None = None
    web_default: bool | None = None
    attach_notice_ack: bool | None = None


class NewConvBody(BaseModel):
    web_enabled: bool = False


class RenameBody(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class ToggleBody(BaseModel):
    enabled: bool


class MessageBody(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    force_verify: bool = False
    attachment_ids: list[str] = Field(default_factory=list, max_length=10)


class RegenerateBody(BaseModel):
    turn_index: int = Field(ge=0)


class EditBody(BaseModel):
    turn_index: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=8000)


class FeedbackBody(BaseModel):
    rating: str | None = None      # up | down | None (clear)
    note: str = Field(default="", max_length=1000)


class NewUserBody(BaseModel):
    username: str
    display_name: str = ""
    role: str = "student"
    password: str


class UpdateUserBody(BaseModel):
    role: str | None = None
    active: bool | None = None
    display_name: str | None = Field(default=None, max_length=80)


class ResetPasswordBody(BaseModel):
    password: str = Field(max_length=256)


class IngestBody(BaseModel):
    force: bool = False


class SettingBody(BaseModel):
    key: str
    value: bool | int | float | str


# ------------------------------------------------------------- app factory
def create_app(data_dir: Path | None = None, runtime=None, appdb: AppDB | None = None,
               public_url: str | None = None) -> FastAPI:
    settings = runtime.settings if runtime else load_settings(data_dir=data_dir)   # also loads .env
    origin = resolve_public_url(public_url)
    site_url = origin
    twin_host = www_twin(site_url)   # hecwise.ch <-> www.hecwise.ch: redirected to the public URL
    rt = runtime or build_runtime(settings)
    db = appdb or AppDB(rt.settings.data_dir / "app.sqlite")
    engine = WebEngine(db, runtime=rt)
    svc = Service(engine, db)
    started = time.time()
    login_failures: dict[str, deque] = defaultdict(deque)
    secure_cookie = os.environ.get("HECWISE_COOKIE_SECURE", "0") == "1"

    app = FastAPI(title="HECwise", version=hecwise.__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.service = svc

    # ------------------------------------------------------- middleware
    @app.middleware("http")
    async def security(request: Request, call_next):
        if twin_host and request.headers.get("host", "").split(":")[0].lower() == twin_host:
            # one canonical address: the bare domain (or www, whichever is not the public URL)
            # redirects there, path and query kept. 308 keeps the method and body of a POST.
            target = site_url + request.url.path + (f"?{request.url.query}" if request.url.query else "")
            return Response(status_code=301 if request.method in ("GET", "HEAD") else 308,
                            headers={"Location": target, "Cache-Control": "no-store"})
        if request.url.path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS"):
            # CSRF: a custom header cannot be sent cross-site without a CORS preflight (none is allowed),
            # and the session cookie is SameSite=Strict. Origin, when present, must match.
            origin = request.headers.get("origin")
            host = request.headers.get("host", "")
            if request.headers.get(CSRF_HEADER) != "1" or (origin and origin.split("://", 1)[-1] != host):
                return JSONResponse({"detail": "Request rejected (CSRF protection)."}, status_code=403)
        response = await call_next(request)
        h = response.headers
        if request.url.path.endswith("/file") and (request.url.path.startswith("/api/documents/")
                                                    or "/attachments/" in request.url.path):
            # The browser's built-in PDF viewer must be allowed to run inside the same-origin iframe;
            # the strict page CSP (object-src 'none') would block it. Framing stays same-origin only.
            h.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
        else:
            h.setdefault("Content-Security-Policy", CSP)
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("Referrer-Policy", "same-origin")
        h.setdefault("X-Frame-Options", "SAMEORIGIN")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if request.url.path.startswith("/api/"):
            h.setdefault("Cache-Control", "no-store")
            h.setdefault("X-Robots-Tag", "noindex, nofollow")   # private data: never indexed, even if linked
        elif request.url.path.startswith("/static/"):
            # app code must never be mixed across versions (a stale module breaks newer ones):
            # always revalidate; unchanged files cost a 304 (see ContentStaticFiles for the ETag)
            h.setdefault("Cache-Control", "no-cache")
        return response

    # ------------------------------------------------------ dependencies
    def current_user(request: Request) -> dict:
        user = db.session_user(request.cookies.get(COOKIE))
        if not user:
            raise HTTPException(401, "Please sign in.")
        return user

    def admin_user(user: dict = Depends(current_user)) -> dict:
        if user["role"] != "admin":
            db.audit(user["id"], "admin_access_denied", "", {})
            raise HTTPException(403, "Administrator access required.")
        return user

    def conv_or_404(conv_id: str, user: dict) -> dict:
        meta = db.get_conversation(conv_id, user["id"])
        if not meta:   # same answer whether it does not exist or belongs to someone else
            raise HTTPException(404, "Conversation not found.")
        return meta

    def flags() -> dict:
        o = svc.overrides()
        return {"web_allowed": o["web_allowed"], "verification_mode": o["verification_mode"]}

    # --------------------------------------------------------------- auth
    @app.post("/api/auth/login")
    def login(body: LoginBody, request: Request, response: Response):
        key = f"{request.client.host if request.client else '?'}|{body.username.lower()}"
        window = login_failures[key]
        now = time.time()
        while window and now - window[0] > 300:
            window.popleft()
        if len(window) >= 5:
            raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")
        user = db.authenticate(body.username, body.password)
        if not user:
            window.append(now)
            raise HTTPException(401, "Incorrect username or password.")
        window.clear()
        token = db.create_session(user["id"])
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=secure_cookie,
                            max_age=7 * 24 * 3600, path="/")
        db.audit(user["id"], "login", user["username"])
        return {"user": db.public_user(user), "preferences": db.get_preferences(user["id"]), "flags": flags()}

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        db.delete_session(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/auth/session")
    def session_state(request: Request):
        """Bootstrap probe: 200 with user=null when signed out (avoids a 401 on every first visit)."""
        user = db.session_user(request.cookies.get(COOKIE))
        if not user:
            return {"user": None}
        return {"user": db.public_user(user), "preferences": db.get_preferences(user["id"]), "flags": flags(),
                "version": hecwise.__version__}

    @app.get("/api/auth/me")
    def me(user: dict = Depends(current_user)):
        return {"user": db.public_user(user), "preferences": db.get_preferences(user["id"]), "flags": flags(),
                "version": hecwise.__version__}

    @app.post("/api/auth/password")
    def change_password(body: PasswordBody, request: Request, response: Response, user: dict = Depends(current_user)):
        if not db.authenticate(user["username"], body.current):
            raise HTTPException(400, "Current password is incorrect.")
        problem = password_problem(body.new, user["username"])
        if problem:
            raise HTTPException(400, problem)
        db.set_password(user["id"], body.new)   # also ends every session of this user
        token = db.create_session(user["id"])
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=secure_cookie,
                            max_age=7 * 24 * 3600, path="/")
        db.audit(user["id"], "password_changed", user["username"])
        return {"ok": True}

    @app.put("/api/preferences")
    def set_prefs(body: PrefsBody, user: dict = Depends(current_user)):
        updates = {k: v for k, v in body.model_dump().items() if v is not None}
        if "theme" in updates and updates["theme"] not in {"system", "light", "dark"}:
            raise HTTPException(400, "Invalid theme.")
        if "language" in updates and updates["language"] not in {"auto", "fr", "en"}:
            raise HTTPException(400, "Invalid language.")
        return db.set_preferences(user["id"], updates)

    # ------------------------------------------------------ conversations
    @app.get("/api/conversations")
    def list_convs(q: str = "", user: dict = Depends(current_user)):
        return db.list_conversations(user["id"], q[:100])

    @app.post("/api/conversations")
    def create_conv(body: NewConvBody, user: dict = Depends(current_user)):
        return svc.new_conversation(user, body.web_enabled)

    @app.get("/api/conversations/{conv_id}")
    def get_conv(conv_id: str, user: dict = Depends(current_user)):
        meta = conv_or_404(conv_id, user)
        msgs = [svc.message_payload(m) for m in db.list_messages(conv_id, user["id"])]
        active = next((r for r in svc.runs.values() if r.conv_id == conv_id and r.user_id == user["id"]
                       and r.status == "running"), None)
        return {"conversation": meta, "messages": msgs, "attachments": svc.list_attachments(conv_id, user),
                "active_run": {"id": active.id, "user_text": active.user_text} if active else None}

    @app.patch("/api/conversations/{conv_id}")
    def rename_conv(conv_id: str, body: RenameBody, user: dict = Depends(current_user)):
        conv_or_404(conv_id, user)
        db.rename_conversation(conv_id, user["id"], body.title)
        return db.get_conversation(conv_id, user["id"])

    @app.delete("/api/conversations/{conv_id}")
    def delete_conv(conv_id: str, user: dict = Depends(current_user)):
        conv_or_404(conv_id, user)
        for r in svc.runs.values():
            if r.conv_id == conv_id and r.user_id == user["id"] and r.status == "running":
                r.cancel.set()
        svc.delete_conversation_files(conv_id, user)
        db.delete_conversation(conv_id, user["id"])
        return {"ok": True}

    @app.put("/api/conversations/{conv_id}/web")
    def toggle_web(conv_id: str, body: ToggleBody, user: dict = Depends(current_user)):
        conv_or_404(conv_id, user)
        try:
            svc.set_web(conv_id, user, body.enabled)
        except PermissionError as exc:
            raise HTTPException(403, str(exc))
        return db.get_conversation(conv_id, user["id"])

    def _start(user, conv_id, text, **kw):
        try:
            run = svc.start_run(user, conv_id, text, **kw)
        except KeyError:
            raise HTTPException(404, "Conversation not found.")
        except QuotaError as exc:
            raise HTTPException(429, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return {"run_id": run.id}

    @app.post("/api/conversations/{conv_id}/messages")
    def send_message(conv_id: str, body: MessageBody, user: dict = Depends(current_user)):
        conv_or_404(conv_id, user)
        return _start(user, conv_id, body.text, force_verify=body.force_verify, attachment_ids=body.attachment_ids)

    @app.post("/api/conversations/{conv_id}/regenerate")
    def regenerate(conv_id: str, body: RegenerateBody, user: dict = Depends(current_user)):
        conv_or_404(conv_id, user)
        msgs = db.list_messages(conv_id, user["id"])
        target = next((m for m in msgs if m["turn_index"] == body.turn_index), None)
        if not target:
            raise HTTPException(404, "Message not found.")
        return _start(user, conv_id, target["user_text"], truncate_at=body.turn_index, mode="regenerate")

    @app.post("/api/conversations/{conv_id}/edit")
    def edit_message(conv_id: str, body: EditBody, user: dict = Depends(current_user)):
        conv_or_404(conv_id, user)
        if not any(m["turn_index"] == body.turn_index for m in db.list_messages(conv_id, user["id"])):
            raise HTTPException(404, "Message not found.")
        return _start(user, conv_id, body.text, truncate_at=body.turn_index, mode="edit")

    # ------------------------------------------------------------ attachments (private to the conversation)
    @app.post("/api/conversations/{conv_id}/attachments")
    async def upload_attachment(conv_id: str, file: UploadFile = File(...), user: dict = Depends(current_user)):
        conv_or_404(conv_id, user)
        data = await file.read(MAX_ATTACHMENT_BYTES + 1)
        try:
            return await run_in_threadpool(svc.add_attachment, user, conv_id, file.filename or "file", data)
        except AttachmentError as exc:
            raise HTTPException(400, str(exc))
        except PermissionError as exc:
            raise HTTPException(428, str(exc))
        except QuotaError as exc:
            raise HTTPException(409, str(exc))
        except KeyError:
            raise HTTPException(404, "Conversation not found.")

    @app.get("/api/conversations/{conv_id}/attachments")
    def list_attachments(conv_id: str, user: dict = Depends(current_user)):
        conv_or_404(conv_id, user)
        return {"attachments": svc.list_attachments(conv_id, user)}

    @app.delete("/api/conversations/{conv_id}/attachments/{att_id}")
    def remove_attachment(conv_id: str, att_id: str, user: dict = Depends(current_user)):
        conv_or_404(conv_id, user)
        try:
            return svc.delete_attachment(user, conv_id, att_id)
        except KeyError:
            raise HTTPException(404, "Attachment not found.")
        except QuotaError as exc:
            raise HTTPException(409, str(exc))

    def _attachment_or_404(conv_id: str, att_id: str, user: dict):
        conv_or_404(conv_id, user)
        meta = svc.get_attachment(user, conv_id, att_id)
        if meta is None:
            raise HTTPException(404, "Attachment not available (it may have been deleted).")
        return meta

    @app.get("/api/conversations/{conv_id}/attachments/{att_id}/file")
    def attachment_file(conv_id: str, att_id: str, user: dict = Depends(current_user)):
        meta = _attachment_or_404(conv_id, att_id, user)
        path = engine.attachments.original(user["id"], att_id, meta.ext)
        if not path:
            raise HTTPException(404, "File not available.")
        inline = meta.kind in {"pdf", "image"} and meta.ext != "svg"
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", meta.name)[:100] or f"attachment.{meta.ext}"
        return FileResponse(path, media_type=ATT_MEDIA.get(meta.ext, "application/octet-stream"),
                            headers={"Content-Disposition": f'{"inline" if inline else "attachment"}; filename="{safe}"',
                                     "Cache-Control": "private, max-age=300"})

    @app.get("/api/conversations/{conv_id}/attachments/{att_id}/pages/{n}")
    def attachment_page(conv_id: str, att_id: str, n: int, user: dict = Depends(current_user)):
        meta = _attachment_or_404(conv_id, att_id, user)
        pages = engine.attachments.pages(user["id"], att_id)
        if not 1 <= n <= len(pages):
            raise HTTPException(404, "Page not found.")
        return {"attachment_id": att_id, "name": meta.name, "page": n, "pages": len(pages), "text": pages[n - 1]}

    @app.post("/api/messages/{msg_id}/feedback")
    def feedback(msg_id: int, body: FeedbackBody, user: dict = Depends(current_user)):
        if body.rating not in (None, "up", "down"):
            raise HTTPException(400, "Invalid rating.")
        if not db.set_feedback(msg_id, user["id"], body.rating, body.note):
            raise HTTPException(404, "Message not found.")
        if body.rating:
            svc.rt.metrics.event("human_feedback", {"rating": body.rating, "note_len": len(body.note),
                                                    "source": svc.traffic_source})
        return {"ok": True}

    # ---------------------------------------------------------------- runs
    @app.get("/api/runs/{run_id}/events")
    def run_events(run_id: str, after: int = 0, user: dict = Depends(current_user)):
        run = svc.get_run(run_id, user)
        if not run:
            raise HTTPException(404, "Run not found.")

        def stream():
            sent = max(0, after)
            yield "retry: 2000\n\n"
            while True:
                with run.cond:
                    if len(run.events) <= sent and run.status == "running":
                        run.cond.wait(timeout=15)
                    batch = run.events[sent:]
                for ev in batch:
                    sent += 1
                    yield f"id: {ev['n']}\ndata: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"
                if run.status != "running" and sent >= len(run.events):
                    break
                if not batch:
                    yield ": keep-alive\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.post("/api/runs/{run_id}/cancel")
    def cancel_run(run_id: str, user: dict = Depends(current_user)):
        if not svc.cancel_run(run_id, user):
            raise HTTPException(404, "No running response to stop.")
        return {"ok": True}

    # ------------------------------------------------------------ knowledge
    @app.get("/api/documents")
    def documents(user: dict = Depends(current_user)):
        return {"documents": svc.document_catalog(), "collections": COLLECTIONS}

    @app.get("/api/documents/{doc_id}")
    def document(doc_id: str, user: dict = Depends(current_user)):
        found = svc.document_for_user(doc_id)
        if not found:
            raise HTTPException(404, "Document not available.")
        d, rec = found["doc"], found["record"]
        pages = [{"page": r[0], "derived": bool(r[1]), "chars": r[2]} for r in svc.rt.store.conn.execute(
            "SELECT page, derived, LENGTH(text) FROM pages WHERE doc_id = ? ORDER BY page", (doc_id,))]
        m = d["metadata"]
        return {"doc_id": doc_id, "title": d["title"], "collection": d["collection"], "metadata": {
            k: m.get(k) for k in ("authors", "year", "venue", "doc_type", "language", "topics", "citation",
                                  "license_note")}, "pages": pages, "has_file": rec.abs_path.suffix.lower() == ".pdf"}

    @app.get("/api/documents/{doc_id}/pages/{page}")
    def document_page(doc_id: str, page: int, user: dict = Depends(current_user)):
        if not svc.document_for_user(doc_id):
            raise HTTPException(404, "Document not available.")
        row = svc.rt.store.page(doc_id, page)
        if not row:
            raise HTTPException(404, "Page not found.")
        return {"doc_id": doc_id, "page": page, "text": row["text"], "derived": bool(row["derived"])}

    @app.get("/api/documents/{doc_id}/file")
    def document_file(doc_id: str, user: dict = Depends(current_user)):
        found = svc.document_for_user(doc_id)
        if not found:
            raise HTTPException(404, "Document not available.")
        path = found["record"].abs_path
        kb_root = (ROOT / "knowledge_base").resolve()
        if kb_root not in path.parents or path.suffix.lower() != ".pdf" or not path.is_file():
            raise HTTPException(404, "No viewable file for this document.")
        return FileResponse(path, media_type="application/pdf",
                            headers={"Content-Disposition": f'inline; filename="{doc_id}.pdf"',
                                     "Cache-Control": "private, max-age=600"})

    @app.get("/api/knowledge-map")
    def kmap(user: dict = Depends(current_user)):
        return knowledge_map(svc.document_catalog(), engine.skills)

    @app.get("/api/skills")
    def skills(user: dict = Depends(current_user)):
        titles = {d["doc_id"]: d["title"] for d in svc.document_catalog()}
        return skill_cards(engine.skills, titles)

    @app.get("/api/prompts")
    def prompts(user: dict = Depends(current_user)):
        return load_prompt_library()

    @app.get("/api/me/stats")
    def my_stats(user: dict = Depends(current_user)):
        o = svc.overrides()
        today = db.usage_since(user["id"], __import__("hecwise.web.service", fromlist=["midnight_ts"]).midnight_ts())
        stats = ragops.user_stats(svc.rt.metrics, db, user["id"])
        stats["today"] = today
        stats["limits"] = None if user["role"] == "admin" else {"turns": o["student_daily_turns"],
                                                                "cost_usd": o["student_daily_cost_usd"]}
        return stats

    # ---------------------------------------------------------------- admin
    def _sources(sources: str) -> list[str] | None:
        lst = [s for s in sources.split(",") if s in ragops.SOURCES]
        return lst or None

    @app.get("/api/admin/ragops")
    def admin_ragops(range: str = "7d", sources: str = "", admin: dict = Depends(admin_user)):
        if range not in ragops.RANGES:
            raise HTTPException(400, "Invalid range.")
        return ragops.dashboard(svc.rt.metrics, db, svc.rt.store, range, _sources(sources))

    @app.get("/api/admin/ragops/turns")
    def admin_turns(range: str = "7d", sources: str = "", admin: dict = Depends(admin_user)):
        return ragops.recent_turns(svc.rt.metrics, db, range if range in ragops.RANGES else "7d", _sources(sources))

    @app.get("/api/admin/ragops/turns/{turn_id}")
    def admin_turn(turn_id: str, admin: dict = Depends(admin_user)):
        return ragops.turn_detail(svc.rt.metrics, turn_id)

    @app.get("/api/admin/events")
    def admin_events(kinds: str = "", admin: dict = Depends(admin_user)):
        return ragops.recent_events(svc.rt.metrics, [k for k in kinds.split(",") if k][:20] or None)

    @app.get("/api/admin/evaluations")
    def admin_evals(admin: dict = Depends(admin_user)):
        return ragops.evaluation_runs()

    @app.get("/api/admin/audit")
    def admin_audit(admin: dict = Depends(admin_user)):
        return db.audit_log(150)

    @app.get("/api/admin/users")
    def admin_users(admin: dict = Depends(admin_user)):
        return db.list_users()

    @app.post("/api/admin/users")
    def admin_create_user(body: NewUserBody, admin: dict = Depends(admin_user)):
        if not USERNAME_RX.match(body.username):
            raise HTTPException(400, "Username: 3–32 characters, letters, digits, dot, dash or underscore.")
        if body.role not in ("student", "admin"):
            raise HTTPException(400, "Invalid role.")
        if db.get_user_by_username(body.username):
            raise HTTPException(409, "This username is already taken.")
        problem = password_problem(body.password, body.username)
        if problem:
            raise HTTPException(400, problem)
        u = db.create_user(body.username, body.password, body.role, body.display_name or body.username)
        db.audit(admin["id"], "user_created", u["username"], {"role": body.role})
        return db.public_user(u)

    @app.patch("/api/admin/users/{uid}")
    def admin_update_user(uid: str, body: UpdateUserBody, admin: dict = Depends(admin_user)):
        target = db.get_user(uid)
        if not target:
            raise HTTPException(404, "User not found.")
        if body.role is not None and body.role not in ("student", "admin"):
            raise HTTPException(400, "Invalid role.")
        demoting = target["role"] == "admin" and (body.role == "student" or body.active is False)
        if demoting and db.count_admins() <= 1:
            raise HTTPException(400, "At least one active administrator must remain.")
        if uid == admin["id"] and (body.role == "student" or body.active is False):
            raise HTTPException(400, "You cannot remove your own administrator access.")
        u = db.update_user(uid, role=body.role, active=body.active, display_name=body.display_name)
        db.audit(admin["id"], "user_updated", target["username"],
                 {k: v for k, v in body.model_dump().items() if v is not None})
        return db.public_user(u)

    @app.post("/api/admin/users/{uid}/password")
    def admin_reset_password(uid: str, body: ResetPasswordBody, admin: dict = Depends(admin_user)):
        target = db.get_user(uid)
        if not target:
            raise HTTPException(404, "User not found.")
        problem = password_problem(body.password, target["username"])
        if problem:
            raise HTTPException(400, problem)
        db.set_password(uid, body.password)
        db.audit(admin["id"], "password_reset", target["username"])
        return {"ok": True}

    @app.delete("/api/admin/users/{uid}")
    def admin_delete_user(uid: str, admin: dict = Depends(admin_user)):
        target = db.get_user(uid)
        if not target:
            raise HTTPException(404, "User not found.")
        if uid == admin["id"]:
            raise HTTPException(400, "You cannot delete your own account.")
        if target["role"] == "admin" and db.count_admins() <= 1:
            raise HTTPException(400, "At least one active administrator must remain.")
        svc.delete_user_files(uid)   # private attachments on disk
        db.delete_user(uid)   # cascades to sessions, preferences, conversations and messages
        db.audit(admin["id"], "user_deleted", target["username"])
        return {"ok": True}

    @app.get("/api/admin/kb")
    def admin_kb(admin: dict = Depends(admin_user)):
        return svc.kb_admin_view()

    @app.post("/api/admin/kb/ingest")
    def admin_ingest(body: IngestBody, admin: dict = Depends(admin_user)):
        try:
            return svc.start_ingest(admin, force=body.force)
        except QuotaError as exc:
            raise HTTPException(409, str(exc))

    @app.put("/api/admin/kb/{doc_id}/ingest")
    def admin_toggle_doc(doc_id: str, body: ToggleBody, admin: dict = Depends(admin_user)):
        try:
            manifest = manifest_edit.set_ingest(doc_id, body.enabled)
        except manifest_edit.ManifestEditError as exc:
            raise HTTPException(400, str(exc))
        svc.reload_manifest(manifest)
        if not body.enabled:
            svc.purge_document(doc_id)   # revocation takes effect immediately
        db.audit(admin["id"], "document_ingest_" + ("enabled" if body.enabled else "disabled"), doc_id)
        return svc.kb_admin_view()

    @app.post("/api/admin/kb/upload")
    async def admin_upload(file: UploadFile = File(...), title: str = Form(...), collection: str = Form(...),
                           authors: str = Form(""), year: str = Form(""), language: str = Form("en"),
                           doc_type: str = Form("document"), topics: str = Form(""),
                           authorization: str = Form(""), admin: dict = Depends(admin_user)):
        if authorization != "confirmed":
            raise HTTPException(400, "Confirm that this document may be processed by external AI services "
                                     "under the course licence.")
        if collection not in COLLECTIONS:
            raise HTTPException(400, "Invalid collection.")
        if language not in ("en", "fr", "de", "it"):
            raise HTTPException(400, "Invalid language.")
        title = title.strip()[:200]
        if not title:
            raise HTTPException(400, "Title is required.")
        data = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "File too large (max 40 MB).")
        if not data.startswith(b"%PDF-"):
            raise HTTPException(400, "Only PDF files are accepted.")
        base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48] or "document"
        doc_id = base
        n = 2
        while svc.rt.manifest.get(doc_id):
            doc_id, n = f"{base}-{n}", n + 1
        target_dir = (ROOT / "knowledge_base" / "uploads").resolve()
        target_dir.mkdir(parents=True, exist_ok=True)
        target = (target_dir / f"{doc_id}.pdf").resolve()
        if target_dir not in target.parents or target.exists():
            raise HTTPException(400, "Invalid file name.")
        target.write_bytes(data)
        entry = {"id": doc_id, "path": f"knowledge_base/uploads/{doc_id}.pdf", "title": title,
                 "authors": [a.strip() for a in authors.split(";") if a.strip()][:12] or ["Unknown"],
                 "year": int(year) if year.strip().isdigit() else None, "doc_type": doc_type.strip()[:40] or "document",
                 "collection": collection, "language": language, "access": "course",
                 "external_ai_processing": "allowed", "ingest": True,
                 "topics": [t.strip() for t in topics.split(",") if t.strip()][:12],
                 "notes": f"Uploaded via web administration by {admin['username']} on "
                          f"{time.strftime('%Y-%m-%d')}; external AI processing attested at upload."}
        if entry["year"] is None:
            del entry["year"]
        try:
            manifest = manifest_edit.register_document(entry)
        except manifest_edit.ManifestEditError as exc:
            target.unlink(missing_ok=True)
            raise HTTPException(400, str(exc))
        svc.reload_manifest(manifest)
        db.audit(admin["id"], "document_uploaded", doc_id, {"bytes": len(data), "collection": collection})
        return {"doc_id": doc_id, "kb": svc.kb_admin_view()}

    @app.get("/api/admin/settings")
    def admin_settings(admin: dict = Depends(admin_user)):
        return {"overrides": svc.overrides(), "config": svc.rt.settings.public_view()}

    @app.put("/api/admin/settings")
    def admin_set_setting(body: SettingBody, admin: dict = Depends(admin_user)):
        try:
            return {"overrides": svc.set_override(body.key, body.value, admin["id"])}
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc))

    @app.get("/api/admin/health")
    def admin_health(admin: dict = Depends(admin_user)):
        s = svc.rt.settings
        view = s.public_view()
        day = time.time() - 86400
        mc = svc.rt.metrics.conn
        errors_24h = mc.execute("SELECT COUNT(*) FROM events WHERE kind = 'error' AND ts >= ?", (day,)).fetchone()[0]
        last_ingest = mc.execute("SELECT MAX(ts) FROM llm_calls WHERE source = 'ingestion' OR turn_id LIKE 'ingest-%'"
                                 ).fetchone()[0]
        kb = svc.rt.store.stats()
        checks = [
            {"name": "Anthropic API key", "ok": view["credentials"]["ANTHROPIC_API_KEY"] == "set",
             "detail": view["credentials"]["ANTHROPIC_API_KEY"]},
            {"name": "OpenAI API key (embeddings)", "ok": view["credentials"]["OPENAI_API_KEY"] == "set",
             "detail": view["credentials"]["OPENAI_API_KEY"]},
            {"name": "Knowledge base indexed", "ok": kb["documents"] > 0,
             "detail": f"{kb['documents']} documents, {kb['chunks']} chunks"},
            {"name": "All chunks embedded", "ok": kb["chunks"] == kb["embedded_chunks"],
             "detail": f"{kb['embedded_chunks']}/{kb['chunks']}"},
            {"name": "Errors in the last 24 h", "ok": errors_24h == 0, "detail": str(errors_24h)},
            {"name": "Restricted documents excluded", "ok": all(
                not evaluate(d).eligible for d in svc.rt.manifest.documents.values() if d.access == "restricted"),
             "detail": ", ".join(d.id for d in svc.rt.manifest.documents.values() if d.access == "restricted") or "none"},
        ]
        def size(p: Path):
            return p.stat().st_size if p.exists() else 0
        return {"checks": checks, "version": hecwise.__version__, "python": platform.python_version(),
                "uptime_s": time.time() - started, "traffic_source": svc.traffic_source,
                "active_runs": sum(1 for r in svc.runs.values() if r.status == "running"),
                "models": {k: v for k, v in s.models.items()}, "embeddings": s.embeddings,
                "limits": s.limits, "last_ingestion": last_ingest,
                "databases": {"index": size(s.index_path), "ragops": size(s.ragops_path),
                              "app": size(s.data_dir / "app.sqlite")}}

    # --------------------------------------------------------------- static
    app.mount("/static", ContentStaticFiles(directory=STATIC), name="static")

    @app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
    def index():
        # canonical / Open Graph URLs must be absolute: the page carries the configured public URL
        page = (STATIC / "index.html").read_text(encoding="utf-8").replace("__ORIGIN__", origin)
        return HTMLResponse(page, headers={"Cache-Control": "no-cache"})

    @app.api_route("/robots.txt", methods=["GET", "HEAD"])
    def robots():
        body = ("# HECwise: only the public entry page is meant to be crawled; everything else needs an account.\n"
                "User-agent: *\nAllow: /$\nDisallow: /api/\n"
                + (f"\nSitemap: {origin}/sitemap.xml\n" if origin else ""))
        return Response(body, media_type="text/plain", headers=PUBLIC_CACHE)

    @app.api_route("/sitemap.xml", methods=["GET", "HEAD"])
    def sitemap():   # sitemap URLs must be absolute: without a public URL, list nothing rather than a bad URL
        body = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                + (f"  <url><loc>{origin}/</loc></url>\n" if origin else "") + "</urlset>\n")
        return Response(body, media_type="application/xml", headers=PUBLIC_CACHE)

    def root_file(path: str, file: Path, media_type: str) -> None:
        app.add_api_route(path, lambda: FileResponse(file, media_type=media_type, headers=PUBLIC_CACHE),
                          methods=["GET", "HEAD"], include_in_schema=False)

    img = STATIC / "img"
    root_file("/favicon.svg", img / "mark.svg", "image/svg+xml")
    root_file("/favicon.ico", img / "favicon.ico", "image/x-icon")
    root_file("/apple-touch-icon.png", img / "apple-touch-icon.png", "image/png")
    root_file("/apple-touch-icon-precomposed.png", img / "apple-touch-icon.png", "image/png")
    root_file("/site.webmanifest", STATIC / "site.webmanifest", "application/manifest+json")

    return app


# ------------------------------------------------------------ static files
class ContentStaticFiles(StaticFiles):
    """Static files whose ETag is a hash of their content.

    Starlette derives the ETag and Last-Modified from the file's mtime and size. In the Nix-built
    Docker image every file has the same fixed mtime (1980-01-01), so a fix that keeps a file's
    size unchanged kept its ETag too: browsers revalidated, got 304 Not Modified and kept running
    the old code. Hashing the content makes any change visible; Last-Modified (meaningless there)
    is dropped so that it cannot answer a revalidation either."""

    _etags: dict[tuple, str] = {}

    def file_response(self, full_path, stat_result, scope, status_code: int = 200) -> Response:
        # ctime changes on every write and cannot be set back like mtime, so an edit always re-hashes
        key = (str(full_path), stat_result.st_size, stat_result.st_mtime_ns, stat_result.st_ctime_ns)
        etag = self._etags.get(key)
        if etag is None:
            with open(full_path, "rb") as f:
                etag = '"' + hashlib.sha256(f.read()).hexdigest()[:32] + '"'
            self._etags[key] = etag
        response = FileResponse(full_path, status_code=status_code, stat_result=stat_result)
        response.headers["etag"] = etag
        del response.headers["last-modified"]
        if self.is_not_modified(response.headers, Headers(scope=scope)):
            return NotModifiedResponse(response.headers)
        return response


# -------------------------------------------------------- public metadata
PUBLIC_CACHE = {"Cache-Control": "public, max-age=86400"}
PUBLIC_URL_RX = re.compile(r"^https?://[A-Za-z0-9.\-]+(:\d{1,5})?(/[A-Za-z0-9._~\-/]*)?$")


def www_twin(public_url: str) -> str:
    """The other spelling of the public URL's host (www.x <-> x), or "" when there is none.
    Only that exact name is redirected: any other Host (127.0.0.1 for the container health
    check, an IP, a test client) is served normally."""
    host = urlsplit(public_url).hostname or ""
    if not host or re.fullmatch(r"[\d.]+|localhost", host):
        return ""
    return host[4:] if host.startswith("www.") else f"www.{host}"


def resolve_public_url(public_url: str | None = None) -> str:
    """The site's public base URL, without a trailing slash, for the canonical, Open Graph,
    JSON-LD and sitemap links. It is only ever what the operator configured (the argument, else
    HECWISE_PUBLIC_URL); it is never taken from the request, whose Host header the client controls.
    Unset gives "": the links become relative and robots.txt / sitemap.xml list no URL."""
    url = (public_url or os.environ.get("HECWISE_PUBLIC_URL") or "").strip().rstrip("/")
    if url and not PUBLIC_URL_RX.match(url):
        raise ValueError(f"HECWISE_PUBLIC_URL must look like https://hecwise.example.org (got {url!r}).")
    return url
