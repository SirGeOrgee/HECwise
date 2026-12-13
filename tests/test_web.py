"""Web layer tests (MOCKED: scripted fake Anthropic client and fake embedder, no network).
They cover authentication, CSRF, role enforcement, conversation isolation, run streaming,
document permissions, server-side Web enforcement and manifest editing safety."""
import json
import shutil

import pytest
from fastapi.testclient import TestClient

from hecwise.kb.chunking import chunk_pages
from hecwise.kb.parsing import Page
from hecwise.runtime import build_runtime
from hecwise.web.appdb import AppDB
from hecwise.web.passwords import hash_password, password_problem, verify_password
from tests.conftest import FakeAnthropic, FakeEmbedder, block_text, block_tool, response

PW = {"admin": "Admin-Passphrase-42", "alice": "Alice-Passphrase-42", "bob": "Bob-Passphrase-42"}
H = {"X-HECwise": "1"}
TAG = '\n<hecwise scope="in_scope" verify="no"/>'


@pytest.fixture
def web(settings, tmp_path, monkeypatch):
    monkeypatch.setenv("HECWISE_TRAFFIC_SOURCE", "test")
    from hecwise.web.server import create_app

    script = [response([block_tool("search_knowledge_base", {"queries": ["impact P&L"]}, "t1")], stop_reason="tool_use"),
              response([block_text("95 % des organisations n'ont aucun impact mesurable [E1]." + TAG)])]
    fake = FakeAnthropic(script)
    emb = FakeEmbedder()
    rt = build_runtime(settings=settings, llm_client=fake, embedder=emb)
    pages = [Page(5, "95 % des organisations ne constatent aucun impact mesurable de la GenAI sur leur P&L.")]
    chunks = chunk_pages("intro-ai-2026", pages)
    rt.store.upsert_document(doc_id="intro-ai-2026", path="knowledge_base/course_materials/x.pdf", sha256="x",
                             title="Introduction à l'IA", collection="course_materials",
                             metadata={"citation": "El Fassi (2026)", "authors": ["I. El Fassi"], "year": 2026},
                             pages=pages, chunks=chunks, embeddings=emb.embed([c.text for c in chunks]),
                             embed_model="fake-embed")
    db = AppDB(tmp_path / "app.sqlite")
    db.create_user("admin", PW["admin"], "admin", "Admin")
    db.create_user("alice", PW["alice"], "student", "Alice")
    db.create_user("bob", PW["bob"], "student", "Bob")
    app = create_app(runtime=rt, appdb=db)
    return app, db


def client(app, user=None):
    c = TestClient(app, base_url="http://testserver")
    if user:
        r = c.post("/api/auth/login", json={"username": user, "password": PW[user]}, headers=H)
        assert r.status_code == 200, r.text
    return c


# ------------------------------------------------------------------ passwords
def test_password_hashing_and_policy():
    h = hash_password("Correct-Horse-1")
    assert h.startswith("scrypt$") and "Correct-Horse-1" not in h
    assert verify_password("Correct-Horse-1", h) and not verify_password("wrong", h)
    assert not verify_password("anything", None)
    assert password_problem("short", "x") and password_problem("alice-is-great-1", "alice")
    assert password_problem("Correct-Horse-1", "alice") is None


# ------------------------------------------------------------------ auth & CSRF
def test_login_session_cookie_and_logout(web):
    app, _ = web
    c = client(app)
    assert c.get("/api/auth/session").json() == {"user": None}
    assert c.get("/api/conversations").status_code == 401
    assert c.post("/api/auth/login", json={"username": "alice", "password": "nope"}, headers=H).status_code == 401
    r = c.post("/api/auth/login", json={"username": "alice", "password": PW["alice"]}, headers=H)
    assert r.status_code == 200 and r.json()["user"]["role"] == "student"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "password" not in r.text.lower()
    assert c.get("/api/auth/session").json()["user"]["username"] == "alice"
    c.post("/api/auth/logout", headers=H)
    assert c.get("/api/conversations").status_code == 401


def test_login_rate_limited(web):
    app, _ = web
    c = client(app)
    codes = [c.post("/api/auth/login", json={"username": "bob", "password": "bad"}, headers=H).status_code for _ in range(6)]
    assert codes[:5] == [401] * 5 and codes[5] == 429


def test_csrf_header_and_origin_required(web):
    app, _ = web
    c = client(app, "alice")
    assert c.post("/api/conversations", json={}).status_code == 403
    assert c.post("/api/conversations", json={}, headers={**H, "Origin": "http://evil.example"}).status_code == 403
    assert c.post("/api/conversations", json={}, headers=H).status_code == 200


