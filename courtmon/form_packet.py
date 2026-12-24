"""Offline inventory for a user-selected filing. No portal access or submission."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys

from .form_snapshot_cli import (CliError, _Parser, _identity, _local_name,
                                _read_bounded, _regular, _unique_pairs, _write_new)

MAX_BYTES = 512 * 1024 * 1024  # Local resource budget, not a portal limit.
ROLES = {"main", "authority", "receipt", "exemption", "motion", "attachment"}


def _plan(raw):
    try:
        plan = json.loads(raw, object_pairs_hook=_unique_pairs)
    except (ValueError, RecursionError):
        raise CliError("Проверьте синтаксис и уникальность ключей описи.") from None
    if (not isinstance(plan, dict) or set(plan) != {"representative", "fee", "documents"}
            or type(plan["representative"]) is not bool
            or plan["fee"] not in ("none", "receipt", "exemption", "motion")
            or not isinstance(plan["documents"], list) or not 1 <= len(plan["documents"]) <= 100):
        raise CliError("Проверьте способ подачи, основание по пошлине и список документов.")
    roles, entries = [], []
    for i, doc in enumerate(plan["documents"], 1):
        if (not isinstance(doc, dict) or set(doc) not in ({"role", "file"}, {"role", "file", "signature"})
                or not isinstance(doc["role"], str) or doc["role"] not in ROLES):
            raise CliError(f"Документ № {i} — проверьте роль и состав полей.")
        roles.append(doc["role"])
        entries.append((f"Документ № {i}", doc["file"]))
        if "signature" in doc:
            entries.append((f"Подпись к документу № {i}", doc["signature"]))
    if roles.count("main") != 1:
        raise CliError("Укажите ровно один основной документ.")
    if plan["representative"] and "authority" not in roles:
        raise CliError("В описи отсутствует документ о полномочиях представителя.")
    if plan["fee"] != "none" and plan["fee"] not in roles:
        raise CliError("В описи отсутствует выбранный документ по госпошлине.")
    return entries


def _member(folder, name):
    if (not isinstance(name, str) or not name or name != name.strip()
            or name.endswith(".") or any(c in '/\\:*?"<>|' or ord(c) < 32 for c in name)
            or name.split(".", 1)[0].endswith(" ")):
        raise CliError("недопустимое имя файла")
    _local_name(Path(name))
    return folder / name


def _stamp(info):
    return _identity(info), info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _digest(path, remaining):
    before = path.lstat()
    if not _regular(before) or not before.st_size:
        raise CliError("пустой файл, ссылка или неподдерживаемый тип")
    if before.st_size > remaining:
        raise CliError("превышен общий лимит локальной проверки")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not _regular(opened) or _identity(opened) != _identity(before) or opened.st_size != before.st_size:
            raise CliError("файл заменён при открытии")
        digest = hashlib.sha256()
        left = opened.st_size
        while left:
            chunk = stream.read(min(left, 1024 * 1024))
            if not chunk:
                raise CliError("файл усечён")
            digest.update(chunk)
            left -= len(chunk)
        if stream.read(1) or _stamp(os.fstat(stream.fileno())) != _stamp(opened):
            raise CliError("файл изменён при чтении")
    return digest.hexdigest(), before


def _control_snapshot(path, limit):
    """Compare both contents and identity for the small inventory and proof."""
    try:
        before = _stamp(path.lstat())
        text = _read_bounded(path, limit)
        if _stamp(path.lstat()) != before:
            raise CliError("Служебный файл изменился при чтении.")
    except OSError:
        raise CliError("Опись или контрольный файл недоступен.") from None
    return text, before


def _scan(plan, record, *, draft=None):
    """Raise CliError on any discrepancy. Store only hashes, never document names."""
    _local_name(plan)
    if plan.suffix.lower() != ".json":
        raise CliError("Укажите опись в формате JSON.")
    proof = plan.with_suffix(".sha256")
    inventory = _control_snapshot(plan, 128000) if draft is None else None
    raw = inventory[0] if inventory is not None else draft
    entries = _plan(raw)
    reference = None if record else _control_snapshot(proof, 16000)
    expected = reference[0].splitlines() if reference is not None else []
    hashes = [hashlib.sha256(raw.encode("utf-8")).hexdigest()]
    if not record and (len(expected) != len(entries) + 1 or expected[0] != hashes[0]):
        raise CliError("Изменилась опись или повреждён контрольный файл.")
    seen, checked, errors = {}, [], []
    remaining = MAX_BYTES
    for index, (label, name) in enumerate(entries, 1):
        try:
            path = _member(plan.parent, name)
            if name.casefold() in (plan.name.casefold(), proof.name.casefold()):
                raise CliError("служебный файл включён в пакет")
            value, info = _digest(path, remaining)
            remaining -= info.st_size
            checked.append((label, path, _stamp(info)))
            if value in seen:
                raise CliError(f"совпадает по содержимому с позицией «{seen[value]}»")
            seen[value] = label
            hashes.append(value)
            if not record and expected[index] != value:
                raise CliError("содержимое изменилось после сверки")
        except CliError as exc:
            errors.append(f"{label} — {exc}.")
        except (OSError, ValueError):
            errors.append(f"{label} — файл отсутствует или недоступен.")
    for label, path, stamp in checked:
        try:
            if _stamp(path.lstat()) != stamp:
                errors.append(f"{label} — файл изменён до завершения проверки.")
        except OSError:
            errors.append(f"{label} — файл стал недоступен.")
    if errors:
        raise CliError("\n".join(errors))
    if inventory is not None and inventory != _control_snapshot(plan, 128000):
        raise CliError("Опись изменилась во время проверки.")
    if reference is not None and reference != _control_snapshot(proof, 16000):
        raise CliError("Контрольный файл изменился во время проверки.")
    return raw, tuple(hashes)


def preview(plan):
    """Snapshot for the GUI. No write and no claim of matching an earlier proof."""
    return _scan(plan, True)


def check(plan, record=False, *, reviewed=None):
    """Preserve CLI behavior and optionally bind the operation to a GUI preview."""
    raw, hashes = _scan(plan, record)
    if reviewed is not None and (raw, hashes) != reviewed:
        raise CliError("После просмотра изменилась опись или файл. Выберите опись заново.")
    if record:
        _write_new(plan.with_suffix(".sha256"), ("\n".join(hashes) + "\n").encode("ascii"))
    return len(hashes) - 1


def main(argv=None):
    parser = _Parser(prog="python -m courtmon.form_packet", description="Локальная сверка описи и контрольных сумм без отправки документов.")
    parser.add_argument("plan", type=Path, help="опись JSON")
    parser.add_argument("--record", action="store_true", help="сохранить контрольные суммы после ручной сверки")
    try:
        args = parser.parse_args(argv)
        count = check(args.plan, args.record)
    except CliError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print("Контрольные суммы сохранены." if args.record else "Состав и контрольные суммы совпадают.")
    print(f"Проверено файлов — {count}. Юридическое содержание и действительность подписей проверьте вручную.")
    return 0


def review_draft(plan, data, *, reviewed=None):
    """Scan in memory. Only an exact second pass may create a new inventory."""
    _member(plan.parent, plan.name)
    if not plan.stem.strip(" .") or plan.name.lower() == ".json":
        raise CliError("Введите имя описи.")
    raw = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    try:
        encoded = raw.encode("utf-8")
    except UnicodeError:
        raise CliError("Недопустимые символы в имени файла.") from None
    if len(encoded) > 128000:
        raise CliError("Слишком большая опись.")
    _local_name(plan)
    for path in (plan, plan.with_suffix(".sha256")):
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            raise CliError("Нет доступа к папке описи.") from None
        raise CliError("Опись или контрольный файл уже существует. Выберите другое имя.")
    snapshot = _scan(plan, True, draft=raw)
    if reviewed is not None:
        if reviewed != (plan, snapshot):
            raise CliError("После проверки изменились файлы или опись. Повторите проверку.")
        _write_new(plan, encoded)
    return plan, snapshot


if __name__ == "__main__":
    raise SystemExit(main())
