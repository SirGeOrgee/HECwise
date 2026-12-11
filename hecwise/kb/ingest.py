"""Incremental, policy-gated ingestion.

For each manifest entry:
  * not eligible  -> never opened; purged from the index if it was there before
  * eligible      -> sha256 compared with the index: unchanged files are skipped,
                     changed files are re-parsed and re-embedded
  * same content under two ids/paths -> second copy skipped (duplicate prevention)
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field

from hecwise.kb.chunking import chunk_pages
from hecwise.kb.parsing import IMAGE_ONLY_THRESHOLD, describe_visual_page, parse_pdf
from hecwise.security.policy import Manifest, evaluate

log = logging.getLogger(__name__)


@dataclass
class IngestReport:
    indexed: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)   # (id, reason)
    purged: list[str] = field(default_factory=list)
    duplicates: list[tuple[str, str]] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)
    unregistered: list[str] = field(default_factory=list)
    vision_pages: list[str] = field(default_factory=list)
    metadata_updated: list[str] = field(default_factory=list)


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def embedding_text(title: str, section: str, page: int, text: str) -> str:
    head = f"{title}" + (f" — {section}" if section else "") + f" (p. {page})"
    return f"{head}\n{text}"


def _metadata(doc, content_hash) -> dict:
    return {"authors": doc.authors, "year": doc.year, "venue": doc.venue, "doc_type": doc.doc_type,
            "language": doc.language, "topics": doc.topics, "access": doc.access,
            "external_ai_processing": doc.external_ai_processing, "license_note": doc.license_note,
            "citation": doc.citation_label(), "content_hash": content_hash}


def ingest(store, manifest: Manifest, embedder, settings, llm=None, use_vision: bool = True,
           force: bool = False, progress=None) -> IngestReport:
    rep = IngestReport(unregistered=[str(p) for p in manifest.scan_unregistered()])
    indexed = {d["doc_id"]: d for d in store.documents()}
    seen_hashes: dict[str, str] = {}
    seen_content: dict[str, str] = {}
    rcfg = settings.retrieval

    for doc in manifest.documents.values():
        decision = evaluate(doc)
        if not decision.eligible:
            rep.skipped.append((doc.id, decision.reason))
            if doc.id in indexed:  # access revoked -> remove from the operational index
                store.delete_document(doc.id)
                rep.purged.append(doc.id)
            continue
        path = doc.abs_path
        if not path.exists():
            rep.errors.append((doc.id, "file not found"))
            continue
        digest = sha256_file(path)
        if digest in seen_hashes:
            rep.duplicates.append((doc.id, seen_hashes[digest]))
            continue
        seen_hashes[digest] = doc.id
        prev = indexed.get(doc.id)
        if prev and not force and prev["sha256"] == digest and prev["embed_model"] == embedder.model:
            rep.unchanged.append(doc.id)
            if prev["metadata"].get("content_hash"):
                seen_content[prev["metadata"]["content_hash"]] = doc.id
            meta = _metadata(doc, prev["metadata"].get("content_hash"))
            if meta != prev["metadata"] or doc.title != prev["title"] or doc.collection != prev["collection"]:
                store.update_metadata(doc.id, doc.title, doc.collection, meta)
                rep.metadata_updated.append(doc.id)
            continue
        if progress:
            progress(f"parsing {doc.id}")
        try:
            pages = parse_pdf(path)
            content_hash = hashlib.sha256(" ".join(" ".join(p.text.split()) for p in pages).encode()).hexdigest()
            dup_of = seen_content.get(content_hash) or next(
                (d_id for d_id, d in indexed.items()
                 if d_id != doc.id and d["metadata"].get("content_hash") == content_hash
                 and store.document(d_id) is not None), None)
            if dup_of:
                rep.duplicates.append((doc.id, dup_of))
                continue
            seen_content[content_hash] = doc.id
            if use_vision and llm is not None:
                for p in pages:
                    if len(p.text) < IMAGE_ONLY_THRESHOLD:
                        desc = describe_visual_page(llm, settings.models.get("utility"), path, p.number)
                        if desc:
                            p.text = ("[Model-generated description of a visual page, not verbatim document text]\n"
                                      + desc)
                            p.derived = True
                            rep.vision_pages.append(f"{doc.id} p.{p.number}")
            chunks = chunk_pages(doc.id, pages, rcfg.get("chunk_target_tokens", 380),
                                 rcfg.get("chunk_overlap_tokens", 60))
            if progress:
                progress(f"embedding {doc.id} ({len(chunks)} chunks)")
            vectors = embedder.embed([embedding_text(doc.title, c.section, c.page, c.text) for c in chunks],
                                     purpose="document") if chunks else None
            meta = _metadata(doc, content_hash)
            store.upsert_document(doc_id=doc.id, path=doc.path, sha256=digest, title=doc.title,
                                  collection=doc.collection, metadata=meta, pages=pages, chunks=chunks,
                                  embeddings=vectors, embed_model=embedder.model)
            rep.indexed.append(doc.id)
        except Exception as exc:
            log.exception("ingestion failed for %s", doc.id)
            rep.errors.append((doc.id, f"{type(exc).__name__}: {exc}"))

    # documents in the index that are no longer in the manifest at all
    for doc_id in indexed:
        if manifest.get(doc_id) is None:
            store.delete_document(doc_id)
            rep.purged.append(doc_id)
    return rep
