"""Attachment tests (MOCKED: scripted fake Anthropic client and fake embedder, no network).
They cover validation, extraction of every format, the restricted-document block, privacy and
isolation, deletion scrubbing, the private web-query filter, the read_attachment tool and the
run stream with attachments. Attachments never touch the shared knowledge base."""
import io
import json
import zipfile

import pytest

from hecwise.attachments import AttachmentContext, AttachmentError, AttachmentStore, extract, validate
from hecwise.security.sanitize import check_outbound_query, check_private_query
from tests.conftest import block_text, block_tool, response
from tests.test_web import H, TAG, client, web  # noqa: F401  (fixture re-export)


# ------------------------------------------------------------------ sample files
def make_pdf(texts):
    import pymupdf
    doc = pymupdf.open()
    for t in texts:
        page = doc.new_page()
        page.insert_text((72, 72), t, fontsize=11)
        page.insert_text((72, 100), "This sentence pads the page so it is not treated as scanned.", fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


def make_png(w=40, h=30):
    import pymupdf
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), False)
    pix.clear_with(200)
    return pix.tobytes("png")


def make_docx(paragraphs, table=None):
    import docx
    d = docx.Document()
    for p in paragraphs:
        d.add_paragraph(p)
    if table:
        t = d.add_table(rows=len(table), cols=len(table[0]))
        for i, row in enumerate(table):
            for j, v in enumerate(row):
                t.cell(i, j).text = v
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def make_xlsx(rows):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Budget"
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def make_zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries:
            z.writestr(name, data)
    return buf.getvalue()


# ------------------------------------------------------------------ validation & extraction
def test_validation_refuses_bad_files():
    with pytest.raises(AttachmentError, match="docx"):
        validate("old.doc", b"\xd0\xcf\x11\xe0data")
    with pytest.raises(AttachmentError, match="HEIC"):
        validate("photo.heic", b"....")
    with pytest.raises(AttachmentError, match="Unsupported"):
        validate("run.exe", b"MZ....")
    with pytest.raises(AttachmentError, match="PDF"):
        validate("fake.pdf", b"<html>not a pdf</html>")
    with pytest.raises(AttachmentError, match="image"):
        validate("fake.png", b"GIF89a....")
    with pytest.raises(AttachmentError, match="empty"):
        validate("empty.txt", b"")
    with pytest.raises(AttachmentError, match="text"):
        validate("bin.txt", b"abc\x00def")
    macro = make_zip([("[Content_Types].xml", "x"), ("word/document.xml", "x"), ("word/vbaProject.bin", "x")])
    with pytest.raises(AttachmentError, match="Macro"):
        validate("m.docx", macro)
    bomb = make_zip([(f"f{i}.xml", "") for i in range(5001)] + [("word/document.xml", "x")])
    with pytest.raises(AttachmentError, match="unreasonable"):
        validate("bomb.docx", bomb)
    with pytest.raises(AttachmentError, match="main content"):
        validate("x.xlsx", make_zip([("[Content_Types].xml", "x")]))
    assert validate("../../etc/report.pdf", make_pdf(["hi"])) == ("report.pdf", "pdf")


def test_extract_every_format(tmp_path):
    pages, images, info = extract("pdf", make_pdf(["Revenue grew 12 percent in 2025.", "Second page text here."]), tmp_path)
    assert len(pages) == 2 and "Revenue grew" in pages[0] and not images
    pages, _, _ = extract("docx", make_docx(["Internal memo on controls."], [["Item", "CHF"], ["Audit", "4500"]]), tmp_path)
    assert "Internal memo" in pages[0] and "4500" in pages[0]
    pages, _, info = extract("xlsx", make_xlsx([["Account", "Q1"], ["Sales", 1200], ["Costs", 800]]), tmp_path)
    assert "Budget" in pages[0] and "Sales" in pages[0] and "1200" in pages[0]
    assert any("formula" in w.lower() for w in info["warnings"])
    pages, _, _ = extract("csv", "a;b\n1;2\n3;4\n".encode(), tmp_path)
    assert "1" in pages[0] and "4" in pages[0]
    pages, _, _ = extract("txt", "Café notes — élève".encode("utf-8"), tmp_path)
    assert pages == ["Café notes — élève"]
    pages, images, info = extract("png", make_png(), tmp_path)
    assert images and info.get("width") == 40


