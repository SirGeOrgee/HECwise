"""PDF parsing into page-level text that keeps tables (Markdown) and headings.

Only called for documents that passed `security.policy.evaluate` — the ingestion
pipeline checks eligibility before this module ever opens a file.
"""
from __future__ import annotations

import base64
import logging
import re
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

IMAGE_ONLY_THRESHOLD = 80  # characters of extractable text below which a page is "visual"


@dataclass
class Page:
    number: int          # 1-based
    text: str
    derived: bool = False  # True when text is a model-generated description of a visual page


def _clean(text: str) -> str:
    text = text.replace(" ", " ").replace("\r", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"(?m)^\s*==> picture .*? <==\s*$", "", text)  # pymupdf4llm image placeholders
    text = re.sub(r"(?m)^\s*-+ (Start|End) of picture text -+\s*$", "", text)
    text = re.sub(r"<!--\s*(Start|End) of picture text\s*-->", "", text)
    text = _resegment_glued_words(text)
    return text.strip()


_GLUED = re.compile(r"\b[A-Za-z]{22,}\b")


def _resegment_glued_words(text: str) -> str:
    """Some LaTeX PDFs lose inter-word spaces ("Therapidriseofcompound..."). Re-split
    only implausibly long letter runs; normal words are never touched."""
    if not _GLUED.search(text):
        return text
    try:
        import wordninja
    except ImportError:
        return text

    def fix(m: re.Match) -> str:
        parts = wordninja.split(m.group(0))
        # keep acronym fragments together (e.g. "A I" -> "AI")
        joined = " ".join(parts)
        return re.sub(r"\b([A-Z]) (?=[A-Z]\b)", r"\1", joined)

    return _GLUED.sub(fix, text)


def parse_pdf(path: Path) -> list[Page]:
    import pymupdf

    pages: list[Page] = []
    try:
        import pymupdf4llm

        chunks = pymupdf4llm.to_markdown(str(path), page_chunks=True, show_progress=False)
        md_by_page = {}
        for i, ch in enumerate(chunks):
            num = (ch.get("metadata") or {}).get("page_number") or (ch.get("metadata") or {}).get("page") or i + 1
            md_by_page[int(num)] = ch.get("text", "")
    except Exception as exc:  # parser failure -> plain text fallback
        log.warning("pymupdf4llm failed on %s (%s); falling back to plain text", path.name, exc)
        md_by_page = {}

    doc = pymupdf.open(str(path))
    for i, pg in enumerate(doc):
        num = i + 1
        md = _clean(md_by_page.get(num, ""))
        plain = _clean(pg.get_text("text", sort=True))
        # prefer markdown (tables, headings) unless it lost a lot of text
        text = md if len(md) >= 0.6 * len(plain) else plain
        pages.append(Page(number=num, text=text))
    doc.close()
    return pages


def render_page_png(path: Path, page_number: int, dpi: int = 110) -> bytes:
    import pymupdf

    doc = pymupdf.open(str(path))
    try:
        return doc[page_number - 1].get_pixmap(dpi=dpi).tobytes("png")
    finally:
        doc.close()


VISION_PROMPT = (
    "This is one page of a university course document (it may be a diagram, flowchart or "
    "slide). Transcribe ALL visible text exactly, then describe the structure faithfully: "
    "boxes, swimlanes/columns, arrows and their direction, decision points, loops and the "
    "legend. Use Markdown with a short heading. Do not interpret beyond what is drawn and "
    "do not add facts that are not on the page."
)


def describe_visual_page(llm, model: str, path: Path, page_number: int) -> str | None:
    """Ask a (cheap) vision model to transcribe/describe an image-only page.
    The result is stored with derived=True so citations disclose it is a description."""
    png = render_page_png(path, page_number)
    content = [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                     "data": base64.b64encode(png).decode()}},
        {"type": "text", "text": VISION_PROMPT},
    ]
    try:
        resp = llm.create(model=model, agent="ingest_vision", max_tokens=4000,
                          messages=[{"role": "user", "content": content}], effort="low")
    except Exception as exc:
        log.warning("vision description failed for %s p.%s: %s", path.name, page_number, exc)
        return None
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
    return text or None
