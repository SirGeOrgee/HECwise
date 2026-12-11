"""Deterministic document eligibility and access control.

This module, not the LLM, decides which files may be parsed, embedded, sent to an
external AI service, retrieved or read. The orchestrator can *ask* for any document;
these functions are the gate.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from hecwise.config import CONFIG_DIR, ROOT

ALLOWED_ACCESS = {"public", "course"}
KB_ROOT = "knowledge_base"


@dataclass
class DocumentRecord:
    id: str
    path: str
    title: str
    collection: str
    access: str = "restricted"
    external_ai_processing: str = "pending_authorization"
    ingest: bool = False
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    doc_type: str = "document"
    language: str = "en"
    topics: list[str] = field(default_factory=list)
    notes: str | None = None
    license_note: str | None = None

    @property
    def abs_path(self) -> Path:
        return (ROOT / self.path).resolve()

    def citation_label(self) -> str:
        authors = self.authors or []
        if not authors:
            who = ""
        elif len(authors) == 1:
            who = authors[0]
        elif len(authors) == 2:
            who = f"{authors[0].split()[-1]} & {authors[1].split()[-1]}"
        else:
            who = f"{authors[0].split()[-1]} et al."
        year = f" ({self.year})" if self.year else ""
        return f"{who}{year}, {self.title}" if who else f"{self.title}{year}"


@dataclass
class EligibilityDecision:
    eligible: bool
    reason: str


def evaluate(doc: DocumentRecord) -> EligibilityDecision:
    """Return whether a registered document may enter the operational pipeline."""
    if doc.access == "restricted":
        return EligibilityDecision(False, "restricted document (licence/confidentiality)")
    if doc.access not in ALLOWED_ACCESS:
        return EligibilityDecision(False, f"unknown access level '{doc.access}'")
    if doc.external_ai_processing != "allowed":
        return EligibilityDecision(False, f"external AI processing is '{doc.external_ai_processing}'")
    if not doc.ingest:
        return EligibilityDecision(False, "ingest disabled in manifest")
    rel = Path(doc.path)
    if not rel.parts or rel.parts[0] != KB_ROOT:
        return EligibilityDecision(False, "outside knowledge_base/ (reference material)")
    try:
        doc.abs_path.relative_to((ROOT / KB_ROOT).resolve())
    except ValueError:
        return EligibilityDecision(False, "path escapes knowledge_base/")
    return EligibilityDecision(True, "eligible")


class Manifest:
    """The registry of known documents and their processing permissions."""

    def __init__(self, path: Path | None = None):
        self.path = path or CONFIG_DIR / "documents.yaml"
        data = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        self.documents: dict[str, DocumentRecord] = {}
        known = set(DocumentRecord.__dataclass_fields__)
        for item in data.get("documents", []):
            rec = DocumentRecord(**{k: v for k, v in item.items() if k in known})
            if rec.id in self.documents:
                raise ValueError(f"duplicate document id in manifest: {rec.id}")
            self.documents[rec.id] = rec
        self._by_path = {Path(d.path).as_posix().lower(): d for d in self.documents.values()}

    def get(self, doc_id: str) -> DocumentRecord | None:
        return self.documents.get(doc_id)

    def by_path(self, rel_path: str | Path) -> DocumentRecord | None:
        return self._by_path.get(Path(rel_path).as_posix().lower())

    def eligible(self) -> list[DocumentRecord]:
        return [d for d in self.documents.values() if evaluate(d).eligible]

    def is_accessible(self, doc_id: str) -> EligibilityDecision:
        doc = self.get(doc_id)
        if doc is None:
            return EligibilityDecision(False, "unknown document id")
        return evaluate(doc)

    def scan_unregistered(self) -> list[Path]:
        """Files present on disk under knowledge_base/ but absent from the manifest.
        They are never ingested until a human registers them. (reference_materials/ is
        excluded from the operational pipeline by design and is not scanned.)"""
        out = []
        for base in ("knowledge_base",):
            root = ROOT / base
            if not root.exists():
                continue
            for p in root.rglob("*"):
                if p.is_file() and p.suffix.lower() in {".pdf", ".md", ".txt", ".docx", ".pptx"}:
                    rel = p.relative_to(ROOT)
                    if self.by_path(rel) is None:
                        out.append(rel)
        return sorted(out)

    def restricted_terms(self) -> list[str]:
        """Names of restricted/non-eligible documents; used to detect access attempts."""
        terms = []
        for d in self.documents.values():
            if not evaluate(d).eligible:
                terms.append(Path(d.path).stem.lower())
                terms.append(d.id.lower())
        return terms