def test_scanned_pdf_page_rendered_for_vision(tmp_path):
    import pymupdf
    doc = pymupdf.open()
    doc.new_page()                      # no text: behaves like a scanned page
    data = doc.tobytes()
    _, images, info = extract("pdf", data, tmp_path)
    assert images == ["page-1.png"] and (tmp_path / "page-1.png").exists()


def test_restricted_document_hash_blocked(tmp_path):
    data = make_pdf(["Restricted case"])
    import hashlib
    store = AttachmentStore(tmp_path, blocked_hashes=lambda: {hashlib.sha256(data).hexdigest()})
    with pytest.raises(AttachmentError, match="restricted"):
        store.save("alice", "case.pdf", data)
    assert not any(tmp_path.rglob("*.pdf"))


def test_store_rejects_path_traversal(tmp_path):
    store = AttachmentStore(tmp_path)
    with pytest.raises(AttachmentError):
        store.pages("../bob", "att_000000000000")
    with pytest.raises(AttachmentError):
        store.pages("alice", "../../x")


# ------------------------------------------------------------------ private web filter
def test_private_query_filter():
    texts = ["The confidential Helvetia Retail budget shows operating costs of CHF 1,234,567 for the year 2025 in total."]
    names = ["helvetia_budget_2025.xlsx"]
    ok = lambda q: check_private_query(q, texts, names)[0]
    assert ok("what is variance analysis in management accounting")
    assert ok("IFRS 15 revenue recognition 2025")                       # a year alone is fine
    assert not ok("budget shows operating costs of CHF for the year")   # 6-word overlap
    assert not ok("benchmark 1,234,567 operating costs")                # figure from the file
    assert not ok("Helvetia retail benchmarks")                         # distinctive file-name word
    assert not ok("contact jane.doe@example.com")
    assert not ok("transfer to CH9300762011623852957")
    assert not ok("transfer to CH93 0076 2011 6238 5295 7")
    assert ok("ISO 9001 and IFRS 16 overview")
    allowed, _ = check_outbound_query("Helvetia margins", [], [], private_texts=texts, private_names=names)
    assert not allowed


# ------------------------------------------------------------------ web API
def _svc(app):
    return app.state.service


def _upload(c, cid, name, data):
    return c.post(f"/api/conversations/{cid}/attachments", files={"file": (name, data)}, headers=H)


def _ack(c):
    assert c.put("/api/preferences", json={"attach_notice_ack": True}, headers=H).status_code == 200


def _events(c, run_id):
    out = []
    with c.stream("GET", f"/api/runs/{run_id}/events") as s:
        for line in s.iter_lines():
            if line.startswith("data: "):
                out.append(json.loads(line[6:]))
    return out


def test_upload_requires_notice_and_is_private(web):
    app, _ = web
    alice, bob = client(app, "alice"), client(app, "bob")
    cid = alice.post("/api/conversations", json={}, headers=H).json()["id"]
    pdf = make_pdf(["Quarterly controlling report."])
    assert _upload(alice, cid, "report.pdf", pdf).status_code == 428
    _ack(alice)
    r = _upload(alice, cid, "report.pdf", pdf)
    assert r.status_code == 200, r.text
    meta = r.json()
    assert meta["kind"] == "pdf" and meta["pages"] == 1 and meta["preview"] and "sha256" not in meta
    aid = meta["id"]
    assert alice.get(f"/api/conversations/{cid}/attachments/{aid}/pages/1").json()["text"].startswith("Quarterly")
    assert alice.get(f"/api/conversations/{cid}/attachments/{aid}/file").content == pdf
    # another user sees nothing
    _ack(bob)
    for path in (f"/api/conversations/{cid}/attachments", f"/api/conversations/{cid}/attachments/{aid}/file",
                 f"/api/conversations/{cid}/attachments/{aid}/pages/1"):
        assert bob.get(path).status_code == 404, path
    assert bob.delete(f"/api/conversations/{cid}/attachments/{aid}", headers=H).status_code == 404
    bob_cid = bob.post("/api/conversations", json={}, headers=H).json()["id"]
    assert bob.post(f"/api/conversations/{bob_cid}/messages", json={"text": "x", "attachment_ids": [aid]},
                    headers=H).status_code == 400
    # never in the shared knowledge base
    assert all(d["doc_id"] != aid for d in _svc(app).rt.store.documents())
    assert _upload(alice, cid, "bad.exe", b"MZ").status_code == 400


