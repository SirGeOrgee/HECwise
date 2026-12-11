"""Page-aware, heading-aware chunking.

Chunks never cross page boundaries, so every passage has an exact page reference.
Short pages (typical slides) become one chunk; long pages are split on paragraph
boundaries into windows of ~target tokens with a small overlap.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

HEADING_RX = re.compile(r"^\s{0,3}#{1,4}\s+(.+?)\s*#*\s*$")
BOLD_HEADING_RX = re.compile(r"^\s*\*\*([^*]{3,90})\*\*\s*$")


def est_tokens(text: str) -> int:
    # ~0.75 words per token for English/French prose; fast and dependency-free
    return int(len(text.split()) * 1.33) + 1


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    page: int
    ordinal: int
    section: str
    text: str
    derived: bool = False


def _section_from(text: str, current: str) -> str:
    for line in text.splitlines():
        m = HEADING_RX.match(line) or BOLD_HEADING_RX.match(line)
        if m:
            title = re.sub(r"[*_`]", "", m.group(1)).strip()
            if 2 < len(title) < 120:
                return title
    return current


def _split_paragraphs(text: str) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    out = []
    for p in paras:  # hard-split giant paragraphs on sentence boundaries
        if est_tokens(p) > 600:
            sentences = re.split(r"(?<=[.!?])\s+", p)
            buf = ""
            for s in sentences:
                if est_tokens(buf + " " + s) > 400 and buf:
                    out.append(buf.strip())
                    buf = s
                else:
                    buf = f"{buf} {s}"
            if buf.strip():
                out.append(buf.strip())
        else:
            out.append(p)
    return out


def chunk_pages(doc_id: str, pages, target_tokens: int = 380, overlap_tokens: int = 60) -> list[Chunk]:
    chunks: list[Chunk] = []
    section = ""
    for page in pages:
        text = page.text.strip()
        if not text:
            continue
        section = _section_from(text, section)
        if est_tokens(text) <= int(target_tokens * 1.4):
            chunks.append(Chunk(f"{doc_id}:p{page.number}:c0", doc_id, page.number, 0, section, text, page.derived))
            continue
        paras = _split_paragraphs(text)
        windows: list[list[str]] = []
        cur: list[str] = []
        for p in paras:
            if cur and est_tokens("\n\n".join(cur + [p])) > target_tokens:
                windows.append(cur)
                # overlap: carry trailing paragraphs up to overlap_tokens
                carry: list[str] = []
                for q in reversed(cur):
                    if est_tokens("\n\n".join([q] + carry)) > overlap_tokens:
                        break
                    carry.insert(0, q)
                cur = carry + [p]
            else:
                cur.append(p)
        if cur:
            windows.append(cur)
        local_section = section
        for i, w in enumerate(windows):
            body = "\n\n".join(w)
            local_section = _section_from(body, local_section)
            chunks.append(Chunk(f"{doc_id}:p{page.number}:c{i}", doc_id, page.number, i, local_section, body, page.derived))
        section = local_section
    return chunks