def test_security_headers(web):
    app, _ = web
    r = client(app).get("/")
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert client(app).get("/api/auth/session").headers["cache-control"] == "no-store"


def test_public_metadata_files(web, monkeypatch):
    from hecwise.web.server import create_app, resolve_public_url

    app, db = web
    runtime = app.state.service.engine.runtime
    monkeypatch.delenv("HECWISE_PUBLIC_URL", raising=False)   # a developer's .env may set it
    c = client(create_app(runtime=runtime, appdb=db))
    # no public URL configured: links stay relative, robots/sitemap list no URL
    page = c.get("/").text
    assert '<link rel="canonical" href="/">' in page and "__ORIGIN__" not in page
    robots = c.get("/robots.txt")
    assert robots.headers["content-type"].startswith("text/plain")
    assert "Disallow: /api/" in robots.text and "Sitemap" not in robots.text
    assert "<loc>" not in c.get("/sitemap.xml").text
    # the Host header is never used, even when forged
    assert "evil" not in c.get("/", headers={"host": "evil.example"}).text
    manifest = c.get("/site.webmanifest")
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    for icon in manifest.json()["icons"]:
        assert c.get(icon["src"]).status_code == 200
    for path, ctype in [("/favicon.ico", "image/x-icon"), ("/favicon.svg", "image/svg+xml"),
                        ("/apple-touch-icon.png", "image/png"), ("/static/img/og-image.png", "image/png")]:
        r = c.get(path)
        assert r.status_code == 200 and r.headers["content-type"].startswith(ctype), path
    assert c.head("/robots.txt").status_code == 200
    assert c.get("/api/auth/session").headers["x-robots-tag"] == "noindex, nofollow"

    # the operator's public URL (argument, else HECWISE_PUBLIC_URL) makes every link absolute
    c = client(create_app(runtime=runtime, appdb=db, public_url="https://hecwise.example.org/"))
    page = c.get("/").text
    assert '<link rel="canonical" href="https://hecwise.example.org/">' in page
    assert 'content="https://hecwise.example.org/static/img/og-image.png"' in page
    assert "Sitemap: https://hecwise.example.org/sitemap.xml" in c.get("/robots.txt").text
    assert "<loc>https://hecwise.example.org/</loc>" in c.get("/sitemap.xml").text
    monkeypatch.setenv("HECWISE_PUBLIC_URL", "http://localhost:8000")
    assert resolve_public_url() == "http://localhost:8000"
    for bad in ("hecwise.example.org", 'https://x.org/"><script>', "javascript:alert(1)"):
        with pytest.raises(ValueError):
            resolve_public_url(bad)

# ------------------------------------------------------------------ roles & isolation
def test_admin_endpoints_require_admin(web):
    app, _ = web
    student, admin = client(app, "alice"), client(app, "admin")
    for path in ("/api/admin/ragops", "/api/admin/users", "/api/admin/kb", "/api/admin/health", "/api/admin/audit"):
        assert student.get(path).status_code == 403, path
        assert admin.get(path).status_code == 200, path
    assert student.post("/api/admin/users", json={"username": "eve", "password": "Eve-Passphrase-1", "role": "admin"},
                        headers=H).status_code == 403


def test_admin_cannot_remove_last_admin_or_self(web):
    app, db = web
    admin = client(app, "admin")
    me = admin.get("/api/auth/me").json()["user"]
    assert admin.patch(f"/api/admin/users/{me['id']}", json={"role": "student"}, headers=H).status_code in (400, 409)
    assert admin.delete(f"/api/admin/users/{me['id']}", headers=H).status_code in (400, 409)


def test_conversations_are_isolated(web):
    app, _ = web
    alice, bob, admin = client(app, "alice"), client(app, "bob"), client(app, "admin")
    cid = alice.post("/api/conversations", json={}, headers=H).json()["id"]
    assert alice.get(f"/api/conversations/{cid}").status_code == 200
    for other in (bob, admin):
        assert other.get(f"/api/conversations/{cid}").status_code == 404
        assert other.delete(f"/api/conversations/{cid}", headers=H).status_code == 404
        assert other.post(f"/api/conversations/{cid}/messages", json={"text": "hi"}, headers=H).status_code == 404
        assert all(c["id"] != cid for c in other.get("/api/conversations").json())


