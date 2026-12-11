"""Lightweight concept map inspired by Lilli's knowledge graph, at prototype scale.

Nodes: concepts (manifest topics), documents, skills (methodologies).
Edges: document --covers--> concept (curated manifest topics),
       skill --draws on--> document (skill frontmatter `sources`),
       concept --co-occurs--> concept (shared documents).
Built on the fly from data that already exists; no graph database. Retrieval is
still done by the hybrid search: this map only helps navigate and connect.
"""
from __future__ import annotations

import re
import unicodedata


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def _matches(term: str, text: str) -> bool:
    t, x = _norm(term), _norm(text)
    if t in x or x in t:
        return True
    tw = set(re.findall(r"\w{4,}", t))
    return bool(tw) and tw <= set(re.findall(r"\w{4,}", x))


def explore(term: str, store, skills) -> str:
    docs = store.documents()
    if not term or not term.strip():
        return "Give a concept, e.g. 'hallucination', 'audit', 'literature review'."
    hits = []
    for d in docs:
        topics = d["metadata"].get("topics") or []
        matched = [tp for tp in topics if _matches(term, tp)]
        if matched or _matches(term, d["title"]):
            hits.append((d, matched))
    # co-occurring concepts across matching documents
    related: dict[str, int] = {}
    for d, matched in hits:
        for tp in d["metadata"].get("topics") or []:
            if tp not in matched:
                related[tp] = related.get(tp, 0) + 1
    hit_ids = {d["doc_id"] for d, _ in hits}
    rel_skills = [s for s in skills.skills.values()
                  if hit_ids & set(s.sources) or _matches(term, s.description)]
    if not hits and not rel_skills:
        return (f"No curated concept link for '{term}'. Use search_knowledge_base: the concept may still "
                f"appear in the text of the documents.")
    lines = [f"Concept map for '{term}':", "Documents:"]
    for d, matched in hits:
        lines.append(f"- {d['doc_id']} ({d['collection']}): {d['title']}"
                     + (f" — topics: {', '.join(matched)}" if matched else ""))
    if rel_skills:
        lines.append("Methodologies / skills: " + ", ".join(s.name for s in rel_skills))
    if related:
        top = sorted(related.items(), key=lambda x: -x[1])[:10]
        lines.append("Related concepts: " + ", ".join(t for t, _ in top))
    lines.append("(Curated links from document metadata; search the knowledge base for evidence before citing.)")
    return "\n".join(lines)
