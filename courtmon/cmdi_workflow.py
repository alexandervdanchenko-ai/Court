"""Explicit local CMDI workflow for one selected inventory PDF.

No folder enumeration, live inventory writes, registry, OCR or network.
This is a synthetic-test candidate, not an installed application integration.
"""
import copy
from pathlib import Path

from . import cmdi_inventory as inventory
from . import cmdi_storage_policy as storage
from .casefile_page_cache import extract_pdf_pages_cached, PdfSourceMismatchError
from .casefiles import PdfPageExtractionError


class PreviewWorkflowError(ValueError):
    """Fixed diagnostic only; excludes document paths and contents."""


def select_pdf_record(files, key):
    """Validate exact existing metadata and copy just the selected record."""
    try:
        # Exact match and Windows alias checks happen in the existing adapter.
        view = inventory.view_document_status(files, key)
        if view["state"] == "hash_required":
            raise PreviewWorkflowError("У выбранной записи нет подтверждённого хеша.")
        if Path(key).suffix.lower() != ".pdf":
            raise PreviewWorkflowError("Выберите PDF из существующей описи.")
        return {key: copy.deepcopy(dict(files[key]))}
    except PreviewWorkflowError:
        raise
    except (inventory.InventoryLinkError, TypeError, ValueError, LookupError):
        raise PreviewWorkflowError("Не удалось однозначно выбрать документ из описи.") from None


def prepare_pdf_preview(files, key, *, case_root, profile_root, cache_dir, enabled=False):
    """Explicitly process exactly one known local PDF, return metadata in memory.

    The expected SHA is verified by the protected cache before parsing the
    document or accessing any cache entry. The case root is not the cache.
    """
    if enabled is not True:
        raise PreviewWorkflowError("Локальная обработка не включена.")
    selected = select_pdf_record(files, key)
    expected = selected[key]["sha256"]
    try:
        case, case_identity = storage._local_directory(case_root)
        profile, _ = storage._local_directory(profile_root)
        storage._local_volume(case)
        if case == Path(case.anchor) or case.is_relative_to(profile) or profile.is_relative_to(case):
            raise PreviewWorkflowError("Папка материалов и профиль кэша должны быть отдельными.")
        source = case.joinpath(*key.split("/"))
        # Key has already passed strict relative-path/ADS validation.
        if not source.is_relative_to(case) or source == case:
            raise PreviewWorkflowError("Выбранный документ вне папки материалов.")
        storage._local_directory(source.parent)
        storage._regular_file(source)
        result = extract_pdf_pages_cached(source, cache_dir, profile_root=profile,
                                          enabled=True, expected_source_sha256=expected)
        _, after_identity = storage._local_directory(case)
        if after_identity != case_identity:
            raise PreviewWorkflowError("Папка материалов изменилась во время обработки.")
        return inventory.link_pdf_result(selected, key, result)
    except PreviewWorkflowError:
        raise
    except PdfSourceMismatchError:
        raise PreviewWorkflowError("Документ изменился. Обновите опись перед повтором.") from None
    except (storage.StoragePolicyError, PdfPageExtractionError, inventory.InventoryLinkError, OSError, ValueError, TypeError):
        raise PreviewWorkflowError("Не удалось безопасно обработать выбранный PDF.") from None
