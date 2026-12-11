"""Evidence ledger: every piece of evidence an agent actually received gets a stable
ID for the conversation. Answers cite these IDs; code (not the model) maps them to
real sources, so a citation can only point to something that was really retrieved.

  E#  internal course source (knowledge-base passage or page)
  W#  external web source (URL returned by the web search tool)
  C#  deterministic calculation performed by the calculator tool
  A#  private attachment uploaded by the user to this conversation (page or image)
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

CITE_RX = re.compile(r"\[((?:[EWCA]\d+)(?:\s*[,;]\s*[EWCA]\d+)*)\]")
ID_RX = re.compile(r"[EWCA]\d+")


@dataclass
class Evidence:
    id: str
    kind: str                    # kb | web | calc | attachment
    text: str                    # passage / snippet / calculation record
    doc_id: str | None = None
    page: int | None = None
    chunk_id: str | None = None
    title: str | None = None
    citation: str | None = None
    collection: str | None = None
    derived: bool = False        # model-generated description of a visual page
    url: str | None = None
    turn: int = 0
    origin: str = "orchestrator"  # which agent retrieved it
    media: str | None = None     # attachments: "text" or "image"
    unavailable: bool = False    # attachment deleted by the user (text scrubbed)

    def label(self) -> str:
        if self.kind == "kb":
            extra = " — model description of a visual page" if self.derived else ""
            return f"{self.citation or self.title}, p. {self.page}{extra}  [internal course source]"
        if self.kind == "web":
            return f"{self.title or self.url} — {self.url}  [external web source]"
        if self.kind == "attachment":
            where = "image" if self.media == "image" else f"p. {self.page}"
            return f"{self.title}, {where}  [private user attachment]"
        return f"Calculation: {self.text}"

    def short_ref(self) -> str:
        if self.kind == "kb":
            return f"{self.doc_id} p.{self.page}"
        if self.kind == "web":
            return f"web:{(self.url or '')[:80]}"
        if self.kind == "attachment":
            return f"attachment:{self.doc_id}" + ("" if self.media == "image" else f" p.{self.page}")
        return "calc"


@dataclass
class Ledger:
    items: dict[str, Evidence] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=lambda: {"E": 0, "W": 0, "C": 0, "A": 0})
    _keys: dict[str, str] = field(default_factory=dict)

    def _new_id(self, prefix: str) -> str:
        self.counters[prefix] = self.counters.get(prefix, 0) + 1
        return f"{prefix}{self.counters[prefix]}"

    def add_kb(self, *, chunk_id: str, doc_id: str, page: int, text: str, title: str, citation: str,
               collection: str, derived: bool, turn: int, origin: str) -> Evidence:
        key = f"kb:{chunk_id}"
        if key in self._keys:
            ev = self.items[self._keys[key]]
            if len(text) > len(ev.text):  # a full page read supersedes a passage
                ev.text = text
            return ev
        ev = Evidence(self._new_id("E"), "kb", text, doc_id, page, chunk_id, title, citation, collection,
                      derived, turn=turn, origin=origin)
        self.items[ev.id] = ev
        self._keys[key] = ev.id
        return ev

    def add_web(self, *, url: str, title: str, text: str, turn: int, origin: str) -> Evidence:
        key = f"web:{url}"
        if key in self._keys:
            ev = self.items[self._keys[key]]
            if text and text not in ev.text:
                ev.text = (ev.text + "\n" + text)[:6000]
            return ev
        ev = Evidence(self._new_id("W"), "web", text[:6000], title=title, url=url, turn=turn, origin=origin)
        self.items[ev.id] = ev
        self._keys[key] = ev.id
        return ev

    def add_calc(self, record: str, turn: int, origin: str) -> Evidence:
        ev = Evidence(self._new_id("C"), "calc", record, turn=turn, origin=origin)
        self.items[ev.id] = ev
        return ev

    def add_attachment(self, *, att_id: str, name: str, page: int | None, text: str, image: bool, turn: int,
                       origin: str) -> Evidence:
        key = f"att:{att_id}:{'img' if image else page}"
        if key in self._keys:
            ev = self.items[self._keys[key]]
            if not image and len(text) > len(ev.text):
                ev.text = text
            return ev
        ev = Evidence(self._new_id("A"), "attachment", text, doc_id=att_id, page=page, title=name,
                      citation=f"{name} (your attachment)", turn=turn, origin=origin,
                      media="image" if image else "text")
        self.items[ev.id] = ev
        self._keys[key] = ev.id
        return ev

    def scrub_attachment(self, att_id: str) -> int:
        """Remove the stored text of a deleted attachment; the IDs stay (marked unavailable)."""
        n = 0
        for ev in self.items.values():
            if ev.kind == "attachment" and ev.doc_id == att_id:
                ev.text, ev.unavailable = "[This attachment was deleted by the user.]", True
                n += 1
        return n

    def get(self, eid: str) -> Evidence | None:
        return self.items.get(eid)

    def page_text_for(self, doc_id: str, page: int) -> list[Evidence]:
        return [e for e in self.items.values() if e.kind == "kb" and e.doc_id == doc_id and e.page == page]

    # ------------------------------------------------------------ persistence
    def to_dict(self) -> dict:
        return {"items": [asdict(e) for e in self.items.values()], "counters": self.counters, "keys": self._keys}

    @classmethod
    def from_dict(cls, d: dict) -> "Ledger":
        led = cls()
        for item in d.get("items", []):
            ev = Evidence(**item)
            led.items[ev.id] = ev
        led.counters = {**led.counters, **d.get("counters", {})}
        led._keys = d.get("keys", {})
        return led


def cited_ids(text: str) -> list[str]:
    """IDs cited in an answer, in order of first appearance."""
    out: list[str] = []
    for m in CITE_RX.finditer(text or ""):
        for eid in ID_RX.findall(m.group(1)):
            if eid not in out:
                out.append(eid)
    return out
