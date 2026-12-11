"""Private conversation attachments: validation, text/image extraction and storage.

Attachments are user-provided context for ONE conversation. They are stored under
data/attachments/<owner>/<attachment_id>/ (git-ignored), never registered in the
document manifest, never embedded, never written to the shared knowledge base index.

Supported: PDF, DOCX, XLSX, CSV, TXT/MD, PNG, JPEG, WebP, GIF.
Validation is by content signature (not only the extension); Office files are checked
for macros and decompression bombs; files identical (SHA-256) to documents that are
restricted or not authorized for external AI processing are refused.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
import shutil
import time
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

MAX_BYTES = 20 * 1024 * 1024
MAX_PAGES = 150
MAX_CHARS = 600_000             # extracted text kept per attachment
MAX_PER_CONVERSATION = 10
MAX_UNZIPPED = 120 * 1024 * 1024
PAGE_CHARS = 3500               # "page" size for formats without pages (docx, txt, csv)
MAX_SCANNED_PAGES = 5           # image-only PDF pages rendered for vision
IMAGE_MAX_SIDE = 2000           # images larger than this (or > IMAGE_MAX_BYTES) are re-encoded
IMAGE_MAX_BYTES = 3_500_000
SHEET_MAX_ROWS = 2000
SHEET_MAX_COLS = 40

EXTENSIONS = {
    "pdf": "pdf", "docx": "docx", "xlsx": "xlsx", "csv": "csv", "txt": "text", "md": "text",
    "png": "image", "jpg": "image", "jpeg": "image", "webp": "image", "gif": "image",
}
REFUSED = {
    "doc": "Legacy Word (.doc) files are not supported. Save the file as .docx or PDF.",
    "xls": "Legacy Excel (.xls) files are not supported. Save the file as .xlsx or CSV.",
    "docm": "Macro-enabled Office files are not accepted.", "xlsm": "Macro-enabled Office files are not accepted.",
    "heic": "HEIC photos are not supported. Export the photo as JPEG or PNG.",
    "heif": "HEIC photos are not supported. Export the photo as JPEG or PNG.",
}
MEDIA_TYPES = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
               "webp": "image/webp", "gif": "image/gif", "csv": "text/csv", "txt": "text/plain", "md": "text/markdown",
               "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
               "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
ID_RX = re.compile(r"^att_[a-f0-9]{12}$")
OWNER_RX = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


class AttachmentError(ValueError):
    """A file that cannot be accepted; the message is safe to show to the user."""


@dataclass
class AttachmentMeta:
    id: str
    name: str
    kind: str                  # pdf | docx | xlsx | csv | text | image
    ext: str
    size: int
    sha256: str
    pages: int = 0             # text units (pages, sections, sheets)
    chars: int = 0
    images: list = field(default_factory=list)   # stored image files sent to vision models
    width: int | None = None
    height: int | None = None
    warnings: list = field(default_factory=list)
    processing_ms: int = 0
    created: float = field(default_factory=time.time)
    turn: int | None = None    # turn at which it was first sent with a message
    deleted: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "AttachmentMeta":
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)


# ------------------------------------------------------------------ validation
def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def safe_name(name: str) -> str:
    base = Path(name or "file").name
    base = re.sub(r"[\x00-\x1f<>:\"/\\|?*]+", "_", base).strip(" .") or "file"
    return base[:120]


def _sniff(ext: str, data: bytes) -> None:
    kind = EXTENSIONS[ext]
    if kind == "pdf" and not data[:1024].lstrip().startswith(b"%PDF"):
        raise AttachmentError("This file does not look like a valid PDF.")
    if kind == "image":
        ok = ((ext == "png" and data.startswith(b"\x89PNG\r\n\x1a\n"))
              or (ext in {"jpg", "jpeg"} and data.startswith(b"\xff\xd8\xff"))
              or (ext == "gif" and data[:6] in (b"GIF87a", b"GIF89a"))
              or (ext == "webp" and data[:4] == b"RIFF" and data[8:12] == b"WEBP"))
        if not ok:
            raise AttachmentError("The image content does not match its file type.")
    if kind in {"docx", "xlsx"}:
        if not data.startswith(b"PK\x03\x04"):
            raise AttachmentError("This file is not a valid Office document.")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = z.namelist()
                if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED or len(names) > 5000:
                    raise AttachmentError("This Office file expands to an unreasonable size and was refused.")
                if any(n.lower().endswith("vbaproject.bin") for n in names):
                    raise AttachmentError("Macro-enabled Office files are not accepted.")
                need = "word/document.xml" if kind == "docx" else "xl/workbook.xml"
                if need not in names:
                    raise AttachmentError("This Office file is missing its main content.")
        except zipfile.BadZipFile:
            raise AttachmentError("This Office file is damaged and cannot be read.")
    if kind in {"text", "csv"} and b"\x00" in data[:8192]:
        raise AttachmentError("This does not look like a text file.")


def validate(name: str, data: bytes) -> tuple[str, str]:
    """Returns (safe file name, extension) or raises AttachmentError."""
    name = safe_name(name)
    ext = _ext(name)
    if ext in REFUSED:
        raise AttachmentError(REFUSED[ext])
    if ext not in EXTENSIONS:
        raise AttachmentError("Unsupported file type. Attach PDF, Word (.docx), Excel (.xlsx), CSV, text "
                              "or an image (PNG, JPEG, WebP, GIF).")
    if not data:
        raise AttachmentError("The file is empty.")
    if len(data) > MAX_BYTES:
        raise AttachmentError(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    _sniff(ext, data)
    return name, ext


# ------------------------------------------------------------------ extraction
def _decode_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _split(text: str, size: int = PAGE_CHARS) -> list[str]:
    """Split long text into page-like units on paragraph boundaries."""
    paras, out, cur = re.split(r"\n\s*\n", text), [], ""
    for p in paras:
        p = p.strip()
        if not p:
            continue
        while len(p) > size:
            if cur:
                out.append(cur)
                cur = ""
            out.append(p[:size])
            p = p[size:]
        if len(cur) + len(p) + 2 > size and cur:
            out.append(cur)
            cur = ""
        cur = (cur + "\n\n" + p) if cur else p
    if cur:
        out.append(cur)
    return out


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:.10g}"
    return str(v).replace("\n", " ").replace("|", "/").strip()


def _rows_to_table(rows: list[list[str]]) -> str:
    rows = [r for r in rows if any(c for c in r)]
    if not rows:
        return "(empty)"
    width = max(len(r) for r in rows)
    lines = []
    for i, r in enumerate(rows):
        r = r + [""] * (width - len(r))
        lines.append("| " + " | ".join(r) + " |")
        if i == 0:
            lines.append("|" + "---|" * width)
    return "\n".join(lines)


def _image_size(data: bytes) -> tuple[int | None, int | None]:
    try:
        import pymupdf

        pix = pymupdf.Pixmap(data)
        return pix.width, pix.height
    except Exception:
        return None, None


def _normalize_image(data: bytes, ext: str, warnings: list) -> tuple[bytes, str, int | None, int | None]:
    """Downscale/re-encode large images (JPEG) so they fit the vision API limits."""
    w, h = _image_size(data)
    if (w and h and max(w, h) <= IMAGE_MAX_SIDE and len(data) <= IMAGE_MAX_BYTES) or (not w and len(data) <= IMAGE_MAX_BYTES):
        return data, ext, w, h
    try:
        import pymupdf

        pix = pymupdf.Pixmap(data)
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)
        if pix.colorspace and pix.colorspace.n != 3:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        factor = 1
        while max(pix.width, pix.height) / factor > IMAGE_MAX_SIDE:
            factor *= 2
        if factor > 1:
            pix.shrink(factor.bit_length() - 1)
        out = pix.tobytes("jpeg", jpg_quality=85)
        warnings.append(f"Image downscaled to {pix.width}×{pix.height} for analysis.")
        return out, "jpg", pix.width, pix.height
    except Exception:
        raise AttachmentError("This image is too large to analyze and could not be resized. Try a smaller image "
                              "or a PNG/JPEG export.")


def extract(ext: str, data: bytes, workdir: Path) -> tuple[list[str], list[str], dict]:
    """Return (text pages, stored image file names, info). Images are written to workdir."""
    kind = EXTENSIONS[ext]
    pages: list[str] = []
    images: list[str] = []
    info: dict = {"warnings": []}
    if kind == "pdf":
        import pymupdf

        try:
            doc = pymupdf.open(stream=data, filetype="pdf")
        except Exception:
            raise AttachmentError("This PDF could not be opened (damaged or unsupported).")
        if doc.needs_pass:
            raise AttachmentError("This PDF is password-protected. Remove the password and try again.")
        if doc.page_count > MAX_PAGES:
            info["warnings"].append(f"Only the first {MAX_PAGES} of {doc.page_count} pages are used.")
        scanned = []
        for i, page in enumerate(doc):
            if i >= MAX_PAGES:
                break
            text = page.get_text("text").strip()
            pages.append(text)
            if len(text) < 40:
                scanned.append(i)
        for i in scanned[:MAX_SCANNED_PAGES]:
            pix = doc[i].get_pixmap(dpi=110)
            fname = f"page-{i + 1}.png"
            (workdir / fname).write_bytes(pix.tobytes("png"))
            images.append(fname)
        if scanned:
            info["scanned_pages"] = [i + 1 for i in scanned[:MAX_SCANNED_PAGES]]
            info["warnings"].append(
                f"{len(scanned)} page(s) have no text layer (scanned)" +
                (f"; the first {MAX_SCANNED_PAGES} are analyzed as images." if len(scanned) > MAX_SCANNED_PAGES
                 else " and are analyzed as images."))
    elif kind == "docx":
        import docx

        try:
            d = docx.Document(io.BytesIO(data))
        except Exception:
            raise AttachmentError("This Word document could not be read.")
        parts = []
        for block in d.element.body.iterchildren():
            tag = block.tag.rsplit("}", 1)[-1]
            if tag == "p":
                txt = "".join(t.text or "" for t in block.iter() if t.tag.endswith("}t")).strip()
                if txt:
                    parts.append(txt)
            elif tag == "tbl":
                rows = []
                for tr in block.iter():
                    if tr.tag.endswith("}tr"):
                        rows.append([_cell("".join(t.text or "" for t in tc.iter() if t.tag.endswith("}t")))
                                     for tc in tr if tc.tag.endswith("}tc")])
                parts.append(_rows_to_table(rows))
        pages = _split("\n\n".join(parts))
    elif kind == "xlsx":
        import openpyxl

        try:
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception:
            raise AttachmentError("This Excel file could not be read.")
        for ws in wb.worksheets:
            rows, truncated = [], False
            for r_i, row in enumerate(ws.iter_rows(values_only=True)):
                if r_i >= SHEET_MAX_ROWS:
                    truncated = True
                    break
                rows.append([_cell(v) for v in row[:SHEET_MAX_COLS]])
            table = _rows_to_table(rows)
            header = f"Sheet: {ws.title}" + (f" (first {SHEET_MAX_ROWS} rows)" if truncated else "")
            for k, chunk in enumerate(_split(table, PAGE_CHARS * 2)):
                pages.append(header + (f" — part {k + 1}" if k else "") + "\n" + chunk)
            if truncated:
                info["warnings"].append(f"Sheet '{ws.title}' was truncated to {SHEET_MAX_ROWS} rows.")
        wb.close()
        info["warnings"].append("Spreadsheets are read as stored values; formulas are not evaluated or shown.")
    elif kind == "csv":
        text = _decode_text(data)
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
            reader = csv.reader(io.StringIO(text), dialect)
        except csv.Error:
            reader = csv.reader(io.StringIO(text))
        rows = []
        for i, r in enumerate(reader):
            if i >= SHEET_MAX_ROWS:
                info["warnings"].append(f"Only the first {SHEET_MAX_ROWS} rows are used.")
                break
            rows.append([_cell(c) for c in r[:SHEET_MAX_COLS]])
        pages = _split(_rows_to_table(rows), PAGE_CHARS * 2)
    elif kind == "text":
        pages = _split(_decode_text(data))
    elif kind == "image":
        out, out_ext, w, h = _normalize_image(data, ext, info["warnings"])
        fname = f"image.{out_ext}"
        (workdir / fname).write_bytes(out)
        images.append(fname)
        info["width"], info["height"] = w, h
    total, kept = 0, []
    for p in pages[:MAX_PAGES]:
        if total + len(p) > MAX_CHARS:
            info["warnings"].append("The document is very long; only the first part of its text is used.")
            break
        kept.append(p)
        total += len(p)
    if kind in {"docx", "text", "csv", "xlsx"} and not any(p.strip() for p in kept):
        raise AttachmentError("No readable text was found in this file.")
    if len(pages) > MAX_PAGES and kind != "pdf":
        info["warnings"].append(f"Only the first {MAX_PAGES} sections are used.")
    return kept, images, info


# ------------------------------------------------------------------ storage
class AttachmentStore:
    def __init__(self, root: Path, blocked_hashes=None):
        self.root = Path(root)
        self._blocked = blocked_hashes   # callable -> set[str], evaluated lazily

    def _dir(self, owner: str, att_id: str) -> Path:
        if not OWNER_RX.match(owner or "") or not ID_RX.match(att_id or ""):
            raise AttachmentError("Invalid attachment reference.")
        return self.root / owner / att_id

    def blocked(self) -> set[str]:
        if callable(self._blocked):
            self._blocked = set(self._blocked())
        return self._blocked or set()

    def save(self, owner: str, filename: str, data: bytes) -> AttachmentMeta:
        t0 = time.time()
        name, ext = validate(filename, data)
        digest = hashlib.sha256(data).hexdigest()
        if digest in self.blocked():
            raise AttachmentError("This file is a restricted document that is not authorized for processing "
                                  "by external AI services, so it cannot be attached.")
        att_id = "att_" + hashlib.sha256(f"{owner}{digest}{time.time_ns()}".encode()).hexdigest()[:12]
        d = self._dir(owner, att_id)
        d.mkdir(parents=True, exist_ok=False)
        try:
            pages, images, info = extract(ext, data, d)
            (d / f"original.{ext}").write_bytes(data)
            (d / "content.json").write_text(json.dumps({"pages": pages}, ensure_ascii=False), encoding="utf-8")
        except BaseException:
            shutil.rmtree(d, ignore_errors=True)
            raise
        return AttachmentMeta(id=att_id, name=name, kind=EXTENSIONS[ext], ext=ext, size=len(data), sha256=digest,
                              pages=len(pages), chars=sum(len(p) for p in pages), images=images,
                              width=info.get("width"), height=info.get("height"), warnings=info["warnings"],
                              processing_ms=int((time.time() - t0) * 1000))

    def pages(self, owner: str, att_id: str) -> list[str]:
        p = self._dir(owner, att_id) / "content.json"
        if not p.exists():
            return []
        return json.loads(p.read_text(encoding="utf-8")).get("pages", [])

    def image(self, owner: str, att_id: str, fname: str) -> tuple[str, bytes] | None:
        if not re.fullmatch(r"(image|page-\d{1,3})\.(png|jpg|jpeg|webp|gif)", fname):
            return None
        p = self._dir(owner, att_id) / fname
        if not p.exists():
            return None
        return MEDIA_TYPES[fname.rsplit(".", 1)[1]], p.read_bytes()

    def image_block(self, owner: str, att_id: str, fname: str) -> dict | None:
        img = self.image(owner, att_id, fname)
        if not img:
            return None
        media, data = img
        return {"type": "image", "source": {"type": "base64", "media_type": media,
                                            "data": base64.b64encode(data).decode("ascii")}}

    def original(self, owner: str, att_id: str, ext: str) -> Path | None:
        if ext not in EXTENSIONS:
            return None
        p = self._dir(owner, att_id) / f"original.{ext}"
        return p if p.exists() else None

    def delete(self, owner: str, att_id: str) -> None:
        shutil.rmtree(self._dir(owner, att_id), ignore_errors=True)

    def delete_owner(self, owner: str) -> None:
        if OWNER_RX.match(owner or ""):
            shutil.rmtree(self.root / owner, ignore_errors=True)


def blocked_hashes_from_manifest(manifest) -> set[str]:
    """SHA-256 of every manifest document that is NOT eligible for external AI processing
    (e.g. the restricted Harvard case). Files are hashed locally; their content is never parsed."""
    from hecwise.config import ROOT
    from hecwise.security.policy import evaluate

    out = set()
    for rec in manifest.documents.values():
        if evaluate(rec).eligible:
            continue
        path = rec.abs_path if hasattr(rec, "abs_path") else ROOT / rec.path
        try:
            h = hashlib.sha256()
            with open(path, "rb") as f:
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
            out.add(h.hexdigest())
        except OSError:
            continue
    return out


# ------------------------------------------------------------------ per-turn access
class AttachmentContext:
    """The attachments of one conversation, as seen by the agents of a turn. Access is limited
    to this conversation's non-deleted attachments (enforced here, in code)."""

    def __init__(self, store: AttachmentStore, owner: str, metas: list[dict]):
        self.store = store
        self.owner = owner
        self.metas = {m["id"]: AttachmentMeta.from_dict(m) for m in metas}
        self._pages: dict[str, list[str]] = {}

    def __bool__(self) -> bool:
        return any(not m.deleted for m in self.metas.values())

    def get(self, att_id: str) -> AttachmentMeta | None:
        m = self.metas.get(att_id)
        return m if m and not m.deleted else None

    def pages(self, att_id: str) -> list[str]:
        if att_id not in self._pages:
            self._pages[att_id] = self.store.pages(self.owner, att_id) if self.get(att_id) else []
        return self._pages[att_id]

    def private_texts(self) -> list[str]:
        out = []
        for aid, m in self.metas.items():
            if not m.deleted:
                out.extend(self.pages(aid))
                out.append(m.name)
        return out

    def image_block(self, att_id: str, fname: str) -> dict | None:
        return self.store.image_block(self.owner, att_id, fname) if self.get(att_id) else None
