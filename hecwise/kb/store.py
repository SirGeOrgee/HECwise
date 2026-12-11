"""Persistent knowledge store: SQLite (documents, pages, chunks), FTS5 for BM25
keyword search, and float32 embedding vectors stored as BLOBs.

At prototype scale (thousands of chunks) an in-memory NumPy matrix gives exact
cosine search in milliseconds, so no separate vector database is needed.
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    title TEXT NOT NULL,
    collection TEXT NOT NULL,
    metadata TEXT NOT NULL,
    page_count INTEGER NOT NULL,
    chunk_count INTEGER NOT NULL,
    embed_model TEXT,
    indexed_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS pages (
    doc_id TEXT NOT NULL,
    page INTEGER NOT NULL,
    text TEXT NOT NULL,
    derived INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (doc_id, page)
);
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    page INTEGER NOT NULL,
    ordinal INTEGER NOT NULL,
    section TEXT,
    text TEXT NOT NULL,
    derived INTEGER NOT NULL DEFAULT 0,
    embedding BLOB
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id, page);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED, doc_id UNINDEXED, title, section, text,
    tokenize = 'unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


class KnowledgeStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self._matrix: np.ndarray | None = None
        self._matrix_ids: list[str] = []
        self._matrix_version = None

    # ----------------------------------------------------------------- writes
    def delete_document(self, doc_id: str) -> None:
        c = self.conn
        c.execute("DELETE FROM chunks_fts WHERE doc_id = ?", (doc_id,))
        c.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
        c.execute("DELETE FROM pages WHERE doc_id = ?", (doc_id,))
        c.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
        c.commit()
        self._bump()

    def upsert_document(self, *, doc_id, path, sha256, title, collection, metadata: dict,
                        pages, chunks, embeddings: np.ndarray | None, embed_model: str | None) -> None:
        self.delete_document(doc_id)
        c = self.conn
        c.execute(
            "INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?,?)",
            (doc_id, path, sha256, title, collection, json.dumps(metadata, ensure_ascii=False),
             len(pages), len(chunks), embed_model, time.time()),
        )
        c.executemany("INSERT INTO pages VALUES (?,?,?,?)",
                      [(doc_id, p.number, p.text, int(p.derived)) for p in pages])
        for i, ch in enumerate(chunks):
            emb = embeddings[i].astype(np.float32).tobytes() if embeddings is not None else None
            c.execute("INSERT INTO chunks VALUES (?,?,?,?,?,?,?,?)",
                      (ch.chunk_id, doc_id, ch.page, ch.ordinal, ch.section, ch.text, int(ch.derived), emb))
            c.execute("INSERT INTO chunks_fts (chunk_id, doc_id, title, section, text) VALUES (?,?,?,?,?)",
                      (ch.chunk_id, doc_id, title, ch.section or "", ch.text))
        c.commit()
        self._bump()

    def update_metadata(self, doc_id: str, title: str, collection: str, metadata: dict) -> None:
        """Apply manifest edits (title, authors, topics...) without re-parsing or re-embedding."""
        self.conn.execute("UPDATE documents SET title = ?, collection = ?, metadata = ? WHERE doc_id = ?",
                          (title, collection, json.dumps(metadata, ensure_ascii=False), doc_id))
        self.conn.execute("UPDATE chunks_fts SET title = ? WHERE doc_id = ?", (title, doc_id))
        self.conn.commit()

    def _bump(self) -> None:
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES ('version', ?)", (str(time.time()),))
        self.conn.commit()

    # ------------------------------------------------------------------ reads
    def version(self) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key='version'").fetchone()
        return row[0] if row else None

    def documents(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM documents ORDER BY collection, doc_id").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["metadata"] = json.loads(d["metadata"])
            out.append(d)
        return out

    def document(self, doc_id: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["metadata"] = json.loads(d["metadata"])
        return d

    def page(self, doc_id: str, page: int) -> dict | None:
        r = self.conn.execute("SELECT * FROM pages WHERE doc_id = ? AND page = ?", (doc_id, page)).fetchone()
        return dict(r) if r else None

    def chunk(self, chunk_id: str) -> dict | None:
        r = self.conn.execute(
            "SELECT chunk_id, doc_id, page, ordinal, section, text, derived FROM chunks WHERE chunk_id = ?",
            (chunk_id,)).fetchone()
        return dict(r) if r else None

    def chunks_by_ids(self, ids: list[str]) -> dict[str, dict]:
        if not ids:
            return {}
        q = ",".join("?" * len(ids))
        rows = self.conn.execute(
            f"SELECT chunk_id, doc_id, page, ordinal, section, text, derived FROM chunks WHERE chunk_id IN ({q})",
            ids).fetchall()
        return {r["chunk_id"]: dict(r) for r in rows}

    def bm25(self, match_expr: str, limit: int, doc_ids: list[str] | None = None) -> list[tuple[str, float]]:
        sql = "SELECT chunk_id, bm25(chunks_fts, 0.0, 0.0, 2.0, 1.5, 1.0) AS s FROM chunks_fts WHERE chunks_fts MATCH ?"
        params: list = [match_expr]
        if doc_ids:
            sql += f" AND doc_id IN ({','.join('?' * len(doc_ids))})"
            params += doc_ids
        sql += " ORDER BY s LIMIT ?"
        params.append(limit)
        try:
            return [(r[0], float(r[1])) for r in self.conn.execute(sql, params).fetchall()]
        except sqlite3.OperationalError:
            return []

    def matrix(self) -> tuple[np.ndarray, list[str]]:
        v = self.version()
        if self._matrix is None or v != self._matrix_version:
            rows = self.conn.execute("SELECT chunk_id, embedding FROM chunks WHERE embedding IS NOT NULL").fetchall()
            ids = [r[0] for r in rows]
            if rows:
                mat = np.vstack([np.frombuffer(r[1], dtype=np.float32) for r in rows])
            else:
                mat = np.zeros((0, 1), dtype=np.float32)
            self._matrix, self._matrix_ids, self._matrix_version = mat, ids, v
        return self._matrix, self._matrix_ids

    def stats(self) -> dict:
        c = self.conn
        return {
            "documents": c.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
            "pages": c.execute("SELECT COUNT(*) FROM pages").fetchone()[0],
            "chunks": c.execute("SELECT COUNT(*) FROM chunks").fetchone()[0],
            "embedded_chunks": c.execute("SELECT COUNT(*) FROM chunks WHERE embedding IS NOT NULL").fetchone()[0],
            "derived_pages": c.execute("SELECT COUNT(*) FROM pages WHERE derived = 1").fetchone()[0],
        }