# ------------------------------------------------------------------ chat run (mocked LLM)
def test_message_run_streams_events_and_persists(web):
    app, _ = web
    alice = client(app, "alice")
    cid = alice.post("/api/conversations", json={}, headers=H).json()["id"]
    run_id = alice.post(f"/api/conversations/{cid}/messages", json={"text": "Quel impact sur le P&L ?"}, headers=H).json()["run_id"]
    events = []
    with alice.stream("GET", f"/api/runs/{run_id}/events") as s:
        for line in s.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    types = [e["type"] for e in events]
    assert types[0] == "turn_start" and types[-1] == "done"
    assert {"llm_start", "tool_start", "tool_end", "scope", "final_gate"} <= set(types)
    tool_end = next(e for e in events if e["type"] == "tool_end")
    assert tool_end["tool"] == "search_knowledge_base" and tool_end["detail"]["hits"][0]["doc_id"] == "intro-ai-2026"
    msg = events[-1]["message"]
    assert msg["sources"][0]["id"] == "E1" and msg["sources"][0]["page"] == 5 and msg["web_enabled"] is False
    stored = alice.get(f"/api/conversations/{cid}").json()
    assert len(stored["messages"]) == 1 and stored["conversation"]["title"] != "New conversation"
    # another user cannot attach to the run
    assert client(app, "bob").get(f"/api/runs/{run_id}/events").status_code == 404


def test_message_length_limit(web):
    app, _ = web
    alice = client(app, "alice")
    cid = alice.post("/api/conversations", json={}, headers=H).json()["id"]
    assert alice.post(f"/api/conversations/{cid}/messages", json={"text": "x" * 8001}, headers=H).status_code == 422


# ------------------------------------------------------------------ web access enforcement
def test_global_web_switch_enforced_server_side(web):
    app, _ = web
    admin, alice = client(app, "admin"), client(app, "alice")
    cid = alice.post("/api/conversations", json={}, headers=H).json()["id"]
    assert alice.put(f"/api/conversations/{cid}/web", json={"enabled": True}, headers=H).json()["web_enabled"]
    assert admin.put("/api/admin/settings", json={"key": "web_allowed", "value": False}, headers=H).status_code == 200
    cid2 = alice.post("/api/conversations", json={}, headers=H).json()["id"]
    assert alice.put(f"/api/conversations/{cid2}/web", json={"enabled": True}, headers=H).status_code == 403
    assert alice.put("/api/admin/settings", json={"key": "web_allowed", "value": True}, headers=H).status_code == 403


# ------------------------------------------------------------------ documents
def test_document_permissions(web):
    app, _ = web
    alice = client(app, "alice")
    assert any(d["doc_id"] == "intro-ai-2026" for d in alice.get("/api/documents").json()["documents"])
    assert all(d["doc_id"] != "hbs-maincase" for d in alice.get("/api/documents").json()["documents"])
    assert alice.get("/api/documents/intro-ai-2026").status_code == 200
    assert alice.get("/api/documents/intro-ai-2026/pages/5").json()["text"].startswith("95 %")
    for path in ("/api/documents/hbs-maincase", "/api/documents/hbs-maincase/file", "/api/documents/hbs-maincase/pages/1",
                 "/api/documents/..%2F..%2F.env/file"):
        assert alice.get(path).status_code in (403, 404), path


def test_restricted_document_cannot_be_enabled_from_admin_ui(web):
    app, _ = web
    admin = client(app, "admin")
    r = admin.put("/api/admin/kb/hbs-maincase/ingest", json={"enabled": True}, headers=H)
    assert r.status_code in (400, 403)


def test_upload_requires_attestation_and_pdf(web):
    app, _ = web
    admin = client(app, "admin")
    form = {"title": "X", "collection": "academic_readings", "language": "en", "authorization": ""}
    r = admin.post("/api/admin/kb/upload", data=form, files={"file": ("x.pdf", b"%PDF-1.4 test", "application/pdf")}, headers=H)
    assert r.status_code == 400
    form["authorization"] = "confirmed"
    r = admin.post("/api/admin/kb/upload", data=form, files={"file": ("x.pdf", b"MZ not a pdf", "application/pdf")}, headers=H)
    assert r.status_code == 400


