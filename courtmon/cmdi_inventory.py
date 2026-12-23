"""Pure CMDI metadata adapter for the existing inbox inventory.

The caller supplies the existing {relative_path: record} mapping. There is
no second inventory, file/DB I/O, OCR, network, or background task. This
module does not write into the existing (possibly synchronized) inventory.
"""
import copy
import re
from collections.abc import Mapping

from .casefile_page_cache import PdfPageCacheResult
from .casefiles import PdfPageText


_SHA = re.compile(r"[0-9a-f]{64}\Z")
_VERSION = re.compile(r"[A-Za-z0-9._+|:-]{1,128}\Z")
_PAGE_STATES = frozenset({"text_layer", "needs_ocr", "extraction_error"})
SCHEMA_VERSION = 1
AUTO_FIELD = "cmdi"
MANUAL_FIELD = "cmdi_manual_by_sha"


class InventoryLinkError(ValueError):
    """Fixed diagnostic only; not a document path, hash or personal label."""


def _digest(value):
    return type(value) is str and _SHA.fullmatch(value) is not None


def _version(value):
    return type(value) is str and _VERSION.fullmatch(value) is not None


def _path_key(key):
    if (type(key) is not str or not key or key.startswith("/")
            or any(ord(char) < 32 or char in '\\<>:"|?*' for char in key)):
        raise InventoryLinkError("Exact inventory-relative path required")
    components = key.split("/")
    if any(part in ("", ".", "..") or part.endswith((" ", ".")) for part in components):
        raise InventoryLinkError("Invalid inventory-relative path")
    return key


def _record(files, key):
    key = _path_key(key)
    if not isinstance(files, Mapping):
        raise InventoryLinkError("Inventory mapping required")
    # Match exact inventory key, never filename suffix or first same hash.
    if key not in files:
        raise InventoryLinkError("Selected document is not in the inventory")
    # The Windows inventory is case-insensitive. Ambiguous case aliases
    # must not silently bind to one document.
    if sum(type(other) is str and other.casefold() == key.casefold() for other in files) != 1:
        raise InventoryLinkError("Ambiguous inventory path")
    rec = files[key]
    if not isinstance(rec, Mapping):
        raise InventoryLinkError("Invalid inventory record")
    return rec


def _label(value):
    return (type(value) is str and bool(value.strip()) and len(value) <= 200
            and all(ord(char) >= 32 for char in value))


def _flags(result):
    if (type(result.cache_hit) is not bool or type(result.cache_written) is not bool
            or (result.cache_hit and result.cache_written)):
        raise InventoryLinkError("Inconsistent extraction cache metadata")
    return result.cache_hit or result.cache_written


def _auto_record(result):
    if (type(result) is not PdfPageCacheResult or not _digest(result.source_sha256)
            or not _version(result.extractor_version) or type(result.pages) is not tuple):
        raise InventoryLinkError("Invalid extraction result")
    observed = _flags(result)
    pages = []
    for n, page in enumerate(result.pages, 1):
        if (type(page) is not PdfPageText or type(page.page) is not int or page.page != n
                or type(page.status) is not str or page.status not in _PAGE_STATES
                or type(page.text) is not str):
            raise InventoryLinkError("Invalid extracted page sequence")
        if ((page.status == "text_layer" and not page.text.strip())
                or (page.status == "needs_ocr" and page.text.strip())
                or (page.status == "extraction_error" and (page.text or observed))):
            raise InventoryLinkError("Inconsistent extracted page status")
        # Never store extracted text in the case inventory.
        pages.append({"page": n, "state": page.status})
    return {"schema": SCHEMA_VERSION, "source_sha256": result.source_sha256,
            "extractor_version": result.extractor_version,
            "cache_observed": observed, "pages": pages}


def _valid_auto(meta, source_sha):
    if (type(meta) is not dict or set(meta) != {
            "schema", "source_sha256", "extractor_version", "cache_observed", "pages"
            } or type(meta["schema"]) is not int or meta["schema"] != SCHEMA_VERSION
            or not _digest(source_sha) or meta["source_sha256"] != source_sha
            or not _version(meta["extractor_version"]) or type(meta["cache_observed"]) is not bool
            or type(meta["pages"]) is not list):
        return False
    for n, page in enumerate(meta["pages"], 1):
        if (type(page) is not dict or set(page) != {"page", "state"}
                or type(page["page"]) is not int or page["page"] != n
                or type(page["state"]) is not str or page["state"] not in _PAGE_STATES):
            return False
        if page["state"] == "extraction_error" and meta["cache_observed"]:
            return False
    return True


def _replacement(files, key, rec):
    updated = dict(files)
    updated[key] = rec
    return updated


