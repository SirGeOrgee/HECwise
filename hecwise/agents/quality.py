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

# Quotation spans. Every pair of quotation marks is matched in order, whatever its length, and
# short spans are filtered out afterwards (MIN_QUOTE_*). A length limit inside the pattern made
# the scan skip a short quote ("draft") and pair its CLOSING mark with the next opening mark,
# so the prose between two quotes was checked as if it were a quotation. An opening straight
# quote must be followed, and a closing one preceded, by a non-space character; a quotation
# never contains a Markdown table cell separator.
QUOTE_RX = re.compile(r'"([^\s"|](?:[^"\n|]*[^\s"|])?)"|“([^”\n]+)”|«\s?([^»\n]+?)\s?»')
MIN_QUOTE_CHARS, MIN_QUOTE_WORDS, MAX_QUOTE_CHARS = 20, 5, 400
ELLIPSIS_RX = re.compile(r"\s*(?:\[\s*(?:\.\.\.|…)\s*\]|\(\s*(?:\.\.\.|…)\s*\)|\.\.\.|…)\s*")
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


def iter_quotes(text: str):
    """(quote, end offset) for every quotation long enough to be checked word for word."""
    for m in QUOTE_RX.finditer(text or ""):
        quote = next(g for g in m.groups() if g).strip()
        if MIN_QUOTE_CHARS <= len(quote) <= MAX_QUOTE_CHARS and len(quote.split()) >= MIN_QUOTE_WORDS:
            yield quote, m.end()


# --- verbatim matching that tolerates PDF layout -----------------------------------------
# The page text comes from PDF extraction: a sentence inside a table cell is split over several
# Markdown rows ("...it has|\n|topics||different tools..."), and two-column pages interleave the
# columns. A correct quotation then fails a plain substring test. The tolerant test still requires
# EVERY word of the quotation, in order; words from elsewhere may sit between two of them only
# where the extracted text has a layout break (line break, table cell boundary, <br>). An edited
# quotation (a word added, removed or changed inside running text) still fails.
_BREAK = "\x00"
_LAYOUT_RX = re.compile(r"<br\s*/?>|\||\n")
MAX_LAYOUT_GAP = 14          # words skipped at one layout break
MAX_LAYOUT_SKIPPED = 30      # words skipped in total
_NEGATIONS = {"not", "no", "never", "nor", "without", "cannot", "ne", "pas", "non", "jamais", "sans", "aucun",
              "aucune", "ni"}


def _words(s: str, breaks: bool = False) -> list[str]:
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = s.replace("’", "'").replace("‘", "'")
    if breaks:
        s = _LAYOUT_RX.sub(f" {_BREAK} ", s)
    return re.findall(rf"{_BREAK}|[^\W_]+" if breaks else r"[^\W_]+", s)


def _same_word(q: str, h: str) -> bool:
    # PDF extraction sometimes glues two words of different columns ("replacedconsider")
    return q == h or (len(q) >= 4 and (h.startswith(q) or h.endswith(q)))


def _layout_match(quote: str, raw_texts: list[str]) -> bool:
    q = _words(quote)
    if len(q) < 3:
        return False
    for raw in raw_texts:
        hay = _words(raw, breaks=True)
        for start, tok in enumerate(hay):
            if not _same_word(q[0], tok):
                continue
            pos, skipped, ok = start + 1, 0, True
            for word in q[1:]:
                gap_words, saw_break, found = 0, False, None
                for j in range(pos, len(hay)):
                    if hay[j] == _BREAK:
                        saw_break = True
                        continue
                    if _same_word(word, hay[j]) and (gap_words == 0 or saw_break):
                        found = j
                        break
                    if hay[j] in _NEGATIONS:
                        break   # never skip a negation: it would reverse the meaning
                    gap_words += 1
                    if gap_words > MAX_LAYOUT_GAP:
                        break
                if found is None:
                    ok = False
                    break
                skipped += gap_words
                if skipped > MAX_LAYOUT_SKIPPED:
                    ok = False
                    break
                pos = found + 1
            if ok:
                return True
    return False


def _raw_evidence_texts(ids: list[str], ledger: Ledger, store=None) -> list[str]:
    out = []
    for i in ids:
        ev = ledger.get(i)
        if not ev:
            continue
        out.append(ev.text)
        if ev.kind == "kb" and store is not None:
            row = store.page(ev.doc_id, ev.page)
            if row:
                out.append(row["text"])
    return out


def quote_in_sources(quote: str, ids: list[str], ledger: Ledger, store=None) -> bool | None:
    """True if the quotation is in the cited evidence (exactly, or split only by PDF layout).
    A quotation shortened with an ellipsis must match piece by piece. None = nothing to check."""
    raw = _raw_evidence_texts(ids, ledger, store)
    if not raw:
        return None
    hay = _norm(" ".join(raw))
    pieces = [p for p in ELLIPSIS_RX.split(quote) if len(p.split()) >= 2] or [quote]
    return all(_norm(p).strip(" .,") in hay or _layout_match(p, raw) for p in pieces)