def test_attachment_limit_per_conversation(web):
    app, _ = web
    alice = client(app, "alice")
    _ack(alice)
    cid = alice.post("/api/conversations", json={}, headers=H).json()["id"]
    for i in range(10):
        assert _upload(alice, cid, f"n{i}.txt", f"note {i}".encode()).status_code == 200
    r = _upload(alice, cid, "n11.txt", b"one too many")
    assert r.status_code == 400 and "at most 10" in r.json()["detail"]


def test_run_with_attachment_cites_a_ids_and_follow_up(web):
    app, _ = web
    svc = _svc(app)
    seen = []

    def answer(text):
        def f(kwargs):
            seen.append(kwargs)
            return response([block_text(text + TAG)])
        return f
    svc.rt.llm.client.script[:] = [
        answer("The report states revenue grew by 12 percent [A1]."),
        lambda kw: (seen.append(kw), response([block_tool("read_attachment", {"attachment_id": aid, "pages": [2]}, "t1")],
                                              stop_reason="tool_use"))[1],
        answer("Page 2 covers the cost outlook [A2]."),
    ]
    alice = client(app, "alice")
    _ack(alice)
    cid = alice.post("/api/conversations", json={}, headers=H).json()["id"]
    aid = _upload(alice, cid, "report.pdf", make_pdf(["Revenue grew by 12 percent.", "Cost outlook for 2026."])).json()["id"]
    run = alice.post(f"/api/conversations/{cid}/messages", json={"text": "Summarize my file", "attachment_ids": [aid]},
                     headers=H).json()["run_id"]
    ev = _events(alice, run)
    assert ev[-1]["type"] == "done", ev[-1]
    att_ev = next(e for e in ev if e["type"] == "attachments")
    assert att_ev["items"][0]["name"] == "report.pdf"
    msg = ev[-1]["message"]
    src = {s["id"]: s for s in msg["sources"]}
    assert src["A1"]["kind"] == "attachment" and src["A1"]["doc_id"] == aid and "Revenue" in src["A1"]["passage"]
    assert msg["attachments"][0]["id"] == aid
    sent = json.dumps(seen[0]["messages"], ensure_ascii=False, default=str)
    assert "Revenue grew by 12 percent" in sent
    # follow-up without re-attaching: the tool reads page 2 of the earlier attachment
    run = alice.post(f"/api/conversations/{cid}/messages", json={"text": "And page 2?"}, headers=H).json()["run_id"]
    ev = _events(alice, run)
    assert ev[-1]["type"] == "done", ev[-1]
    tool_end = next(e for e in ev if e["type"] == "tool_end" and e["tool"] == "read_attachment")
    assert tool_end["ok"] and tool_end["detail"]["attachment"]["pages"] == [2]
    assert any(s["id"] == "A2" and "Cost outlook" in s["passage"] for s in ev[-1]["message"]["sources"])
    # metadata says which turn the file was sent with
    lst = alice.get(f"/api/conversations/{cid}/attachments").json()["attachments"]
    assert lst[0]["turn"] == 0


def test_image_attachment_sent_as_image_block(web):
    app, _ = web
    svc = _svc(app)
    seen = []
    svc.rt.llm.client.script[:] = [lambda kw: (seen.append(kw), response([block_text("The screenshot shows a chart [A1]." + TAG)]))[1]]
    alice = client(app, "alice")
    _ack(alice)
    cid = alice.post("/api/conversations", json={}, headers=H).json()["id"]
    aid = _upload(alice, cid, "screenshot.png", make_png()).json()["id"]
    run = alice.post(f"/api/conversations/{cid}/messages", json={"text": "What is this?", "attachment_ids": [aid]},
                     headers=H).json()["run_id"]
    ev = _events(alice, run)
    assert ev[-1]["type"] == "done"
    blocks = [b for m in seen[0]["messages"] if isinstance(m["content"], list) for b in m["content"]]
    assert any(b.get("type") == "image" for b in blocks)
    a1 = next(s for s in ev[-1]["message"]["sources"] if s["id"] == "A1")
    assert a1["media"] == "image"


