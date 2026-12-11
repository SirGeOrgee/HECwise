"""RAGOps dashboard queries, computed from real recorded executions only.

Sources: data/ragops.sqlite (turns, LLM calls, events, each labelled with the traffic
source: web, cli, eval, test, ingestion) and data/app.sqlite (users, conversations,
feedback). Nothing is estimated or invented: empty data gives empty results.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from hecwise.config import ROOT

RANGES = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400, "all": None}
SOURCES = ("web", "cli", "eval", "test", "ingestion")


def _since(rng: str) -> float:
    secs = RANGES.get(rng)
    return time.time() - secs if secs else 0.0


def _src_clause(sources: list[str] | None, col: str = "source") -> tuple[str, list]:
    if not sources:
        return "", []
    return f" AND {col} IN ({','.join('?' * len(sources))})", list(sources)


def _pct(sorted_vals: list[float], q: float):
    if not sorted_vals:
        return None
    return sorted_vals[min(len(sorted_vals) - 1, int(round(q * (len(sorted_vals) - 1))))]


def dashboard(metrics, appdb, store, rng: str = "7d", sources: list[str] | None = None) -> dict:
    c = metrics.conn
    since = _since(rng)
    sc, sp = _src_clause(sources)
    w = f"WHERE ts >= ?{sc}"
    p = [since] + sp

    t = c.execute(f"""SELECT COUNT(*), COUNT(DISTINCT conversation), AVG(latency_s), SUM(cost_usd),
                      SUM(input_tokens), SUM(output_tokens), SUM(claims_checked), SUM(claims_supported),
                      SUM(claims_corrected), SUM(claims_unresolved), SUM(n_errors > 0), SUM(degraded),
                      SUM(web_enabled), AVG(n_evidence), AVG(n_tool_calls), COUNT(DISTINCT user_id)
                      FROM turns {w}""", p).fetchone()
    lat = sorted(r[0] for r in c.execute(f"SELECT latency_s FROM turns {w} AND latency_s IS NOT NULL", p))
    by_day = {}
    for day, src, n, cost, avg_lat in c.execute(
            f"""SELECT date(ts, 'unixepoch', 'localtime'), COALESCE(source, 'cli'), COUNT(*), SUM(cost_usd),
                AVG(latency_s) FROM turns {w} GROUP BY 1, 2 ORDER BY 1""", p):
        d = by_day.setdefault(day, {"day": day, "turns": {}, "cost": 0.0, "latency": []})
        d["turns"][src] = n
        d["cost"] += cost or 0
        d["latency"].append((avg_lat or 0, n))
    timeline = []
    for d in by_day.values():
        n = sum(x[1] for x in d["latency"])
        timeline.append({"day": d["day"], "turns": d["turns"], "cost": round(d["cost"], 4),
                         "avg_latency": round(sum(a * k for a, k in d["latency"]) / n, 1) if n else None})

    # ---- LLM usage (includes ingestion vision calls and eval judge calls when selected)
    lw = f"WHERE ts >= ?{sc}"
    models = [dict(zip(("model", "agent", "calls", "input_tokens", "output_tokens", "cache_read", "cost_usd",
                        "avg_latency_s", "web_searches"), r))
              for r in c.execute(f"""SELECT model, agent, COUNT(*), SUM(input_tokens + cache_read + cache_write),
                                    SUM(output_tokens), SUM(cache_read), SUM(cost_usd), AVG(latency_s),
                                    SUM(web_searches) FROM llm_calls {lw} GROUP BY model, agent
                                    ORDER BY SUM(cost_usd) DESC""", p)]
    llm_tot = c.execute(f"""SELECT COUNT(*), SUM(cost_usd), SUM(input_tokens + cache_read + cache_write),
                            SUM(output_tokens), SUM(cache_read), SUM(web_searches) FROM llm_calls {lw}""", p).fetchone()
    cost_by_source = dict(c.execute(f"SELECT COALESCE(source,'cli'), SUM(cost_usd) FROM llm_calls {lw} GROUP BY 1",
                                    p).fetchall())

    agents, skills, tools, docs = {}, {}, {}, {}
    for a_json, s_json, t_json, refs in c.execute(f"SELECT agents, skills, tools, evidence_refs FROM turns {w}", p):
        for a in json.loads(a_json or "[]"):
            agents[a] = agents.get(a, 0) + 1
        for s in json.loads(s_json or "[]"):
            skills[s] = skills.get(s, 0) + 1
        for k, v in json.loads(t_json or "{}").items():
            tools[k] = tools.get(k, 0) + v
        for ref in json.loads(refs or "[]"):
            d = ref.split(" p.")[0]
            if not d.startswith("web:") and d != "calc":
                docs[d] = docs.get(d, 0) + 1
    scopes = dict(c.execute(f"SELECT scope, COUNT(*) FROM turns {w} GROUP BY scope", p).fetchall())
    quality = dict(c.execute(f"SELECT quality_status, COUNT(*) FROM turns {w} GROUP BY quality_status", p).fetchall())
    events = dict(c.execute(f"SELECT kind, COUNT(*) FROM events {w} GROUP BY kind", p).fetchall())
    interventions = {}
    for (detail,) in c.execute(f"SELECT detail FROM events {w} AND kind = 'human_intervention'", p):
        try:
            k = json.loads(detail).get("kind", "?")
        except (json.JSONDecodeError, AttributeError):
            k = "?"
        interventions[k] = interventions.get(k, 0) + 1
    errors_by_where = {}
    for (detail,) in c.execute(f"SELECT detail FROM events {w} AND kind = 'error'", p):
        try:
            where = json.loads(detail).get("where", "?")
        except (json.JSONDecodeError, AttributeError):
            where = "?"
        errors_by_where[where] = errors_by_where.get(where, 0) + 1

    att = {"uploaded": 0, "rejected": events.get("attachment_rejected", 0), "deleted": events.get("attachment_deleted", 0),
           "by_kind": {}, "pages": 0, "images": 0, "avg_processing_ms": None, "turns_with_attachments": 0,
           "restricted_blocked": 0}
    proc = []
    for kind, detail in c.execute(f"SELECT kind, detail FROM events {w} AND kind IN "
                                  "('attachment_uploaded', 'attachment_rejected', 'attachments_in_turn')", p):
        try:
            d = json.loads(detail)
        except (json.JSONDecodeError, TypeError):
            continue
        if kind == "attachment_uploaded":
            att["uploaded"] += 1
            att["by_kind"][d.get("kind", "?")] = att["by_kind"].get(d.get("kind", "?"), 0) + 1
            att["pages"] += d.get("pages") or 0
            att["images"] += d.get("images") or 0
            proc.append(d.get("processing_ms") or 0)
        elif kind == "attachment_rejected" and "restricted" in (d.get("reason") or ""):
            att["restricted_blocked"] += 1
        elif kind == "attachments_in_turn":
            att["turns_with_attachments"] += 1
    att["avg_processing_ms"] = round(sum(proc) / len(proc)) if proc else None

    turns = t[0] or 0
    app = appdb.stats(since)
    out = {
        "range": rng, "sources": sources or list(SOURCES), "generated": time.time(),
        "usage": {"registered_users": app["users"], "admins": app["admins"],
                  "active_users_web": app["active_users"], "web_conversations": app["conversations"],
                  "web_prompts": app["prompts"],
                  "prompts_per_active_user": round(app["prompts"] / app["active_users"], 1) if app["active_users"] else None,
                  "turns": turns, "conversations": t[1] or 0, "distinct_users_in_turns": t[15] or 0,
                  "feedback": app["feedback"]},
        "performance": {"avg_latency_s": t[2], "p50_latency_s": _pct(lat, 0.5), "p95_latency_s": _pct(lat, 0.95),
                        "error_turns": t[10] or 0, "error_rate": (t[10] or 0) / turns if turns else None,
                        "errors_by_where": errors_by_where, "degraded_turns": t[11] or 0},
        "cost": {"turn_cost_usd": t[3] or 0.0, "llm_cost_usd": llm_tot[1] or 0.0, "llm_calls": llm_tot[0] or 0,
                 "input_tokens": llm_tot[2] or 0, "output_tokens": llm_tot[3] or 0, "cache_read_tokens": llm_tot[4] or 0,
                 "web_searches": llm_tot[5] or 0, "by_source": cost_by_source,
                 "avg_cost_per_turn": (t[3] or 0) / turns if turns else None},
        "models": models, "agents": agents, "skills": skills, "tools": tools,
        "retrieval": {"search_calls": tools.get("search_knowledge_base", 0),
                      "page_reads": tools.get("read_document_pages", 0),
                      "avg_cited_sources_per_turn": t[13], "avg_tool_calls_per_turn": t[14],
                      "top_documents": dict(sorted(docs.items(), key=lambda x: -x[1])[:12]),
                      "degraded_turns": t[11] or 0},
        "verification": {"claims_checked": t[6] or 0, "claims_supported": t[7] or 0, "claims_corrected": t[8] or 0,
                         "claims_unresolved": t[9] or 0, "quality": quality,
                         "invalid_citations_removed": events.get("invalid_citations_removed", 0),
                         "answers_revised": events.get("answer_revised", 0),
                         "verification_failures": events.get("verification_failed", 0)},
        "scope": {"distribution": scopes,
                  "refusals": scopes.get("out_of_scope", 0) + scopes.get("unauthorized", 0),
                  "clarifications": scopes.get("needs_clarification", 0),
                  "access_denied": events.get("access_denied", 0),
                  "restricted_references": events.get("restricted_reference", 0)},
        "web": {"turns_with_web_on": t[12] or 0, "web_research_runs": events.get("web_research", 0),
                "outbound_blocked": events.get("outbound_blocked", 0), "web_blocked": events.get("web_blocked", 0),
                "searches": llm_tot[5] or 0},
        "reliability": {"model_fallbacks": events.get("model_fallback", 0),
                        "iteration_limits": events.get("iteration_limit", 0),
                        "injection_warnings": events.get("injection_warning", 0),
                        "cancelled_turns": events.get("turn_cancelled", 0),
                        "regenerations": interventions.get("regenerate", 0), "edits": interventions.get("edit", 0),
                        "interventions": interventions},
        "attachments": {**att, "attachment_reads": tools.get("read_attachment", 0)},
        "timeline": timeline,
        "kb": store.stats(),
    }
    return out


def recent_turns(metrics, appdb, rng: str = "7d", sources: list[str] | None = None, limit: int = 60) -> list[dict]:
    sc, sp = _src_clause(sources)
    rows = metrics.conn.execute(
        f"""SELECT turn_id, ts, conversation, user_id, source, scope, quality_status, latency_s, cost_usd,
                   n_tool_calls, n_evidence, agents, skills, claims_checked, claims_unresolved, web_enabled, n_errors,
                   query_len FROM turns WHERE ts >= ?{sc} ORDER BY ts DESC LIMIT ?""",
        [_since(rng)] + sp + [limit]).fetchall()
    names = {u["id"]: u["username"] for u in appdb.list_users()}
    out = []
    for r in rows:
        out.append({"turn_id": r[0], "ts": r[1], "conversation": r[2], "user": names.get(r[3]) if r[3] else None,
                    "source": r[4] or "cli", "scope": r[5], "quality_status": r[6], "latency_s": r[7],
                    "cost_usd": r[8], "tool_calls": r[9], "sources": r[10], "agents": json.loads(r[11] or "[]"),
                    "skills": json.loads(r[12] or "[]"), "claims_checked": r[13], "claims_unresolved": r[14],
                    "web": bool(r[15]), "errors": r[16], "query_chars": r[17]})
    return out


def turn_detail(metrics, turn_id: str) -> dict:
    c = metrics.conn
    calls = [dict(zip(("ts", "agent", "model", "input_tokens", "output_tokens", "cache_read", "cache_write",
                       "web_searches", "latency_s", "cost_usd", "stop_reason", "served_by"), r))
             for r in c.execute("""SELECT ts, agent, model, input_tokens, output_tokens, cache_read, cache_write,
                                   web_searches, latency_s, cost_usd, stop_reason, served_by FROM llm_calls
                                   WHERE turn_id = ? ORDER BY ts""", (turn_id,))]
    events = [{"ts": r[0], "kind": r[1], "detail": r[2]} for r in
              c.execute("SELECT ts, kind, detail FROM events WHERE turn_id = ? ORDER BY ts", (turn_id,))]
    row = c.execute("SELECT verification, tools, evidence_refs FROM turns WHERE turn_id = ?", (turn_id,)).fetchone()
    return {"llm_calls": calls, "events": events,
            "verification": json.loads(row[0]) if row and row[0] else None,
            "tools": json.loads(row[1]) if row and row[1] else None,
            "evidence_refs": json.loads(row[2]) if row and row[2] else None}


def recent_events(metrics, kinds: list[str] | None = None, limit: int = 80) -> list[dict]:
    if kinds:
        q = f"SELECT ts, kind, detail, source FROM events WHERE kind IN ({','.join('?' * len(kinds))}) ORDER BY ts DESC LIMIT ?"
        rows = metrics.conn.execute(q, kinds + [limit]).fetchall()
    else:
        rows = metrics.conn.execute("SELECT ts, kind, detail, source FROM events ORDER BY ts DESC LIMIT ?",
                                    (limit,)).fetchall()
    return [{"ts": r[0], "kind": r[1], "detail": r[2], "source": r[3]} for r in rows]


def user_stats(metrics, appdb, user_id: str) -> dict:
    c = metrics.conn
    t = c.execute("""SELECT COUNT(*), COUNT(DISTINCT conversation), AVG(latency_s), SUM(cost_usd),
                     SUM(claims_checked), SUM(claims_supported), SUM(claims_corrected), SUM(claims_unresolved)
                     FROM turns WHERE user_id = ?""", (user_id,)).fetchone()
    quality = dict(c.execute("SELECT quality_status, COUNT(*) FROM turns WHERE user_id = ? GROUP BY 1",
                             (user_id,)).fetchall())
    skills, docs = {}, {}
    for s_json, refs in c.execute("SELECT skills, evidence_refs FROM turns WHERE user_id = ?", (user_id,)):
        for s in json.loads(s_json or "[]"):
            skills[s] = skills.get(s, 0) + 1
        for ref in json.loads(refs or "[]"):
            d = ref.split(" p.")[0]
            if not d.startswith("web:") and d != "calc":
                docs[d] = docs.get(d, 0) + 1
    fb = appdb._all("SELECT feedback, COUNT(*) AS n FROM messages WHERE user_id = ? AND feedback IS NOT NULL "
                    "GROUP BY feedback", (user_id,))
    return {"turns": t[0] or 0, "conversations": t[1] or 0, "avg_latency_s": t[2], "cost_usd": t[3] or 0.0,
            "claims_checked": t[4] or 0, "claims_supported": t[5] or 0, "claims_corrected": t[6] or 0,
            "claims_unresolved": t[7] or 0, "quality": quality, "skills": skills,
            "top_documents": dict(sorted(docs.items(), key=lambda x: -x[1])[:8]),
            "feedback": {r["feedback"]: r["n"] for r in fb}}


def evaluation_runs() -> list[dict]:
    """Evaluation summaries on disk (eval/results/<run>/summary.json): LLM-judged, real API runs."""
    base = ROOT / "eval" / "results"
    out = []
    if not base.exists():
        return out
    for d in sorted(base.iterdir(), reverse=True):
        f = d / "summary.json"
        if not f.exists():
            continue
        try:
            s = json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        n_items = 0
        res = d / "results.jsonl"
        human = False
        if res.exists():
            ids = set()
            for line in res.read_text(encoding="utf-8").splitlines():
                try:
                    ids.add(json.loads(line)["id"])
                except (json.JSONDecodeError, KeyError):
                    pass
            n_items = len(ids)
        csv = d / "results_for_manual_review.csv"
        if csv.exists():
            human = _csv_has_human_review(csv)
        out.append({"run": d.name, "items": n_items, "by_system": s.get("by_system", {}),
                    "by_category": s.get("by_category", {}), "total_cost_usd": s.get("total_cost_usd"),
                    "judge": "LLM (Claude Sonnet 5.5)", "human_validated": human})
    return out


def _csv_has_human_review(path: Path) -> bool:
    import csv

    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
    except (OSError, csv.Error):
        return False
    cols = [c for c in (rows[0].keys() if rows else []) if c.startswith("human_")]
    return any((r.get(c) or "").strip() for r in rows for c in cols)