@dataclass
class DeterministicReport:
    invalid_citations: list[str] = field(default_factory=list)
    quote_failures: list[str] = field(default_factory=list)
    quote_details: list[tuple[str, list[str]]] = field(default_factory=list)   # (quotation, cited IDs)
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

    # exact quotations followed (within 120 chars, same line) by a citation
    for quote, end in iter_quotes(answer):
        tail = answer[end: end + 120].split("\n", 1)[0]
        cm = CITE_RX.search(tail)
        if not cm:
            continue
        ids = ID_RX.findall(cm.group(1))
        if any(i.startswith("W") for i in ids):
            continue  # web quotes are checked against snippets by the verifier
        if any(ledger.get(i) and ledger.get(i).media == "image" for i in ids):
            continue  # quotes read from an image are checked visually by the verifier
        if quote_in_sources(quote, ids, ledger, store) is False:
            rep.quote_details.append((quote, ids))
            rep.quote_failures.append(f'"{_clip(quote, 160)}" [{", ".join(ids)}]')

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


# ------------------------------------------------------------------ verification note
def _clip(text: str, limit: int) -> str:
    """Shorten at a sentence or word boundary, never inside a word."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("; "))
    if end >= limit * 0.6:
        return cut[:end + 1]
    return cut.rsplit(" ", 1)[0].rstrip(",;:—-– ") + " …"


def clean_statement(text: str) -> str:
    """Readable plain text from a claim the verifier copied out of the answer: no Markdown table
    separators, emphasis markers, list bullets or citation brackets."""
    s = CITE_RX.sub("", text or "")
    s = re.sub(r"\s*\|\s*", " — ", s.replace("\n", " "))
    s = re.sub(r"[*_`]{1,3}", "", s)
    s = re.sub(r"^\s*(?:[-–—•>#]+\s*)+", "", s)
    s = re.sub(r"\s+", " ", s).strip(" —–-:;,")
    if s.count('"') % 2:
        s = s.replace('"', "")
    return s


def _sentence(text: str) -> str:
    s = clean_statement(text)
    return s if not s or s[-1] in ".!?…" else s + "."


ISSUE_TYPES = {"incomplete_citation", "not_in_cited_source", "wrong_detail", "contradiction", "overstated",
               "quotation_mismatch"}


def _problem_label(claim: dict) -> str:
    verdict, kind = claim.get("verdict"), claim.get("issue_type")
    if verdict == "contradicted":
        return "Contradicted by the cited source"
    if verdict == "unsupported":
        return "Not found in the cited source"
    if kind == "incomplete_citation":
        return "Only partly covered by the cited source (citation incomplete)"
    if kind == "overstated":
        return "Stronger than what the cited source says"
    if kind == "quotation_mismatch":
        return "Quotation does not match the source word for word"
    return "Only partly supported by the cited source"


def _cites(ids: list[str], valid) -> str:
    keep = [i for i in dict.fromkeys(ids or []) if valid(i)]
    return f" [{', '.join(keep)}]" if keep else ""


def verification_note(claims: list[dict], det: DeterministicReport, valid_id=lambda i: True,
                      max_claims: int = 6, max_quotes: int = 3) -> list[str]:
    """One readable bullet per unresolved problem: the kind of problem, the cited source(s),
    the statement and, when the verifier gave it, the reason."""
    lines, seen = [], []
    for c in claims[:max_claims]:
        statement = clean_statement(c.get("claim", ""))
        issue = _sentence(c.get("issue", ""))
        has_issue = len(issue.split()) >= 3
        cites = _cites(c.get("citations"), valid_id)
        if len(statement.split()) >= 3:
            body = f"“{_clip(statement, 300)}”{cites}." + (f" *Reason:* {_clip(issue, 420)}" if has_issue else "")
        else:   # a fragment is not shown: the verifier's explanation says what is wrong
            body = (_clip(issue, 420) if has_issue else "A statement in the answer could not be confirmed.") + cites
        lines.append(f"**{_problem_label(c)}:** {body}")
        seen.append(_norm(statement))
    shown = 0
    for quote, ids in det.quote_details:
        if shown >= max_quotes:
            break
        nq = _norm(quote)
        if any(nq and (nq in s or s in nq) for s in seen if len(s) > 10):
            continue
        lines.append(f"**Quotation not found word for word in the cited source:** "
                     f"“{_clip(clean_statement(quote), 220)}”{_cites(ids, valid_id)}.")
        shown += 1
    return lines


def format_report(report: dict | None, det: DeterministicReport) -> str:
    lines = ["Deterministic checks:", det.as_text()]
    if report:
        lines.append("Independent verifier:")
        for c in report.get("claims", []):
            if c.get("verdict") in PROBLEM_VERDICTS:
                kind = c.get("issue_type")
                kind = f" ({kind.replace('_', ' ')})" if kind in ISSUE_TYPES else ""
                lines.append(f"- [{c['verdict']}{kind}] {c['claim']} (cited: {', '.join(c.get('citations', [])) or '-'})"
                             f" — issue: {c.get('issue', '')} — fix: {c.get('suggested_fix', '')}")
        for u in report.get("uncited_material_claims", []):
            lines.append(f"- [uncited material claim] {u}")
        for o in report.get("omissions", []):
            lines.append(f"- [material omission] {o}")
    return "\n".join(lines)