def test_delete_scrubs_files_ledger_and_messages(web):
    app, _ = web
    svc = _svc(app)
    svc.rt.llm.client.script[:] = [response([block_text("Revenue grew by 12 percent [A1]." + TAG)])]
    alice = client(app, "alice")
    _ack(alice)
    cid = alice.post("/api/conversations", json={}, headers=H).json()["id"]
    aid = _upload(alice, cid, "report.pdf", make_pdf(["Revenue grew by 12 percent."])).json()["id"]
    run = alice.post(f"/api/conversations/{cid}/messages", json={"text": "Summarize", "attachment_ids": [aid]},
                     headers=H).json()["run_id"]
    assert _events(alice, run)[-1]["type"] == "done"
    folder = svc.engine.attachments.root / next(iter(p.name for p in svc.engine.attachments.root.iterdir()))
    assert any(folder.rglob(aid))
    r = alice.delete(f"/api/conversations/{cid}/attachments/{aid}", headers=H)
    assert r.status_code == 200 and r.json()["deleted"]
    assert not (folder / aid).exists()
    conv = alice.get(f"/api/conversations/{cid}").json()
    a1 = next(s for s in conv["messages"][0]["sources"] if s["id"] == "A1")
    assert a1["unavailable"] and a1["passage"] == ""
    assert conv["messages"][0]["attachments"][0]["deleted"]
    assert "Revenue grew" not in json.dumps(conv["messages"][0]["sources"])
    state = svc.load_conversation(cid, svc.appdb.get_user_by_username("alice"))
    assert all("Revenue grew" not in e.text for e in state.ledger.items.values())
    assert alice.get(f"/api/conversations/{cid}/attachments/{aid}/file").status_code == 404
    # the deleted attachment cannot be sent again
    assert alice.post(f"/api/conversations/{cid}/messages", json={"text": "again", "attachment_ids": [aid]},
                      headers=H).status_code == 400


def test_conversation_delete_removes_files(web):
    app, _ = web
    svc = _svc(app)
    alice = client(app, "alice")
    _ack(alice)
    cid = alice.post("/api/conversations", json={}, headers=H).json()["id"]
    aid = _upload(alice, cid, "n.txt", b"private note").json()["id"]
    assert list(svc.engine.attachments.root.rglob(aid))
    assert alice.delete(f"/api/conversations/{cid}", headers=H).status_code == 200
    assert not list(svc.engine.attachments.root.rglob(aid))


def test_read_attachment_tool_denies_unknown_and_deleted(tmp_path):
    store = AttachmentStore(tmp_path)
    meta = store.save("alice", "memo.txt", b"Line one of the memo.")
    ctx = AttachmentContext(store, "alice", [meta.to_dict(), {**meta.to_dict(), "id": "att_aaaaaaaaaaaa", "deleted": True}])
    assert ctx.get(meta.id) and ctx.get("att_aaaaaaaaaaaa") is None
    assert ctx.pages("att_aaaaaaaaaaaa") == []
    assert "Line one" in " ".join(ctx.private_texts())
    other = AttachmentContext(store, "bob", [])
    assert not other and other.get(meta.id) is None


def test_attachments_marked_sent_before_the_run_finishes(web):
    """A client that reloads right after sending must not see the files as still pending."""
    import threading
    app, _ = web
    svc = _svc(app)
    gate = threading.Event()

    def slow(kwargs):
        gate.wait(10)
        return response([block_text("Done." + TAG)])
    svc.rt.llm.client.script[:] = [slow]
    alice = client(app, "alice")
    _ack(alice)
    cid = alice.post("/api/conversations", json={}, headers=H).json()["id"]
    aid = _upload(alice, cid, "n.txt", b"a private note about budgets").json()["id"]
    run = alice.post(f"/api/conversations/{cid}/messages", json={"text": "Read it", "attachment_ids": [aid]},
                     headers=H).json()["run_id"]
    assert alice.get(f"/api/conversations/{cid}/attachments").json()["attachments"][0]["turn"] == 0
    gate.set()
    assert _events(alice, run)[-1]["type"] == "done"