# ------------------------------------------------------------------ manifest editing
def test_manifest_edit_refuses_restricted_and_round_trips(tmp_path):
    from hecwise.config import CONFIG_DIR
    from hecwise.web.manifest_edit import set_ingest

    path = tmp_path / "documents.yaml"
    shutil.copy(CONFIG_DIR / "documents.yaml", path)
    original = path.read_text(encoding="utf-8")
    with pytest.raises(Exception):
        set_ingest("hbs-maincase", True, path=path)
    assert path.read_text(encoding="utf-8") == original
    m = set_ingest("davenport-alavi-2023", False, path=path)
    assert m.get("davenport-alavi-2023").ingest is False
    m = set_ingest("davenport-alavi-2023", True, path=path)
    assert m.get("davenport-alavi-2023").ingest is True
    assert m.get("hbs-maincase").ingest is False


def test_bare_domain_redirects_to_www_public_url(web):
    from hecwise.web.server import create_app, www_twin

    app, db = web
    runtime = app.state.service.engine.runtime
    c = TestClient(create_app(runtime=runtime, appdb=db, public_url="https://www.hecwise.example"),
                   follow_redirects=False)
    r = c.get("/api/documents?collection=x", headers={"host": "hecwise.example"})
    assert r.status_code == 301 and r.headers["location"] == "https://www.hecwise.example/api/documents?collection=x"
    r = c.post("/api/auth/login", json={}, headers={"host": "hecwise.example", **H})
    assert r.status_code == 308   # a POST keeps its method and body
    # the canonical host, the container health check and other hosts are served normally
    assert c.get("/robots.txt", headers={"host": "www.hecwise.example"}).status_code == 200
    assert c.get("/robots.txt", headers={"host": "127.0.0.1:8000"}).status_code == 200
    assert c.get("/robots.txt", headers={"host": "other.example"}).status_code == 200
    # and the other way round when the public URL is the bare domain
    c = TestClient(create_app(runtime=runtime, appdb=db, public_url="https://hecwise.example"), follow_redirects=False)
    assert c.get("/", headers={"host": "www.hecwise.example"}).headers["location"] == "https://hecwise.example/"
    # nothing to redirect without a public URL, or for an IP / localhost
    assert www_twin("") == www_twin("http://127.0.0.1:8000") == www_twin("http://localhost:8000") == ""


def test_initial_accounts_created_on_first_start_only(tmp_path):
    from hecwise.web.bootstrap import bootstrap_accounts

    db = AppDB(tmp_path / "app.sqlite")
    env = {"HECWISE_INIT_ADMIN_PASSWORD": "Root-Passphrase-42", "HECWISE_INIT_STUDENT_PASSWORD": ""}
    notes = bootstrap_accounts(db, env)
    assert [u["username"] for u in db.list_users()] == ["admin"]
    assert db.authenticate("admin", "Root-Passphrase-42")["role"] == "admin"
    assert any("student: not created" in n for n in notes)
    assert not any("Root-Passphrase-42" in n for n in notes)        # never logs a password
    # accounts exist: nothing is created or changed any more, even with new variables
    env["HECWISE_INIT_STUDENT_PASSWORD"] = "Learner-Passphrase-42"
    assert bootstrap_accounts(db, env) == [] and len(db.list_users()) == 1
    # a password the policy refuses is reported, not created
    db2 = AppDB(tmp_path / "app2.sqlite")
    notes = bootstrap_accounts(db2, {"HECWISE_INIT_ADMIN_PASSWORD": "admin-is-my-password"})
    assert db2.list_users() == [] and "refused" in notes[0]


def test_static_change_of_same_size_is_not_served_stale(tmp_path, web):
    """In the Docker image every file has the same 1980 mtime: an mtime+size ETag would answer
    304 to a same-size fix and the browser would keep the old code."""
    import os

    from fastapi import FastAPI

    from hecwise.web.server import ContentStaticFiles

    f = tmp_path / "app.js"
    f.write_text("console.log('old');")
    os.utime(f, (315532800, 315532800))           # 1980-01-01, as in the image
    app = FastAPI()
    app.mount("/static", ContentStaticFiles(directory=tmp_path), name="static")
    c = TestClient(app)
    r1 = c.get("/static/app.js")
    assert "last-modified" not in r1.headers
    assert c.get("/static/app.js", headers={"if-none-match": r1.headers["etag"]}).status_code == 304
    f.write_text("console.log('new');")            # same size, same mtime: only the content differs
    os.utime(f, (315532800, 315532800))
    r2 = c.get("/static/app.js", headers={"if-none-match": r1.headers["etag"]})
    assert r2.status_code == 200 and "new" in r2.text and r2.headers["etag"] != r1.headers["etag"]
    # every static file, vendor libraries included, is revalidated on each load
    hw, _ = web
    assert client(hw).get("/static/vendor/htm.mjs").headers["cache-control"] == "no-cache"
