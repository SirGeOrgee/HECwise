"""Deterministic quality controls: meta-tag parsing, citation existence, exact
quotation checks, numeric grounding hints, and the final status decision."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from hecwise.agents.evidence import CITE_RX, ID_RX, Ledger, cited_ids

META_RX = re.compile(r"<hecwise\s+([^>]*?)/?>\s*$", re.I | re.S)
ATTR_RX = re.compile(r'(\w+)\s*=\s*"([^"]*)"')
SCOPES = {"conversational", "in_scope", "insufficient_evidence", "needs_clarification", "out_of_scope",
          "unauthorized"}

QUOTE_RX = re.compile(r'(?:"([^"\n]{20,400})"|“([^”\n]{20,400})”|«\s?([^»\n]{20,400}?)\s?»)')
NUM_RX = re.compile(r"(?<![\w.])(\d{1,3}(?:[ ,' ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)\s?(%|\s?pour\s?cent|percent)?")


def parse_meta(answer: str) -> tuple[str, str, str]:
    """Strip the trailing <hecwise scope=.. verify=../> tag. Returns (clean, scope, verify)."""
    text = (answer or "").rstrip()
    m = META_RX.search(text)
    if not m:
        # tolerate a tag that is not on the very last line
        m2 = re.search(r"<hecwise\s+([^>]*?)/?>", text, re.I)
        if not m2:
            return text, "unknown", "auto"
        attrs = dict(ATTR_RX.findall(m2.group(1)))
        text = (text[:m2.start()] + text[m2.end():]).strip()
    else:
        attrs = dict(ATTR_RX.findall(m.group(1)))
        text = text[:m.start()].rstrip()
    scope = attrs.get("scope", "unknown").strip().lower()
    verify = attrs.get("verify", "auto").strip().lower()
    return text, scope if scope in SCOPES else "unknown", verify


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"[*_`#|>\[\]]", " ", s)  # markdown noise from parsed PDFs
    s = re.sub(r"[^\w%'.,-]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _num_norm(s: str) -> str:
    s = s.replace(" ", "").replace(" ", "").replace("'", "")
    # 1,234.5 / 1 234,5 / 1.234 -> canonical digits with '.' decimal
    if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", s):
        s = s.replace(",", "")
    elif re.fullmatch(r"\d+,\d+", s):
        s = s.replace(",", ".")
    return s


@dataclass
class DeterministicReport:
    invalid_citations: list[str] = field(default_factory=list)
    quote_failures: list[str] = field(default_factory=list)
    number_hints: list[str] = field(default_factory=list)
    cited: list[str] = field(default_factory=list)

    @property
    def blocking(self) -> list[str]:
        out = [f"Invalid citation ID (not in retrieved evidence): [{i}]" for i in self.invalid_citations]
        out += [f"Quotation not found verbatim in the cited source: {q}" for q in self.quote_failures]
        return out

    def as_text(self) -> str:
        parts = self.blocking + [f"Hint: {h}" for h in self.number_hints]
        return "\n".join(parts) if parts else "No deterministic issues."


def _evidence_texts(ids: list[str], ledger: Ledger, store=None) -> str:
    texts = []
    for i in ids:
        ev = ledger.get(i)
        if not ev:
            continue
        texts.append(ev.text)
        if ev.kind == "kb" and store is not None:
            row = store.page(ev.doc_id, ev.page)
            if row:
                texts.append(row["text"])
    return _norm(" ".join(texts))


def run_checks(answer: str, ledger: Ledger, store=None) -> DeterministicReport:
    rep = DeterministicReport()
    rep.cited = cited_ids(answer)
    rep.invalid_citations = [i for i in rep.cited if ledger.get(i) is None]

    # exact quotations followed (within 120 chars) by a citation
    for m in QUOTE_RX.finditer(answer):
        quote = next(g for g in m.groups() if g)
        if len(quote.split()) < 5:
            continue
        tail = answer[m.end(): m.end() + 120]
        cm = CITE_RX.search(tail)
        if not cm:
            continue
        ids = ID_RX.findall(cm.group(1))
        if any(i.startswith("W") for i in ids):
            continue  # web quotes are checked against snippets by the verifier
        if any(ledger.get(i) and ledger.get(i).media == "image" for i in ids):
            continue  # quotes read from an image are checked visually by the verifier
        hay = _evidence_texts(ids, ledger, store)
        if hay and _norm(quote).strip(" .,") not in hay:
            rep.quote_failures.append(f'"{quote[:120]}" [{", ".join(ids)}]')

    # numeric grounding hints: numbers in sentences that cite internal sources
    for sentence in re.split(r"(?<=[.!?;\n])\s+", answer):
        ids = [i for i in cited_ids(sentence) if ledger.get(i)]
        kb_ids = [i for i in ids if i.startswith("E")
                  or (i.startswith("A") and ledger.get(i).media == "text" and not ledger.get(i).unavailable)]
        if not kb_ids or any(i.startswith("C") for i in ids):
            continue
        hay = _evidence_texts(kb_ids, ledger, store).replace(" ", "")
        hay_compact = hay.replace(",", "").replace("'", "")
        clean = CITE_RX.sub(" ", sentence)
        for nm in NUM_RX.finditer(clean):
            raw, pct = nm.group(1), nm.group(2)
            n = _num_norm(raw)
            if not pct and (len(n.replace(".", "")) < 3 or re.fullmatch(r"(19|20)\d\d", n)):
                continue  # small integers and years are too ambiguous to flag
            variants = {n, n.replace(".", ","), raw.replace(" ", "")}
            if not any(v and (v in hay or v in hay_compact) for v in variants):
                rep.number_hints.append(f"number '{raw}{pct or ''}' not found verbatim in cited source(s) "
                                        f"{', '.join(kb_ids)} (derived? then cite a C# calculation)")
    rep.number_hints = list(dict.fromkeys(rep.number_hints))[:12]
    return rep


def strip_invalid_citations(answer: str, invalid: list[str]) -> str:
    if not invalid:
        return answer

    def fix(m: re.Match) -> str:
        keep = [i for i in ID_RX.findall(m.group(1)) if i not in invalid]
        return f"[{', '.join(keep)}]" if keep else ""

    return CITE_RX.sub(fix, answer)


PROBLEM_VERDICTS = {"partially_supported", "unsupported", "contradicted"}


def problems_from(report: dict | None) -> list[dict]:
    if not report:
        return []
    return [c for c in report.get("claims", []) if c.get("verdict") in PROBLEM_VERDICTS]


def format_report(report: dict | None, det: DeterministicReport) -> str:
    lines = ["Deterministic checks:", det.as_text()]
    if report:
        lines.append("Independent verifier:")
        for c in report.get("claims", []):
            if c.get("verdict") in PROBLEM_VERDICTS:
                lines.append(f"- [{c['verdict']}] {c['claim']} (cited: {', '.join(c.get('citations', [])) or '-'})"
                             f" — issue: {c.get('issue', '')} — fix: {c.get('suggested_fix', '')}")
        for u in report.get("uncited_material_claims", []):
            lines.append(f"- [uncited material claim] {u}")
        for o in report.get("omissions", []):
            lines.append(f"- [material omission] {o}")
    return "\n".join(lines)
