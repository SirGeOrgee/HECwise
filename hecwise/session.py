"""Conversation state and local persistence (data/conversations, git-ignored).

Designed so a future web backend can store the same JSON per user/workspace."""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from hecwise.agents.evidence import Ledger


@dataclass
class Turn:
    user: str
    answer: str
    scope: str
    quality_status: str
    evidence_ids: list[str]
    ts: float
    verification: dict = field(default_factory=dict)
    attachments: list[str] = field(default_factory=list)   # attachment ids sent with this message


@dataclass
class Conversation:
    id: str = field(default_factory=lambda: time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6])
    created: float = field(default_factory=time.time)
    turns: list[Turn] = field(default_factory=list)
    ledger: Ledger = field(default_factory=Ledger)
    web_enabled: bool = False
    assumptions: dict = field(default_factory=dict)
    interventions: list[dict] = field(default_factory=list)
    pending_clarification: bool = False
    owner: str = "local"          # user id (web) or "local" (CLI)
    attachments: list[dict] = field(default_factory=list)  # private attachment metadata (AttachmentMeta dicts)

    def record_intervention(self, kind: str, detail: str = "") -> None:
        self.interventions.append({"ts": time.time(), "kind": kind, "detail": detail[:300]})

    def title(self) -> str:
        return (self.turns[0].user[:60] if self.turns else "(empty)").replace("\n", " ")

    # ------------------------------------------------------------ persistence
    def to_dict(self) -> dict:
        data = asdict(self)
        data["ledger"] = self.ledger.to_dict()
        return data

    def save(self, directory: Path) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.id}.json"
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: Path) -> "Conversation":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    @classmethod
    def from_dict(cls, data: dict) -> "Conversation":
        conv = cls(id=data["id"], created=data["created"], web_enabled=data.get("web_enabled", False),
                   assumptions=data.get("assumptions", {}), interventions=data.get("interventions", []),
                   pending_clarification=data.get("pending_clarification", False), owner=data.get("owner", "local"),
                   attachments=data.get("attachments", []))
        conv.turns = [Turn(**t) for t in data.get("turns", [])]
        conv.ledger = Ledger.from_dict(data.get("ledger", {}))
        return conv


def list_conversations(directory: Path, limit: int = 15) -> list[tuple[str, str, int]]:
    if not directory.exists():
        return []
    out = []
    for p in sorted(directory.glob("*.json"), reverse=True)[:limit]:
        try:
            c = Conversation.load(p)
            out.append((c.id, c.title(), len(c.turns)))
        except Exception:
            continue
    return out
