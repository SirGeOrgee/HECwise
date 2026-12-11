"""Application database for the web app (data/app.sqlite, git-ignored).

Holds what the CLI never needed: user accounts, sessions, preferences, per-user
conversations (the same `Conversation` state the core uses, serialized), the
displayed messages with their execution traces and sources, feedback, runtime
setting overrides and an audit log of administrative actions.

Operational metrics (tokens, costs, latencies, outcomes) stay in data/ragops.sqlite:
the RAGOps dashboard reads that database, extended with user and traffic-source
columns, rather than duplicating it here.

Every conversation/message query takes the owner's user id: isolation between
users is enforced in this layer, not only in the HTTP routes.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from hecwise.web.passwords import hash_password, verify_password

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('student', 'admin')),
    password_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created REAL NOT NULL,
    last_login REAL,
    last_seen REAL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created REAL NOT NULL,
    expires REAL NOT NULL,
    last_seen REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS preferences (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    title_auto INTEGER NOT NULL DEFAULT 1,
    created REAL NOT NULL,
    updated REAL NOT NULL,
    web_enabled INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_conv_user ON conversations(user_id, updated DESC);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL,
    turn_index INTEGER NOT NULL,
    turn_id TEXT,
    user_text TEXT NOT NULL,
    answer TEXT NOT NULL,
    scope TEXT,
    quality_status TEXT,
    status_text TEXT,
    sources TEXT,
    verification TEXT,
    trace TEXT,
    agents TEXT,
    skills TEXT,
    tools TEXT,
    warnings TEXT,
    web_enabled INTEGER,
    cost_usd REAL,
    latency_s REAL,
    feedback TEXT,
    feedback_note TEXT,
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_msg_conv ON messages(conversation_id, turn_index);
CREATE INDEX IF NOT EXISTS ix_msg_user ON messages(user_id, created);
CREATE TABLE IF NOT EXISTS overrides (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated REAL, updated_by TEXT);
CREATE TABLE IF NOT EXISTS audit (
    ts REAL NOT NULL, actor TEXT, action TEXT NOT NULL, target TEXT, detail TEXT
);
"""

SESSION_IDLE_S = 12 * 3600
SESSION_MAX_S = 7 * 24 * 3600


