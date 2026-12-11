"""Prompt library, skill cards and knowledge map for the web interface (read-only data)."""
from __future__ import annotations

import yaml

from hecwise.config import CONFIG_DIR

AGENT_ROLE = {"research-evidence": "Research Agent", "evidence-verification": "Independent Verifier"}


def load_prompt_library() -> dict:
    data = yaml.safe_load((CONFIG_DIR / "prompt_library.yaml").read_text(encoding="utf-8")) or {}
    return {"categories": data.get("categories", [])}


def skill_cards(registry, doc_titles: dict[str, str]) -> list[dict]:
    cards = yaml.safe_load((CONFIG_DIR / "skill_cards.yaml").read_text(encoding="utf-8")) or {}
    out = []
    for s in registry.skills.values():
        c = cards.get(s.name, {})
        out.append({"name": s.name, "title": s.title, "description": s.description,
                    "purpose": c.get("purpose", s.description), "use_cases": c.get("use_cases", []),
                    "examples": c.get("examples", []), "methods": c.get("methods", []),
                    "agents": s.agents, "used_by": AGENT_ROLE.get(s.name, "Orchestrator"),
                    "sources": [{"doc_id": d, "title": doc_titles[d]} for d in s.sources if d in doc_titles]})
    return out


def knowledge_map(catalog: list[dict], registry) -> dict:
    """Graph built only from real data: manifest topics of authorized documents and the
    `sources` declared by each skill. Topics shared by at least two documents become nodes."""
    nodes, edges = [], []
    doc_ids = {d["doc_id"] for d in catalog}
    topic_docs: dict[str, set] = {}
    for d in catalog:
        nodes.append({"id": f"doc:{d['doc_id']}", "type": "document", "label": d["title"],
                      "collection": d["collection"], "doc_id": d["doc_id"]})
        for t in d["topics"]:
            topic_docs.setdefault(t.strip().lower(), set()).add(d["doc_id"])
    for topic, ds in sorted(topic_docs.items()):
        if len(ds) < 2:
            continue
        nodes.append({"id": f"topic:{topic}", "type": "concept", "label": topic, "weight": len(ds)})
        edges += [{"source": f"topic:{topic}", "target": f"doc:{d}", "kind": "covers"} for d in sorted(ds)]
    for s in registry.skills.values():
        srcs = [d for d in s.sources if d in doc_ids]
        if not srcs:
            continue
        nodes.append({"id": f"skill:{s.name}", "type": "skill", "label": s.title})
        edges += [{"source": f"skill:{s.name}", "target": f"doc:{d}", "kind": "draws_on"} for d in srcs]
    return {"nodes": nodes, "edges": edges}
