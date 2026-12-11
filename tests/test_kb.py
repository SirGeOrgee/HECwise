from pathlib import Path

import pymupdf
import pytest
import yaml

from hecwise.kb import ingest as ingest_mod
from hecwise.kb.chunking import chunk_pages
from hecwise.kb.parsing import Page
from hecwise.kb.retrieval import HybridRetriever, fts_query
from hecwise.kb.store import KnowledgeStore
from hecwise.security import policy
from hecwise.security.policy import Manifest
from tests.conftest import FakeEmbedder


def test_chunking_respects_pages_and_ids():
    long = "\n\n".join(f"Paragraph {i} " + "word " * 120 for i in range(8))
    pages = [Page(1, "# Intro\nShort slide text."), Page(2, long)]
    chunks = chunk_pages("doc", pages, target_tokens=200, overlap_tokens=40)
    assert chunks[0].chunk_id == "doc:p1:c0" and chunks[0].section == "Intro"
    p2 = [c for c in chunks if c.page == 2]
    assert len(p2) > 1 and all(c.page == 2 for c in p2)
    assert len({c.chunk_id for c in chunks}) == len(chunks)


def test_fts_query_sanitizes():
    q = fts_query('What is "RAG"? AND OR NOT (hallucination)')
    assert '"hallucination"*' in q and "AND" not in q.split(" OR ")[0]
    assert fts_query("the of and") is None


def _store_with_docs(tmp_path, embedder):
    store = KnowledgeStore(tmp_path / "idx.sqlite")
    docs = {
        "audit": ["Auditors use AI for risk assessment and anomaly detection in journal entries.",
                  "Big Four firms invest in AI tools; regulators ask for explainability."],
        "review": ["A literature review follows four stages: brainstorming, scope, extraction, writing.",
                   "Boolean search queries are generated for Web of Science."],
        "slides": ["95 % des organisations ne constatent aucun impact mesurable sur le P&L.",
                   "L'IA fantôme (shadow AI) concerne plus de 90 % des organisations."],
    }
    for doc_id, texts in docs.items():
        pages = [Page(i + 1, t) for i, t in enumerate(texts)]
        chunks = chunk_pages(doc_id, pages)
        vecs = embedder.embed([c.text for c in chunks], purpose="document")
        store.upsert_document(doc_id=doc_id, path=f"knowledge_base/{doc_id}.pdf", sha256=doc_id, title=doc_id.title(),
                              collection="methodologies" if doc_id == "review" else "academic_readings",
                              metadata={"citation": doc_id}, pages=pages, chunks=chunks, embeddings=vecs,
                              embed_model="fake-embed")
    return store


def test_hybrid_search_filters_and_diversity(tmp_path, settings):
    emb = FakeEmbedder()
    store = _store_with_docs(tmp_path, emb)
    r = HybridRetriever(store, emb, settings)
    hits = r.search(["AI in auditing risk assessment"])
    assert hits and hits[0].doc_id == "audit"
    assert all(h.doc_id == "review" for h in r.search(["stages"], collection="methodologies"))
    assert all(h.doc_id == "slides" for h in r.search(["organisations"], doc_ids=["slides"]))
    assert all(h.page == 2 for h in r.search(["Boolean search Web of Science"], doc_ids=["review"], pages=(2, 2)))
    capped = r.search(["AI organisations review"], max_per_document=1, top_k=10)
    assert len({h.doc_id for h in capped}) == len(capped)


def test_degrades_to_bm25_when_embeddings_fail(tmp_path, settings):
    store = _store_with_docs(tmp_path, FakeEmbedder())
    r = HybridRetriever(store, FakeEmbedder(fail=True), settings)
    hits = r.search(["Boolean search"])
    assert r.last_degraded and hits and hits[0].doc_id == "review"


def test_delete_document_removes_everything(tmp_path):
    emb = FakeEmbedder()
    store = _store_with_docs(tmp_path, emb)
    store.delete_document("audit")
    assert store.document("audit") is None and not store.bm25('"auditors"', 5)
    assert all(not cid.startswith("audit") for cid in store.matrix()[1])