def _now() -> float:
    return time.time()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class AppDB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(messages)")}
        if "attachments" not in cols:   # migration: attachments shown on the user's message
            self.conn.execute("ALTER TABLE messages ADD COLUMN attachments TEXT")
        self.conn.execute("INSERT OR IGNORE INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        self.conn.commit()
        self.lock = threading.RLock()

    # ----------------------------------------------------------------- helpers
    def _one(self, sql: str, params=()) -> dict | None:
        with self.lock:
            row = self.conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def _all(self, sql: str, params=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def _exec(self, sql: str, params=()) -> sqlite3.Cursor:
        with self.lock:
            cur = self.conn.execute(sql, params)
            self.conn.commit()
            return cur

    # ------------------------------------------------------------------- users
    @staticmethod
    def public_user(u: dict | None) -> dict | None:
        if not u:
            return None
        return {k: u[k] for k in ("id", "username", "display_name", "role", "active", "created", "last_login",
                                  "last_seen") if k in u}

    def create_user(self, username: str, password: str, role: str, display_name: str | None = None) -> dict:
        uid = "u_" + secrets.token_hex(6)
        self._exec("INSERT INTO users (id, username, display_name, role, password_hash, active, created) "
                   "VALUES (?,?,?,?,?,1,?)",
                   (uid, username.strip(), (display_name or username).strip(), role, hash_password(password), _now()))
        return self.get_user(uid)

    def get_user(self, uid: str) -> dict | None:
        return self._one("SELECT * FROM users WHERE id = ?", (uid,))

    def get_user_by_username(self, username: str) -> dict | None:
        return self._one("SELECT * FROM users WHERE username = ?", (username.strip(),))

    def list_users(self) -> list[dict]:
        rows = self._all("""SELECT u.*, (SELECT COUNT(*) FROM conversations c WHERE c.user_id = u.id) AS n_conversations,
                                   (SELECT COUNT(*) FROM messages m WHERE m.user_id = u.id) AS n_messages
                            FROM users u ORDER BY u.created""")
        out = []
        for r in rows:
            pu = self.public_user(r)
            pu.update(n_conversations=r["n_conversations"], n_messages=r["n_messages"])
            out.append(pu)
        return out

    def count_admins(self, active_only: bool = True) -> int:
        row = self._one("SELECT COUNT(*) AS n FROM users WHERE role = 'admin'" + (" AND active = 1" if active_only else ""))
        return row["n"] if row else 0

    def update_user(self, uid: str, *, role: str | None = None, active: bool | None = None,
                    display_name: str | None = None) -> dict | None:
        if role is not None:
            self._exec("UPDATE users SET role = ? WHERE id = ?", (role, uid))
        if active is not None:
            self._exec("UPDATE users SET active = ? WHERE id = ?", (int(active), uid))
            if not active:
                self.delete_user_sessions(uid)
        if display_name is not None:
            self._exec("UPDATE users SET display_name = ? WHERE id = ?", (display_name.strip(), uid))
        return self.get_user(uid)

    def set_password(self, uid: str, password: str) -> None:
        self._exec("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), uid))
        self.delete_user_sessions(uid)

    def delete_user(self, uid: str) -> None:
        self._exec("DELETE FROM users WHERE id = ?", (uid,))

    def authenticate(self, username: str, password: str) -> dict | None:
        u = self.get_user_by_username(username)
        if not u:
            verify_password(password, None)  # equalize timing for unknown users
            return None
        if not verify_password(password, u["password_hash"]) or not u["active"]:
            return None
        self._exec("UPDATE users SET last_login = ?, last_seen = ? WHERE id = ?", (_now(), _now(), u["id"]))
        return self.get_user(u["id"])

    # ---------------------------------------------------------------- sessions
    def create_session(self, uid: str) -> str:
        token = secrets.token_urlsafe(32)
        now = _now()
        self._exec("INSERT INTO sessions VALUES (?,?,?,?,?)", (_token_hash(token), uid, now, now + SESSION_MAX_S, now))
        self._exec("DELETE FROM sessions WHERE expires < ? OR last_seen < ?", (now, now - SESSION_IDLE_S))
        return token

    def session_user(self, token: str | None) -> dict | None:
        if not token or len(token) > 200:
            return None
        th = _token_hash(token)
        s = self._one("SELECT * FROM sessions WHERE token_hash = ?", (th,))
        now = _now()
        if not s or s["expires"] < now or s["last_seen"] < now - SESSION_IDLE_S:
            if s:
                self._exec("DELETE FROM sessions WHERE token_hash = ?", (th,))
            return None
        u = self.get_user(s["user_id"])
        if not u or not u["active"]:
            return None
        if now - s["last_seen"] > 60:  # avoid a write per request
            self._exec("UPDATE sessions SET last_seen = ? WHERE token_hash = ?", (now, th))
            self._exec("UPDATE users SET last_seen = ? WHERE id = ?", (now, u["id"]))
        return u

    def delete_session(self, token: str | None) -> None:
        if token:
            self._exec("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))

    def delete_user_sessions(self, uid: str) -> None:
        self._exec("DELETE FROM sessions WHERE user_id = ?", (uid,))

    # ------------------------------------------------------------- preferences
    DEFAULT_PREFS = {"theme": "system", "language": "auto", "show_workflow": False, "onboarded": False,
                     "web_default": False, "attach_notice_ack": False}

    def get_preferences(self, uid: str) -> dict:
        row = self._one("SELECT data FROM preferences WHERE user_id = ?", (uid,))
        prefs = dict(self.DEFAULT_PREFS)
        if row:
            try:
                prefs.update(json.loads(row["data"]))
            except json.JSONDecodeError:
                pass
        return prefs

    def set_preferences(self, uid: str, updates: dict) -> dict:
        prefs = self.get_preferences(uid)
        for k, v in updates.items():
            if k in self.DEFAULT_PREFS:
                prefs[k] = v
        self._exec("INSERT INTO preferences VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET data = excluded.data",
                   (uid, json.dumps(prefs)))
        return prefs

    # ----------------------------------------------------------- conversations
    def create_conversation(self, uid: str, conv_id: str, state: dict, web_enabled: bool) -> dict:
        now = _now()
        self._exec("INSERT INTO conversations VALUES (?,?,?,?,?,?,?,?)",
                   (conv_id, uid, "New conversation", 1, now, now, int(web_enabled), json.dumps(state)))
        return self.get_conversation(conv_id, uid)

    def get_conversation(self, conv_id: str, uid: str) -> dict | None:
        return self._one("SELECT id, user_id, title, title_auto, created, updated, web_enabled FROM conversations "
                         "WHERE id = ? AND user_id = ?", (conv_id, uid))

    def get_state(self, conv_id: str, uid: str) -> dict | None:
        row = self._one("SELECT state FROM conversations WHERE id = ? AND user_id = ?", (conv_id, uid))
        return json.loads(row["state"]) if row else None

    def save_state(self, conv_id: str, uid: str, state: dict, web_enabled: bool) -> None:
        self._exec("UPDATE conversations SET state = ?, web_enabled = ?, updated = ? WHERE id = ? AND user_id = ?",
                   (json.dumps(state), int(web_enabled), _now(), conv_id, uid))

    def list_conversations(self, uid: str, query: str = "", limit: int = 200) -> list[dict]:
        if query:
            like = f"%{query.strip()}%"
            return self._all("""SELECT DISTINCT c.id, c.title, c.created, c.updated, c.web_enabled,
                                       (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS n_messages
                                FROM conversations c LEFT JOIN messages m ON m.conversation_id = c.id
                                WHERE c.user_id = ? AND (c.title LIKE ? OR m.user_text LIKE ? OR m.answer LIKE ?)
                                ORDER BY c.updated DESC LIMIT ?""", (uid, like, like, like, limit))
        return self._all("""SELECT c.id, c.title, c.created, c.updated, c.web_enabled,
                                   (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS n_messages
                            FROM conversations c WHERE c.user_id = ? ORDER BY c.updated DESC LIMIT ?""", (uid, limit))

    def rename_conversation(self, conv_id: str, uid: str, title: str, auto: bool = False) -> bool:
        cur = self._exec("UPDATE conversations SET title = ?, title_auto = ? WHERE id = ? AND user_id = ?",
                         (title.strip()[:120] or "Untitled", int(auto), conv_id, uid))
        return cur.rowcount > 0

    def set_conversation_web(self, conv_id: str, uid: str, enabled: bool) -> None:
        self._exec("UPDATE conversations SET web_enabled = ? WHERE id = ? AND user_id = ?", (int(enabled), conv_id, uid))

    def delete_conversation(self, conv_id: str, uid: str) -> bool:
        cur = self._exec("DELETE FROM conversations WHERE id = ? AND user_id = ?", (conv_id, uid))
        return cur.rowcount > 0

    # ----------------------------------------------------------------- messages
    JSON_FIELDS = ("sources", "verification", "trace", "agents", "skills", "tools", "warnings", "attachments")

    def add_message(self, *, conv_id: str, uid: str, turn_index: int, turn_id: str, user_text: str, answer: str,
                    scope: str, quality_status: str, status_text: str, sources: list, verification: dict,
                    trace: list, agents: list, skills: list, tools: dict, warnings: list, web_enabled: bool,
                    cost_usd: float, latency_s: float, attachments: list | None = None) -> int:
        cur = self._exec(
            """INSERT INTO messages (conversation_id, user_id, turn_index, turn_id, user_text, answer, scope,
               quality_status, status_text, sources, verification, trace, agents, skills, tools, warnings,
               web_enabled, cost_usd, latency_s, created, attachments)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (conv_id, uid, turn_index, turn_id, user_text, answer, scope, quality_status, status_text,
             json.dumps(sources), json.dumps(verification), json.dumps(trace), json.dumps(agents),
             json.dumps(skills), json.dumps(tools), json.dumps(warnings), int(web_enabled), cost_usd, latency_s,
             _now(), json.dumps(attachments or [])))
        self._exec("UPDATE conversations SET updated = ? WHERE id = ?", (_now(), conv_id))
        return cur.lastrowid

    def _decode(self, row: dict) -> dict:
        for f in self.JSON_FIELDS:
            if row.get(f):
                try:
                    row[f] = json.loads(row[f])
                except json.JSONDecodeError:
                    row[f] = None
        return row

    def list_messages(self, conv_id: str, uid: str) -> list[dict]:
        rows = self._all("SELECT * FROM messages WHERE conversation_id = ? AND user_id = ? ORDER BY turn_index, id",
                         (conv_id, uid))
        return [self._decode(r) for r in rows]

    def get_message(self, msg_id: int, uid: str) -> dict | None:
        row = self._one("SELECT * FROM messages WHERE id = ? AND user_id = ?", (msg_id, uid))
        return self._decode(row) if row else None

    def delete_messages_from(self, conv_id: str, uid: str, turn_index: int) -> None:
        self._exec("DELETE FROM messages WHERE conversation_id = ? AND user_id = ? AND turn_index >= ?",
                   (conv_id, uid, turn_index))

    def scrub_attachment(self, conv_id: str, uid: str, att_id: str) -> None:
        """After an attachment is deleted: drop its passages from stored sources, mark it unavailable."""
        for m in self.list_messages(conv_id, uid):
            changed = False
            for src in m.get("sources") or []:
                if src.get("kind") == "attachment" and src.get("doc_id") == att_id:
                    src["passage"], src["unavailable"] = "", True
                    changed = True
            for a in m.get("attachments") or []:
                if a.get("id") == att_id:
                    a["deleted"] = True
                    changed = True
            if changed:
                self._exec("UPDATE messages SET sources = ?, attachments = ? WHERE id = ? AND user_id = ?",
                           (json.dumps(m.get("sources") or []), json.dumps(m.get("attachments") or []), m["id"], uid))

    def set_feedback(self, msg_id: int, uid: str, rating: str | None, note: str = "") -> bool:
        cur = self._exec("UPDATE messages SET feedback = ?, feedback_note = ? WHERE id = ? AND user_id = ?",
                         (rating, note[:1000], msg_id, uid))
        return cur.rowcount > 0

    # ------------------------------------------------------------------ quotas
    def usage_since(self, uid: str, since: float) -> dict:
        row = self._one("SELECT COUNT(*) AS n, COALESCE(SUM(cost_usd), 0) AS cost FROM messages "
                        "WHERE user_id = ? AND created >= ?", (uid, since))
        return {"turns": row["n"], "cost_usd": row["cost"]}

    # --------------------------------------------------------------- overrides
    def get_overrides(self) -> dict:
        return {r["key"]: json.loads(r["value"]) for r in self._all("SELECT key, value FROM overrides")}

    def set_override(self, key: str, value, actor: str) -> None:
        self._exec("INSERT INTO overrides VALUES (?,?,?,?) ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                   "updated = excluded.updated, updated_by = excluded.updated_by",
                   (key, json.dumps(value), _now(), actor))

    # -------------------------------------------------------------------- audit
    def audit(self, actor: str | None, action: str, target: str = "", detail: dict | str = "") -> None:
        if isinstance(detail, dict):
            detail = json.dumps(detail, ensure_ascii=False)
        self._exec("INSERT INTO audit VALUES (?,?,?,?,?)", (_now(), actor, action, target, str(detail)[:1000]))

    def audit_log(self, limit: int = 100) -> list[dict]:
        return self._all("""SELECT a.ts, a.action, a.target, a.detail, u.username AS actor
                            FROM audit a LEFT JOIN users u ON u.id = a.actor ORDER BY a.ts DESC LIMIT ?""", (limit,))

    # ---------------------------------------------------------------- analytics
    def stats(self, since: float | None = None) -> dict:
        since = since or 0
        users = self._one("SELECT COUNT(*) AS n, SUM(role='admin') AS admins, SUM(active) AS active FROM users")
        active = self._one("SELECT COUNT(DISTINCT user_id) AS n FROM messages WHERE created >= ?", (since,))
        conv = self._one("SELECT COUNT(DISTINCT conversation_id) AS n, COUNT(*) AS prompts FROM messages "
                         "WHERE created >= ?", (since,))
        fb = self._all("SELECT feedback, COUNT(*) AS n FROM messages WHERE feedback IS NOT NULL AND created >= ? "
                       "GROUP BY feedback", (since,))
        return {"users": users["n"] or 0, "admins": users["admins"] or 0, "active_accounts": users["active"] or 0,
                "active_users": active["n"] or 0, "conversations": conv["n"] or 0, "prompts": conv["prompts"] or 0,
                "feedback": {r["feedback"]: r["n"] for r in fb}}
