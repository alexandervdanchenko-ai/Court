"""Явный локальный кэш текстового слоя PDF. Никаких фоновых работ.

Корень должен быть существующей приватной папкой, выбранной вызывающей
стороной (не папкой программы и не общедоступной/облачной папкой).
Файлы кэша содержат извлечённый текст и не зашифрованы. UI, синхронизация,
разграничение ACL и политика хранения ещё не подключены.
"""
import hashlib
import json
import os
import stat
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from .casefiles import PdfPageText, PdfPageExtractionError, _extract_pdf_stream


EXTRACTOR_VERSION = "pdf-text-layer-v1"
SCHEMA_VERSION = 1
MAX_CACHE_BYTES = 32 * 1024 * 1024


class PdfCacheError(PdfPageExtractionError):
    """Безопасный сбой кэша без локального пути и содержимого дела."""


@dataclass(frozen=True)
class PdfPageCacheResult:
    pages: tuple[PdfPageText, ...]
    source_sha256: str
    extractor_version: str
    cache_hit: bool
    cache_written: bool


def _is_reparse(st):
    return stat.S_ISLNK(st.st_mode) or bool(
        getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def _identity(st):
    return st.st_dev, st.st_ino


def _fingerprint(st):
    # Windows fstat() reports creation/change time differently from lstat().
    # Compare stable volume/file ID, size and mtime; SHA protects the contents.
    return _identity(st), st.st_size, st.st_mtime_ns, (None if os.name == "nt" else st.st_ctime_ns)


def _checked_dir(path):
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts or str(path.anchor).startswith("\\\\"):
        raise PdfCacheError("Требуется абсолютная локальная папка кэша без переходов")
    # Не разрешаем симлинки/Windows junction и облачные reparse placeholders
    # в каком-либо компоненте. Не используем resolve() до проверки.
    for parent in (*reversed(path.parents), path):
        st = parent.lstat()
        if _is_reparse(st) or not stat.S_ISDIR(st.st_mode):
            raise PdfCacheError("Недопустимая папка кэша или переход")
    return path, _identity(path.lstat())


def _check_same_dir(root, identity):
    path, current = _checked_dir(root)
    if current != identity:
        raise PdfCacheError("Папка кэша изменена")
    return path


def _checked_regular(path, *, one_link=False):
    st = path.lstat()
    if _is_reparse(st) or not stat.S_ISREG(st.st_mode) or (one_link and st.st_nlink != 1):
        raise PdfCacheError("Недопустимый файл или переход")
    return st


def _open_checked(path, *, one_link=False):
    before = _checked_regular(path, one_link=one_link)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        actual = os.fstat(fd)
        after = _checked_regular(path, one_link=one_link)
        if _fingerprint(before) != _fingerprint(actual) or _fingerprint(after) != _fingerprint(actual):
            raise PdfCacheError("Файл изменился перед чтением")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def _hash_stream(stream, max_bytes):
    stream.seek(0)
    digest = hashlib.sha256()
    size = 0
    while True:
        chunk = stream.read(1024 * 1024)
        if not chunk:
            break
        size += len(chunk)
        if size > max_bytes:
            raise PdfCacheError("Превышен лимит размера PDF")
        digest.update(chunk)
    return digest.hexdigest()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _version():
    import pypdf

    # Изменение движка или алгоритма не должно использовать старый результат.
    return f"{EXTRACTOR_VERSION}|pypdf:{pypdf.__version__}"


def _cache_path(root, source_sha, version):
    prefix = hashlib.sha256(version.encode("utf-8")).hexdigest()
    return root / f"{source_sha}-{prefix}.json"


def _payload(pages, source_sha, version):
    return {"schema": SCHEMA_VERSION, "source_sha256": source_sha, "extractor": version,
            "pages": [asdict(page) for page in pages]}


def _encode(pages, source_sha, version):
    payload = _payload(pages, source_sha, version)
    return _canonical({"payload": payload, "sha256": hashlib.sha256(_canonical(payload)).hexdigest()})


def _decode(raw, source_sha, version):
    try:
        wrapper = json.loads(raw.decode("utf-8"))
        if type(wrapper) is not dict or set(wrapper) != {"payload", "sha256"}:
            return None
        payload = wrapper["payload"]
        if type(payload) is not dict or set(payload) != {"schema", "source_sha256", "extractor", "pages"}:
            return None
        if type(payload["schema"]) is not int or payload["schema"] != SCHEMA_VERSION:
            return None
        if payload["source_sha256"] != source_sha or payload["extractor"] != version:
            return None
        if hashlib.sha256(_canonical(payload)).hexdigest() != wrapper["sha256"]:
            return None
        if type(payload["pages"]) is not list:
            return None
        pages = []
        for n, value in enumerate(payload["pages"], 1):
            if type(value) is not dict or set(value) != {"page", "status", "text"}:
                return None
            if type(value["page"]) is not int or value["page"] != n or type(value["text"]) is not str:
                return None
            if value["status"] == "text_layer":
                if not value["text"].strip():
                    return None
            elif value["status"] == "needs_ocr":
                if value["text"].strip():
                    return None
            else:
                return None
            pages.append(PdfPageText(n, value["status"], value["text"]))
        return tuple(pages)
    except (ValueError, TypeError, RecursionError, UnicodeError):
        return None


def _read_cache(target, root, identity, source_sha, version):
    _check_same_dir(root, identity)
    try:
        with _open_checked(target, one_link=True) as stream:
            if os.fstat(stream.fileno()).st_size > MAX_CACHE_BYTES:
                return None
            raw = stream.read(MAX_CACHE_BYTES + 1)
            if len(raw) > MAX_CACHE_BYTES:
                return None
        _check_same_dir(root, identity)
    except FileNotFoundError:
        return None
    return _decode(raw, source_sha, version)


def _write_cache(target, root, identity, raw):
    if len(raw) > MAX_CACHE_BYTES:
        return False
    _check_same_dir(root, identity)
    fd, temp_name = tempfile.mkstemp(prefix=".pdfcache-", suffix=".tmp", dir=root)
    temp = Path(temp_name)
    # Own unique temp file only; never remove a file by wildcard.
    own_identity = _identity(os.fstat(fd))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        _check_same_dir(root, identity)
        try:
            _checked_regular(target, one_link=True)
        except FileNotFoundError:
            pass
        if _identity(_checked_regular(temp, one_link=True)) != own_identity:
            raise PdfCacheError("Временный файл кэша изменён")
        os.replace(temp, target)
        return True
    finally:
        try:
            _check_same_dir(root, identity)
            if _identity(_checked_regular(temp, one_link=True)) == own_identity:
                temp.unlink()
        except (FileNotFoundError, PdfCacheError, OSError):
            pass


def _source_is_unchanged(path, stream, fingerprint):
    try:
        same = (_fingerprint(os.fstat(stream.fileno())) == fingerprint
                and _fingerprint(_checked_regular(path)) == fingerprint)
    except OSError:
        same = False
    if not same:
        raise PdfCacheError("PDF изменился во время обработки; повторите позже")


def extract_pdf_pages_cached(path, cache_dir, *, max_bytes=100 * 1024 * 1024, max_pages=2000):
    """Явное чтение с кэшем по SHA-256 исходника и версии извлечения.

    Сбой одной страницы не кэшируется, чтобы повторная попытка могла помочь.
    Повреждённая запись пересчитывается; переходы, небезопасные пути, изменение
    исходника и невозможность атомарной записи не маскируются как успех.
    """
    if type(max_bytes) is not int or max_bytes <= 0 or type(max_pages) is not int or max_pages <= 0:
        raise ValueError("Лимиты должны быть положительными целыми числами")
    path = Path(path)
    if path.suffix.lower() != ".pdf":
        raise PdfCacheError("Ожидается PDF")
    try:
        root, identity = _checked_dir(cache_dir)
        source_parent, source_parent_identity = _checked_dir(path.parent)
        version = _version()
        with _open_checked(path) as stream:
            initial = _fingerprint(os.fstat(stream.fileno()))
            if initial[1] > max_bytes:
                raise PdfCacheError("Превышен лимит размера PDF")
            source_sha = _hash_stream(stream, max_bytes)
            _check_same_dir(source_parent, source_parent_identity)
            _source_is_unchanged(path, stream, initial)
            target = _cache_path(root, source_sha, version)
            pages = _read_cache(target, root, identity, source_sha, version)
            if pages is not None:
                if _hash_stream(stream, max_bytes) != source_sha:
                    raise PdfCacheError("PDF изменился во время обработки; повторите позже")
                _check_same_dir(source_parent, source_parent_identity)
                _source_is_unchanged(path, stream, initial)
                if len(pages) > max_pages:
                    raise PdfCacheError("Превышен лимит количества страниц PDF")
                return PdfPageCacheResult(pages, source_sha, version, True, False)
            pages = _extract_pdf_stream(stream, max_pages)
            if _hash_stream(stream, max_bytes) != source_sha:
                raise PdfCacheError("PDF изменился во время обработки; повторите позже")
            _check_same_dir(source_parent, source_parent_identity)
            _source_is_unchanged(path, stream, initial)
            written = False
            if (all(page.status != "extraction_error" for page in pages)
                    and sum(len(page.text) for page in pages) <= MAX_CACHE_BYTES):
                written = _write_cache(target, root, identity, _encode(pages, source_sha, version))
            return PdfPageCacheResult(pages, source_sha, version, False, written)
    except PdfPageExtractionError:
        raise
    except Exception:
        raise PdfCacheError("Не удалось безопасно прочитать PDF или записать кэш") from None
