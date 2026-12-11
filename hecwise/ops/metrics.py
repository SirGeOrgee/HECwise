"""RAGOps: operational logging and metrics from real executions only.

Stored locally in data/ragops.sqlite (git-ignored). By default no question text and
no document content is stored: only lengths, hashes, ids, page references, counts,
model usage, costs, latencies and outcomes.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path

from hecwise.ops import trace

SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_calls (
    ts REAL, turn_id TEXT, conversation TEXT, agent TEXT, model TEXT,
    input_tokens INTEGER, output_tokens INTEGER, cache_read INTEGER, cache_write INTEGER,
    web_searches INTEGER, latency_s REAL, cost_usd REAL, stop_reason TEXT, served_by TEXT
);
CREATE TABLE IF NOT EXISTS turns (
    turn_id TEXT PRIMARY KEY, ts REAL, conversation TEXT, query_len INTEGER, query_hash TEXT,
    query_text TEXT, scope TEXT, agents TEXT, skills TEXT, tools TEXT, n_tool_calls INTEGER,
    evidence_refs TEXT, n_evidence INTEGER, verification TEXT, claims_checked INTEGER,
    claims_supported INTEGER, claims_corrected INTEGER, claims_unresolved INTEGER,
    quality_status TEXT, latency_s REAL, cost_usd REAL, input_tokens INTEGER, output_tokens INTEGER,
    web_enabled INTEGER, n_errors INTEGER, degraded INTEGER
);
CREATE TABLE IF NOT EXISTS events (
    ts REAL, turn_id TEXT, conversation TEXT, kind TEXT, detail TEXT
);
"""

# Columns added after the first release (web application). Applied in place, idempotently.
MIGRATIONS = {
    "turns": {"user_id": "TEXT", "source": "TEXT"},
    "llm_calls": {"user_id": "TEXT", "source": "TEXT"},
    "events": {"user_id": "TEXT", "source": "TEXT"},
}
SOURCES = ("web", "cli", "eval", "test", "ingestion")


def text_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


