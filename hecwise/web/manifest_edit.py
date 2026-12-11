"""Controlled edits of config/documents.yaml from the administration interface.

Only two operations exist, and both keep the eligibility policy in charge:
  * toggling `ingest` for a document that is already authorized (access course/public
    and external_ai_processing: allowed). Restricted or pending documents cannot be
    changed from the web interface: authorizing them is a deliberate data-owner
    decision made by editing the manifest itself.
  * registering an uploaded PDF, which requires an explicit attestation that external
    AI processing is permitted.

Edits are textual (comments and layout are preserved), validated by re-parsing, and
rolled back if the result does not parse or does not have the intended effect.
"""
from __future__ import annotations

import re
import shutil
import threading
from pathlib import Path

import yaml

from hecwise.config import CONFIG_DIR
from hecwise.security.policy import Manifest

MANIFEST_PATH = CONFIG_DIR / "documents.yaml"
_lock = threading.Lock()


class ManifestEditError(ValueError):
    pass


def _block_span(lines: list[str], doc_id: str) -> tuple[int, int]:
    start = None
    rx = re.compile(r"^\s*-\s+id:\s*['\"]?" + re.escape(doc_id) + r"['\"]?\s*$")
    for i, ln in enumerate(lines):
        if rx.match(ln):
            start = i
            break
    if start is None:
        raise ManifestEditError(f"document '{doc_id}' not found in the manifest")
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if re.match(r"^\s*-\s+id:", lines[j]) or re.match(r"^\S", lines[j]):
            end = j
            break
    return start, end


def _validated_write(path: Path, new_text: str, check) -> Manifest:
    backup = path.with_suffix(".yaml.bak")
    shutil.copyfile(path, backup)
    try:
        path.write_text(new_text, encoding="utf-8")
        manifest = Manifest(path)
        if not check(manifest):
            raise ManifestEditError("edit did not have the intended effect")
        return manifest
    except Exception:
        shutil.copyfile(backup, path)
        raise
    finally:
        backup.unlink(missing_ok=True)


def set_ingest(doc_id: str, value: bool, path: Path = MANIFEST_PATH) -> Manifest:
    with _lock:
        manifest = Manifest(path)
        doc = manifest.get(doc_id)
        if doc is None:
            raise ManifestEditError(f"unknown document '{doc_id}'")
        if doc.access == "restricted" or doc.external_ai_processing != "allowed":
            raise ManifestEditError("This document is not authorized for external AI processing. Authorization "
                                    "must be recorded by the data owner in config/documents.yaml; it cannot be "
                                    "granted from the web interface.")
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines(keepends=True)
        start, end = _block_span(lines, doc_id)
        for i in range(start, end):
            if re.match(r"^\s+ingest:\s*", lines[i]):
                indent = re.match(r"^(\s+)", lines[i]).group(1)
                lines[i] = f"{indent}ingest: {'true' if value else 'false'}\n"
                break
        else:
            raise ManifestEditError("no 'ingest' field in this document's entry")
        return _validated_write(path, "".join(lines), lambda m: m.get(doc_id).ingest is value)


def register_document(entry: dict, path: Path = MANIFEST_PATH) -> Manifest:
    """Append a new document entry (already validated by the caller)."""
    with _lock:
        manifest = Manifest(path)
        if manifest.get(entry["id"]):
            raise ManifestEditError(f"document id '{entry['id']}' already exists")
        block = yaml.safe_dump([entry], allow_unicode=True, sort_keys=False, width=110)
        block = "".join("  " + ln if ln.strip() else ln for ln in block.splitlines(keepends=True))
        text = path.read_text(encoding="utf-8")
        if not text.endswith("\n"):
            text += "\n"
        text += "\n  # ------------------------------------------- uploaded via the web administration\n" + block
        return _validated_write(path, text, lambda m: m.get(entry["id"]) is not None)
