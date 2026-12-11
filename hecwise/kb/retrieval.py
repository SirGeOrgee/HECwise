"""Hybrid retrieval: dense (cosine over embeddings) + sparse (SQLite FTS5 BM25),
fused with Reciprocal Rank Fusion, filtered by metadata, diversified by document.

Multi-query: the caller may pass several phrasings (e.g. FR and EN); every
(query x retriever) ranking contributes to the fusion. If the embedding service is
unavailable, retrieval degrades to BM25-only and says so.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

import numpy as np

from hecwise.kb.embeddings import EmbeddingError

log = logging.getLogger(__name__)

STOPWORDS = set("""
a an and are as at be by for from has have how in is it its of on or that the this to was were what when where which who why
will with do does did can could should would about into than then there these those their them they we you your our not no
le la les un une des du de et en est sont pour par sur dans que qui quoi quel quelle quels quelles avec au aux ce ces cet cette
il elle ils elles nous vous leur leurs pas plus ou comment pourquoi selon
""".split())


@dataclass
class Passage:
    chunk_id: str
    doc_id: str
    page: int
    section: str
    text: str
    score: float
    derived: bool = False
    signals: dict = field(default_factory=dict)


def fts_query(q: str) -> str | None:
    terms = [t for t in re.findall(r"[\wÀ-ÿ'-]+", q.lower()) if len(t) > 1 and t not in STOPWORDS]
    terms = [t.replace('"', "").strip("'-") for t in terms]
    terms = [t for t in terms if t]
    if not terms:
        return None
    # OR of quoted terms (prefix match for longer words helps FR/EN morphology)
    parts = [f'"{t}"*' if len(t) >= 5 else f'"{t}"' for t in dict.fromkeys(terms)]
    return " OR ".join(parts[:24])


class HybridRetriever:
    def __init__(self, store, embedder, settings, metrics=None):
        self.store = store
        self.embedder = embedder
        self.cfg = settings.retrieval
        self.metrics = metrics
        self.last_degraded = False

    def _allowed_docs(self, collection: str | None, doc_ids: list[str] | None) -> list[str] | None:
        if not collection and not doc_ids:
            return None
        docs = self.store.documents()
        allowed = [d["doc_id"] for d in docs
                   if (not collection or d["collection"] == collection) and (not doc_ids or d["doc_id"] in doc_ids)]
        return allowed

    def search(self, queries: list[str], top_k: int | None = None, collection: str | None = None,
               doc_ids: list[str] | None = None, pages: tuple[int, int] | None = None,
               max_per_document: int | None = None) -> list[Passage]:
        queries = [q.strip() for q in queries if q and q.strip()][:4]
        if not queries:
            return []
        top_k = top_k or self.cfg.get("top_k", 8)
        n_cand = self.cfg.get("candidates", 40)
        rrf_k = self.cfg.get("rrf_k", 60)
        per_doc = max_per_document or self.cfg.get("max_per_document", 3)
        allowed = self._allowed_docs(collection, doc_ids)
        if allowed is not None and not allowed:
            return []
        allowed_set = set(allowed) if allowed is not None else None

        fused: dict[str, float] = {}
        signals: dict[str, dict] = {}

        def add(rank_list, kind):
            for rank, (cid, raw) in enumerate(rank_list):
                fused[cid] = fused.get(cid, 0.0) + 1.0 / (rrf_k + rank + 1)
                s = signals.setdefault(cid, {})
                s[kind] = max(s.get(kind, -1e9), raw) if kind == "semantic" else min(s.get(kind, 1e9), raw)

        # ---- dense
        self.last_degraded = False
        mat, ids = self.store.matrix()
        if len(ids):
            try:
                qv = self.embedder.embed(queries, purpose="query")
                sims = qv @ mat.T  # (nq, nchunks)
                min_s = self.cfg.get("min_semantic_score", 0.2)
                for row in sims:
                    order = np.argsort(-row)
                    ranked = []
                    for j in order:
                        cid = ids[j]
                        if row[j] < min_s:
                            break
                        if allowed_set is not None and cid.split(":p")[0] not in allowed_set:
                            continue
                        ranked.append((cid, float(row[j])))
                        if len(ranked) >= n_cand:
                            break
                    add(ranked, "semantic")
            except EmbeddingError as exc:
                log.warning("semantic search unavailable, BM25 only: %s", exc)
                self.last_degraded = True
        # ---- sparse
        for q in queries:
            expr = fts_query(q)
            if expr:
                add(self.store.bm25(expr, n_cand, allowed), "bm25")

        if not fused:
            return []
        ranked_ids = sorted(fused, key=lambda c: -fused[c])
        rows = self.store.chunks_by_ids(ranked_ids[: n_cand * 2])
        out: list[Passage] = []
        per_doc_count: dict[str, int] = {}
        for cid in ranked_ids:
            r = rows.get(cid)
            if not r:
                continue
            if pages and not (pages[0] <= r["page"] <= pages[1]):
                continue
            if per_doc_count.get(r["doc_id"], 0) >= per_doc:
                continue
            per_doc_count[r["doc_id"]] = per_doc_count.get(r["doc_id"], 0) + 1
            out.append(Passage(cid, r["doc_id"], r["page"], r["section"] or "", r["text"], fused[cid],
                               bool(r["derived"]), signals.get(cid, {})))
            if len(out) >= top_k:
                break
        return out