class Metrics:
    def __init__(self, path: Path, pricing: dict | None = None, log_user_text: bool = False):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.pricing = pricing or {}
        self.log_user_text = log_user_text
        self._lock = threading.Lock()

    def _migrate(self) -> None:
        added = False
        for table, cols in MIGRATIONS.items():
            have = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            for col, typ in cols.items():
                if col not in have:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
                    added = True
        self.conn.commit()
        if added:
            self._backfill_sources()

    def _backfill_sources(self) -> None:
        """Label rows recorded before the `source` column existed, from real evidence only:
        ingestion turn ids, and the time windows of the evaluation runs on disk
        (eval/results/<start>/ ... summary.json written at the end). Everything else was
        interactive CLI use or developer tests and is labelled 'cli'."""
        from hecwise.config import ROOT

        windows = []
        results = ROOT / "eval" / "results"
        if results.exists():
            for d in results.iterdir():
                summary = d / "summary.json"
                try:
                    start = time.mktime(time.strptime(d.name, "%Y%m%d-%H%M%S"))
                except ValueError:
                    continue
                if summary.exists():
                    windows.append((start - 5, summary.stat().st_mtime + 5))
        for table in ("turns", "llm_calls", "events"):
            self.conn.execute(f"UPDATE {table} SET source='ingestion' WHERE source IS NULL AND turn_id LIKE 'ingest-%'")
            for lo, hi in windows:
                self.conn.execute(f"UPDATE {table} SET source='eval' WHERE source IS NULL AND ts BETWEEN ? AND ?",
                                  (lo, hi))
            self.conn.execute(f"UPDATE {table} SET source='cli' WHERE source IS NULL")
        self.conn.commit()

    # ------------------------------------------------------------- turn scope
    # The scope (turn id, accounting, user, traffic source) is per execution context,
    # so concurrent turns in the web server never mix their numbers.
    @property
    def turn_id(self) -> str | None:
        s = trace.current()
        return s.turn_id if s else None

    @property
    def conversation(self) -> str | None:
        s = trace.current()
        return s.conversation if s else None

    @staticmethod
    def _scope():
        return trace.ensure()

    def begin_turn(self, turn_id: str, conversation: str) -> None:
        self._scope().start(turn_id, conversation)

    def turn_totals(self) -> dict:
        return dict(self._scope().acc)

    # ----------------------------------------------------------------- record
    def estimate_cost(self, model: str, input_tokens: int, output_tokens: int, cache_read: int = 0,
                      cache_write: int = 0, web_searches: int = 0) -> float:
        p = self.pricing.get(model)
        if not p:
            return 0.0
        cost = (input_tokens * p.get("input", 0) + output_tokens * p.get("output", 0)
                + cache_read * p.get("cache_read", 0) + cache_write * p.get("cache_write", 0)) / 1e6
        cost += web_searches * self.pricing.get("web_search_per_1000", 0) / 1000
        return cost

    def record_llm_call(self, *, model: str, agent: str, input_tokens: int, output_tokens: int,
                        cache_read: int = 0, cache_write: int = 0, web_searches: int = 0,
                        latency_s: float = 0.0, cost_usd: float | None = None, stop_reason: str = "",
                        served_by: str = "") -> float:
        if cost_usd is None:
            cost_usd = self.estimate_cost(model, input_tokens, output_tokens, cache_read, cache_write, web_searches)
        sc = self._scope()
        with self._lock:
            self.conn.execute("INSERT INTO llm_calls (ts, turn_id, conversation, agent, model, input_tokens, "
                              "output_tokens, cache_read, cache_write, web_searches, latency_s, cost_usd, "
                              "stop_reason, served_by, user_id, source) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                              (time.time(), sc.turn_id, sc.conversation, agent, model, input_tokens,
                               output_tokens, cache_read, cache_write, web_searches, latency_s, cost_usd,
                               stop_reason, served_by or model, sc.user_id, sc.source))
            self.conn.commit()
            a = sc.acc
            a["cost"] += cost_usd
            a["in"] += input_tokens + cache_read + cache_write
            a["out"] += output_tokens
            a["calls"] += 1
        return cost_usd

    def event(self, kind: str, detail: dict | str = "") -> None:
        if isinstance(detail, dict):
            detail = json.dumps(detail, ensure_ascii=False)
        sc = self._scope()
        with self._lock:
            self.conn.execute("INSERT INTO events (ts, turn_id, conversation, kind, detail, user_id, source) "
                              "VALUES (?,?,?,?,?,?,?)",
                              (time.time(), sc.turn_id, sc.conversation, kind, str(detail)[:2000], sc.user_id,
                               sc.source))
            self.conn.commit()

    def record_error(self, where: str, detail: str) -> None:
        self._scope().acc["errors"] += 1
        self.event("error", {"where": where, "detail": detail[:500]})

    def record_turn(self, *, turn_id: str, conversation: str, query: str, scope: str, agents: list[str],
                    skills: list[str], tools: dict, evidence_refs: list[str], verification: dict,
                    quality_status: str, latency_s: float, web_enabled: bool, degraded: bool) -> None:
        sc = self._scope()
        a = sc.acc
        with self._lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO turns (turn_id, ts, conversation, query_len, query_hash, query_text, scope, "
                "agents, skills, tools, n_tool_calls, evidence_refs, n_evidence, verification, claims_checked, "
                "claims_supported, claims_corrected, claims_unresolved, quality_status, latency_s, cost_usd, "
                "input_tokens, output_tokens, web_enabled, n_errors, degraded, user_id, source) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (turn_id, time.time(), conversation, len(query or ""), text_hash(query),
                 query if self.log_user_text else None, scope, json.dumps(agents), json.dumps(skills),
                 json.dumps(tools), sum(tools.values()), json.dumps(evidence_refs[:60]), len(evidence_refs),
                 json.dumps(verification), verification.get("checked", 0), verification.get("supported", 0),
                 verification.get("corrected", 0), verification.get("unresolved", 0), quality_status, latency_s,
                 a["cost"], a["in"], a["out"], int(web_enabled), a["errors"], int(degraded), sc.user_id, sc.source))
            self.conn.commit()

    # ---------------------------------------------------------------- reports
    def summary(self, since_ts: float | None = None) -> dict:
        c = self.conn
        where, params = ("WHERE ts >= ?", [since_ts]) if since_ts else ("", [])
        t = c.execute(f"""SELECT COUNT(*), COUNT(DISTINCT conversation), AVG(latency_s), SUM(cost_usd),
                          SUM(input_tokens), SUM(output_tokens), SUM(claims_checked), SUM(claims_supported),
                          SUM(claims_corrected), SUM(claims_unresolved), SUM(n_errors), SUM(degraded)
                          FROM turns {where}""", params).fetchone()
        lat = [r[0] for r in c.execute(f"SELECT latency_s FROM turns {where} ORDER BY latency_s", params)]
        p95 = lat[int(0.95 * (len(lat) - 1))] if lat else None
        scopes = dict(c.execute(f"SELECT scope, COUNT(*) FROM turns {where} GROUP BY scope", params).fetchall())
        quality = dict(c.execute(f"SELECT quality_status, COUNT(*) FROM turns {where} GROUP BY quality_status",
                                 params).fetchall())
        models = c.execute(f"""SELECT model, agent, COUNT(*), SUM(input_tokens+cache_read+cache_write),
                               SUM(output_tokens), SUM(cache_read), SUM(cost_usd), AVG(latency_s), SUM(web_searches)
                               FROM llm_calls {where} GROUP BY model, agent ORDER BY SUM(cost_usd) DESC""",
                           params).fetchall()
        agents, skills, tools, docs = {}, {}, {}, {}
        for row in c.execute(f"SELECT agents, skills, tools, evidence_refs FROM turns {where}", params):
            for a in json.loads(row[0] or "[]"):
                agents[a] = agents.get(a, 0) + 1
            for s in json.loads(row[1] or "[]"):
                skills[s] = skills.get(s, 0) + 1
            for k, v in json.loads(row[2] or "{}").items():
                tools[k] = tools.get(k, 0) + v
            for ref in json.loads(row[3] or "[]"):
                d = ref.split(" p.")[0]
                docs[d] = docs.get(d, 0) + 1
        ev = dict(c.execute(f"SELECT kind, COUNT(*) FROM events {where} GROUP BY kind", params).fetchall())
        return {
            "turns": t[0] or 0, "conversations": t[1] or 0, "avg_latency_s": t[2], "p95_latency_s": p95,
            "est_cost_usd": t[3] or 0.0, "input_tokens": t[4] or 0, "output_tokens": t[5] or 0,
            "claims_checked": t[6] or 0, "claims_supported": t[7] or 0, "claims_corrected": t[8] or 0,
            "claims_unresolved": t[9] or 0, "errors": t[10] or 0, "degraded_turns": t[11] or 0,
            "scopes": scopes, "quality": quality, "agents": agents, "skills": skills, "tools": tools,
            "documents": dict(sorted(docs.items(), key=lambda x: -x[1])[:12]), "events": ev,
            "models": [dict(zip(["model", "agent", "calls", "input_tokens", "output_tokens", "cache_read",
                                 "cost_usd", "avg_latency_s", "web_searches"], m)) for m in models],
        }

    def recent_events(self, kind: str | None = None, limit: int = 20) -> list[tuple]:
        if kind:
            return self.conn.execute("SELECT ts, kind, detail FROM events WHERE kind = ? ORDER BY ts DESC LIMIT ?",
                                     (kind, limit)).fetchall()
        return self.conn.execute("SELECT ts, kind, detail FROM events ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