# ------------------------------------------------------------------ ingest
def _make_pdf(path: Path, texts):
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for t in texts:
        page = doc.new_page()
        page.insert_text((72, 72), t)
    doc.save(str(path))


@pytest.fixture
def fake_root(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "ROOT", tmp_path)
    _make_pdf(tmp_path / "knowledge_base/readings/a.pdf",
              ["Artificial intelligence in auditing improves risk assessment for auditors and audit firms.",
               "Second page about professional judgment and explainability of machine learning tools."])
    _make_pdf(tmp_path / "knowledge_base/readings/a_copy.pdf",
              ["Artificial intelligence in auditing improves risk assessment for auditors and audit firms.",
               "Second page about professional judgment and explainability of machine learning tools."])
    _make_pdf(tmp_path / "reference_materials/case/secret.pdf", ["CONFIDENTIAL CASE TEXT"])
    manifest = {"documents": [
        {"id": "a", "path": "knowledge_base/readings/a.pdf", "title": "A", "collection": "academic_readings",
         "access": "course", "external_ai_processing": "allowed", "ingest": True},
        {"id": "a-copy", "path": "knowledge_base/readings/a_copy.pdf", "title": "A copy",
         "collection": "academic_readings", "access": "course", "external_ai_processing": "allowed", "ingest": True},
        {"id": "secret", "path": "reference_materials/case/secret.pdf", "title": "Secret", "collection": "reference",
         "access": "restricted", "external_ai_processing": "pending_authorization", "ingest": False},
    ]}
    mpath = tmp_path / "documents.yaml"
    mpath.write_text(yaml.safe_dump(manifest), encoding="utf-8")
    return tmp_path, mpath


def test_ingest_policy_incremental_duplicates_and_purge(fake_root, settings, monkeypatch):
    root, mpath = fake_root
    opened = []
    real_parse = ingest_mod.parse_pdf
    monkeypatch.setattr(ingest_mod, "parse_pdf", lambda p: opened.append(str(p)) or real_parse(p))
    store = KnowledgeStore(root / "idx.sqlite")
    emb = FakeEmbedder()

    rep = ingest_mod.ingest(store, Manifest(mpath), emb, settings, use_vision=False)
    assert rep.indexed == ["a"]
    assert rep.duplicates == [("a-copy", "a")]
    assert ("secret", "restricted document (licence/confidentiality)") in rep.skipped
    assert not any("secret" in p for p in opened), "restricted file must never be opened"

    rep2 = ingest_mod.ingest(store, Manifest(mpath), emb, settings, use_vision=False)
    assert rep2.unchanged == ["a"] and not rep2.indexed

    # access revoked in the manifest -> purged from the operational index
    data = yaml.safe_load(mpath.read_text())
    data["documents"][0]["ingest"] = False
    mpath.write_text(yaml.safe_dump(data))
    rep3 = ingest_mod.ingest(store, Manifest(mpath), emb, settings, use_vision=False)
    assert "a" in rep3.purged and store.document("a") is None


def test_unregistered_files_reported_not_indexed(fake_root):
    root, mpath = fake_root
    _make_pdf(root / "knowledge_base/readings/new.pdf", ["new"])
    assert Path("knowledge_base/readings/new.pdf") in Manifest(mpath).scan_unregistered()


def test_manifest_metadata_edit_applied_without_reembedding(fake_root, settings):
    root, mpath = fake_root
    store = KnowledgeStore(root / "idx.sqlite")
    emb = FakeEmbedder()
    ingest_mod.ingest(store, Manifest(mpath), emb, settings, use_vision=False)
    data = yaml.safe_load(mpath.read_text())
    data["documents"][0]["title"] = "A (corrected title)"
    data["documents"][0]["authors"] = ["Jane Doe"]
    mpath.write_text(yaml.safe_dump(data))
    rep = ingest_mod.ingest(store, Manifest(mpath), emb, settings, use_vision=False)
    assert rep.metadata_updated == ["a"] and not rep.indexed
    d = store.document("a")
    assert d["title"] == "A (corrected title)" and d["metadata"]["authors"] == ["Jane Doe"]