def link_pdf_result(files, key, result):
    """Return a new inventory mapping; only the selected record is replaced."""
    rec = _record(files, key)
    auto = _auto_record(result)
    if not _digest(rec.get("sha256")):
        raise InventoryLinkError("Selected inventory record requires exact content hash")
    if rec["sha256"] != auto["source_sha256"]:
        raise InventoryLinkError("Document content changed; result is stale")
    updated = copy.deepcopy(dict(rec))
    # Manual labels and existing inventory fields remain untouched.
    updated[AUTO_FIELD] = auto
    return _replacement(files, key, updated)


def set_page_label(files, key, page, label):
    """Explicit local user label bound to content digest and page number."""
    rec = _record(files, key)
    digest = rec.get("sha256")
    auto = rec.get(AUTO_FIELD)
    if not _valid_auto(auto, digest):
        raise InventoryLinkError("Current page metadata required")
    if type(page) is not int or not 1 <= page <= len(auto["pages"]):
        raise InventoryLinkError("Selected page is not in the document")
    if not _label(label):
        raise InventoryLinkError("Invalid explicit page label")
    updated = copy.deepcopy(dict(rec))
    history = updated.setdefault(MANUAL_FIELD, {})
    if type(history) is not dict:
        raise InventoryLinkError("Invalid manual label history; refusing to overwrite")
    entries = history.setdefault(digest, {})
    if type(entries) is not dict:
        raise InventoryLinkError("Invalid manual label history; refusing to overwrite")
    entries[str(page)] = label
    return _replacement(files, key, updated)


def view_document_status(files, key):
    """Metadata-only list and totals for a future local UI; not a cache validity claim."""
    rec = _record(files, key)
    digest = rec.get("sha256")
    meta = rec.get(AUTO_FIELD)
    history = rec.get(MANUAL_FIELD, {})
    if type(history) is not dict:
        history = {}
    historical = sum(_digest(other) and other != digest for other in history)
    if not _digest(digest):
        return {"state": "hash_required", "pages": [], "historical_label_versions": historical}
    if not _valid_auto(meta, digest):
        return {"state": "pending", "pages": [], "historical_label_versions": historical}
    manual = history.get(digest, {})
    if type(manual) is not dict:
        manual = {}
    pages = []
    counts = {state: 0 for state in sorted(_PAGE_STATES)}
    for row in meta["pages"]:
        item = dict(row)
        counts[row["state"]] += 1
        label = manual.get(str(row["page"]))
        if _label(label):
            item["manual_label"] = label
        pages.append(item)
    if not pages:
        state = "empty_document"
    elif counts["extraction_error"]:
        state = "extraction_error"
    elif counts["needs_ocr"]:
        state = "needs_ocr"
    else:
        state = "text_layer"
    return {"state": state, "pages": pages, "counts": counts,
            "extractor_version": meta["extractor_version"],
            "cache_observed": meta["cache_observed"], "historical_label_versions": historical}


def retain_metadata_on_rescan(previous, scanned):
    """Pure same-record reconciliation for future inbox.inventory integration.

    The caller must positively identify the same inventory record (same
    exact path or explicitly verified move). Never choose by filename or
    hash internally. Automatic metadata survives only exact current digest;
    labels stay attached to their original digest, not a replaced document.
    """
    if not isinstance(previous, Mapping) or not isinstance(scanned, Mapping):
        raise InventoryLinkError("Inventory record required")
    updated = copy.deepcopy(dict(scanned))
    digest = updated.get("sha256")
    present = updated.get(AUTO_FIELD)
    old = previous.get(AUTO_FIELD)
    if not _valid_auto(present, digest):
        updated.pop(AUTO_FIELD, None)
        if previous.get("sha256") == digest and _valid_auto(old, digest):
            updated[AUTO_FIELD] = copy.deepcopy(old)
    # Merge histories conservatively and prefer an explicit current record
    # label in a conflict. Preserve older digest labels as historical only.
    old_manual = previous.get(MANUAL_FIELD)
    current_manual = updated.get(MANUAL_FIELD)
    if ((old_manual is not None and type(old_manual) is not dict)
            or (current_manual is not None and type(current_manual) is not dict)):
        raise InventoryLinkError("Invalid manual label history; refusing to overwrite")
    if old_manual is not None:
        merged = copy.deepcopy(old_manual)
        for sha, labels in (current_manual or {}).items():
            if sha not in merged:
                merged[sha] = copy.deepcopy(labels)
            elif type(merged[sha]) is dict and type(labels) is dict:
                merged[sha].update(copy.deepcopy(labels))
            elif merged[sha] != labels:
                raise InventoryLinkError("Conflicting manual label history")
        updated[MANUAL_FIELD] = merged
    return updated
