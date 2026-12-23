"""CLI for local structural form snapshots; never uses a network or browser."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PureWindowsPath
import stat
import sys

from .form_registry import SnapshotError, sanitize_snapshot

MAX_HTML_BYTES = 4_000_000
MAX_MANIFEST_BYTES = 128_000
MAX_OUTPUT_BYTES = 8_000_000


class CliError(ValueError):
    """Fixed diagnostic only; no filename, raw input, or underlying I/O error."""


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise CliError("Неверные параметры. Используйте --help.")


def _regular(st):
    # Reject symlinks/reparse points, pipes, devices, directories and sockets.
    return stat.S_ISREG(st.st_mode) and not (
        getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def _identity(st):
    return st.st_dev, st.st_ino


def _read_bounded(path: Path, limit: int) -> str:
    fd = None
    try:
        before = path.lstat()
        if not _regular(before) or before.st_size > limit:
            raise CliError("Входной файл не обычный файл или превышает лимит.")
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
        after = os.fstat(fd)
        if not _regular(after) or _identity(before) != _identity(after) or after.st_size > limit:
            raise CliError("Входной файл изменился или не соответствует ограничениям.")
        with os.fdopen(fd, "rb") as stream:
            fd = None  # Ownership transferred to stream.
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise CliError("Входной файл превышает лимит.")
        # Browser DOM copied to a UTF-8 editor may include a BOM.
        return data.decode("utf-8-sig")
    except CliError:
        raise
    except (OSError, UnicodeError, ValueError):
        raise CliError("Не удалось прочитать обычный UTF-8 файл.") from None
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CliError("Манифест содержит повторяющийся ключ.")
        result[key] = value
    return result


def _manifest(text: str) -> dict[str, list[str]]:
    try:
        value = json.loads(text, object_pairs_hook=_unique_pairs)
    except CliError:
        raise
    except (ValueError, RecursionError):
        raise CliError("Манифест не является корректным JSON.") from None
    if not isinstance(value, dict) or len(value) > 24:
        raise CliError("Манифест должен быть небольшим JSON-объектом.")
    for key, entries in value.items():
        if (not isinstance(key, str) or not isinstance(entries, list) or len(entries) > 500 or
                any(not isinstance(item, str) or len(item) > 160 for item in entries)):
            raise CliError("Манифест должен содержать только списки проверенных строк.")
    return value


def _write_new(path: Path, data: bytes) -> None:
    fd = None
    created = False
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                     | getattr(os, "O_BINARY", 0), 0o600)
        created = True
        with os.fdopen(fd, "wb") as stream:
            fd = None
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        raise CliError("Выходной файл уже существует. Выберите новое имя; перезапись запрещена.") from None
    except (OSError, ValueError):
        # Do not unlink on a race: a path could already have been replaced by
        # another process. Any partial file contains sanitized output only.
        if created:
            raise CliError("Запись не завершена. Проверьте неполный выходной файл и выберите новое имя.") from None
        raise CliError("Не удалось создать новый выходной файл.") from None
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def _local_name(path: Path):
    # Reject UNC/network syntax, Win32 device paths, alternate streams and
    # reserved device names, even on non-Windows test hosts.
    name = str(path)
    win = PureWindowsPath(name)
    if name.startswith(("//", "\\\\")) or win.drive.startswith("\\\\"):
        raise CliError("Используйте обычный локальный файл, не сетевой или системный путь.")
    parts = win.parts[1:] if win.anchor else win.parts
    reserved = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
        prefix + n for prefix in ("COM", "LPT") for n in "123456789¹²³"
    }
    for part in parts:
        if ":" in part or part.rstrip(" .").split(".", 1)[0].upper() in reserved:
            raise CliError("Системные имена и потоки файлов не поддерживаются.")


def run(input_path: Path, manifest_path: Path, output_path: Path) -> None:
    """Sanitize one local snapshot. All names are chosen by the local user."""
    for path in (input_path, manifest_path, output_path):
        _local_name(path)
    # Require explicit .html and .json names, no implicit input or output.
    if (input_path.suffix.lower() not in (".html", ".htm") or
            manifest_path.suffix.lower() != ".json" or
            output_path.suffix.lower() not in (".html", ".htm")):
        raise CliError("Укажите входной и выходной HTML-файлы, а также JSON-манифест.")
    reviewed = _manifest(_read_bounded(manifest_path, MAX_MANIFEST_BYTES))
    raw = _read_bounded(input_path, MAX_HTML_BYTES)
    try:
        cleaned = sanitize_snapshot(raw, reviewed).encode("utf-8")
    except (SnapshotError, UnicodeError, TypeError, RecursionError):
        raise CliError("Снимок или проверенный манифест не соответствует безопасному формату.") from None
    if len(cleaned) > MAX_OUTPUT_BYTES:
        raise CliError("Очищенный снимок превышает лимит.")
    _write_new(output_path, cleaned)


def main(argv=None) -> int:
    parser = _Parser(prog="python -m courtmon.form_snapshot_cli",
                     description="Офлайн-очистка структурного HTML; перед передачей проверьте результат вручную.")
    parser.add_argument("--input", type=Path, required=True, help="локальный исходный HTML")
    parser.add_argument("--manifest", type=Path, required=True, help="локальный JSON проверенных статических строк")
    parser.add_argument("--output", type=Path, required=True, help="новый локальный HTML (перезапись запрещена)")
    try:
        args = parser.parse_args(argv)
        run(args.input, args.manifest, args.output)
    except CliError as exc:
        # Only controlled error messages; no raw HTML, paths, or OS errors.
        print(str(exc), file=sys.stderr)
        return 2
    print("Очищенный HTML записан. Проверьте его в текстовом редакторе перед передачей.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
