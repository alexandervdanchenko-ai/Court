"""Offline, settings-only import into a NEW isolated commercial test profile.

Developer utility; run locally with the commercial source/build configuration.
Never point this tool at the working database. No HTTP, browser, or account calls.
"""
import argparse
import base64
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile

from . import build_config, secretstore
from .paths import validate_commercial_home, ProfilePathError


class SettingsImportError(RuntimeError):
    """User-facing text contains no credential or source value."""


ROOT_NAME = "CourtMonitor-commercial-import"
DB_NAME = "court_monitor.db"
SIDECARS = ("-wal", "-shm", "-journal")
MAX_VALUE = 32_768
THEMES = frozenset(("burgundy", "navy", "orange", "graphite_red", "tech_blue", "brand", "modern",
                    "space", "future", "matrix", "gold", "macos", "xp", "win98", "aero", "norton",
                    "graphite", "contrast", "standard"))
BOOL = frozenset(("0", "1"))
# Values must be exact bounded enums; no paths, URLs, custom text or identifiers.
PREFERENCES = {
    "theme": THEMES,
    "toolbar_labels": BOOL,
    "economy_mode": BOOL,
    "close_to_tray": BOOL,
    "browser": frozenset(("ego", "chrome", "edge", "firefox", "system")),
    "browser_engine": frozenset(("ego", "chrome")),
}
# No automatic actions are carried over, even if source enabled them.
DISABLED = {
    "check_times": "", "summary_enabled": "0", "tg_client_notify": "0", "tray_notify": "0",
    "notify_windows": "0", "auto_chain": "0", "auto_update": "0", "auto_install": "0",
    "gas_enabled": "0", "gas_autologin": "0", "mos_lk_enabled": "0", "phonebook_enabled": "0",
    "caldav_enabled": "0", "cal_feed_enabled": "0", "cal_feed_commercial_enabled": "0",
    "mobile_gist_enabled": "0", "wifi_enabled": "0", "tg_sync_enabled": "0", "web_enabled": "0",
    "block_portals": "0", "block_writs": "0", "block_phonebook": "0", "block_sync": "0",
    "block_consultant": "0", "block_ai": "0", "diag_send": "0", "calendar_widget_visible": "0",
}
# Each credential group is explicit; fixed approved destination only. No token
# from a custom endpoint/proxy, no saved cookies, TOTP or shared master key.
GROUPS = {
    "esia": ("esia_login", "esia_password", None, ()),
    "consultant": ("cons_login", "cons_password", "cons_host", ("", "consapi01.consultant.ru:443")),
    "caldav": ("caldav_user", "caldav_password", "caldav_url", ("", "https://caldav.icloud.com/", "https://caldav.icloud.com")),
    "ai-anthropic": (None, "ai_key_anthropic", "ai_base_anthropic", ("", "https://api.anthropic.com")),
    "ai-deepseek": (None, "ai_key_deepseek", "ai_base_deepseek", ("", "https://api.deepseek.com")),
    "ai-openrouter": (None, "ai_key_openrouter", "ai_base_openrouter", ("", "https://openrouter.ai/api/v1")),
}


def _require_windows():
    if os.name != "nt" or not secretstore.available():
        raise SettingsImportError("Импорт выполняется только локально в Windows под исходным пользователем.")


def _path_kind(path, *, directory):
    try:
        info = path.lstat()
    except OSError:
        raise SettingsImportError("Файл или папка импорта недоступны.") from None
    if (getattr(info, "st_file_attributes", 0) & 0x400
            or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
            or (not directory and info.st_nlink != 1)):
        raise SettingsImportError("Ссылки, общие файлы и неподходящие типы файлов запрещены.")
    return info


def _local_root():
    """Fixed local work area outside both active program/install directories."""
    raw = os.environ.get("LOCALAPPDATA")
    if not raw:
        raise SettingsImportError("LOCALAPPDATA недоступна.")
    base = Path(raw)
    if not base.is_absolute() or os.path.normcase(str(base.resolve())) != os.path.normcase(str(base.absolute())):
        raise SettingsImportError("LOCALAPPDATA должна быть локальной папкой без перенаправления.")
    import ctypes
    from ctypes import wintypes
    drive_type = ctypes.windll.kernel32.GetDriveTypeW
    drive_type.argtypes, drive_type.restype = [wintypes.LPCWSTR], wintypes.UINT
    if drive_type(str(base.anchor)) != 3:  # DRIVE_FIXED
        raise SettingsImportError("Импорт разрешён только на локальном несъёмном диске.")
    for name in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer", "DROPBOX", "YANDEX_DISK"):
        cloud = os.environ.get(name)
        if cloud:
            try:
                base.resolve().relative_to(Path(cloud).resolve())
            except ValueError:
                continue
            raise SettingsImportError("Облачная рабочая папка для импорта запрещена.")
    root = base / ROOT_NAME
    _path_kind(root, directory=True)
    return root


def _inputs(source, destination):
    _require_windows()
    if not build_config.COMMERCIAL_BUILD:
        raise SettingsImportError("Нужна коммерческая конфигурация утилиты, не исходная рабочая версия.")
    if build_config.LOCAL_PREVIEW_BUILD:
        raise SettingsImportError("Локальное превью не принимает реальные настройки или учётные данные.")
    root = _local_root()
    src_dir, dest_dir = root / "source", root / "profiles"
    _path_kind(src_dir, directory=True)
    _path_kind(dest_dir, directory=True)
    source, destination = Path(source), Path(destination)
    # Exact expected parents: no traversal, no alternate shared profile.
    for p, expected in ((source, src_dir), (destination, dest_dir)):
        if (not p.is_absolute()
                or os.path.normcase(str(p.parent.absolute())) != os.path.normcase(str(expected.absolute()))
                or os.path.normcase(str(p.parent.resolve())) != os.path.normcase(str(expected.absolute()))):
            raise SettingsImportError("Используйте отдельные source и profiles внутри локальной папки импорта.")
    if not re.fullmatch(r"court_monitor_.+\.db", source.name, re.IGNORECASE):
        raise SettingsImportError("Выберите отдельную резервную копию CourtMonitor, не court_monitor.db.")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", destination.name):
        raise SettingsImportError("Имя нового профиля: латинские буквы, цифры, дефис или подчёркивание.")
    if destination.exists() or destination.is_symlink():
        raise SettingsImportError("Профиль назначения уже существует; выберите новое имя.")
    _path_kind(source, directory=False)
    for suffix in SIDECARS:
        p = source.with_name(source.name + suffix)
        if p.exists() or p.is_symlink():
            raise SettingsImportError("У файла копии есть SQLite-журнал; используйте завершённую резервную копию.")
    try:
        validate_commercial_home(src_dir)
        validate_commercial_home(destination)
    except ProfilePathError:
        raise SettingsImportError("Папка импорта не изолирована от рабочей версии.") from None
    return source, destination


def _read_setting(conn, key):
    # No SELECT * and no reading case records. Duplicates/malformed entries fail.
    rows = conn.execute("SELECT value FROM settings WHERE key=? LIMIT 2", (key,)).fetchall()
    if not rows:
        return ""
    if len(rows) != 1 or not isinstance(rows[0][0], str) or len(rows[0][0]) > MAX_VALUE:
        raise SettingsImportError("В резервной копии недопустимое значение настройки.")
    return rows[0][0]


def _protected_format(raw):
    if not isinstance(raw, str) or not raw.startswith(secretstore.PREFIX):
        return False
    try:
        return bool(base64.b64decode(raw[len(secretstore.PREFIX):], validate=True))
    except (ValueError, TypeError):
        return False


def _credentials_ready(conn, group):
    login_key, key, endpoint, allowed = GROUPS[group]
    if endpoint and _read_setting(conn, endpoint).strip().rstrip("/") not in {v.rstrip("/") for v in allowed}:
        return False
    if group.startswith("ai-") and _read_setting(conn, "ai_proxy").strip():
        return False
    if login_key:
        login = _read_setting(conn, login_key).strip()
        if not login or len(login) > 512 or any(ord(c) < 32 for c in login):
            return False
    return _protected_format(_read_setting(conn, key))


def _extract(conn, groups):
    """Return bounded harmless preferences and names/status only, no raw values in report."""
    if len(groups) != len(set(groups)) or any(group not in GROUPS for group in groups):
        raise SettingsImportError("Выберите поддерживаемые группы учётных данных.")
    prefs = {}
    for key, allowed in PREFERENCES.items():
        value = _read_setting(conn, key)
        if value in allowed:
            prefs[key] = value
    available = {group: _credentials_ready(conn, group) for group in groups}
    return prefs, available


def _reencrypt(raw):
    """The public DPAPI wrapper passes non-prefixed input through, so validate
    beforehand and verify re-encryption. Never log either plaintext/ciphertext.
    """
    if not secretstore.available() or not _protected_format(raw):
        raise SettingsImportError("Учётные данные нужно ввести вручную.")
    plain = secretstore.unprotect(raw)
    if not isinstance(plain, str) or not plain or plain.startswith(secretstore.PREFIX):
        raise SettingsImportError("DPAPI не расшифровала выбранные данные; введите их вручную.")
    try:
        protected = secretstore.protect(plain)
        if not _protected_format(protected) or secretstore.unprotect(protected) != plain:
            raise SettingsImportError("DPAPI не подтвердила защищённое сохранение.")
        return protected
    except (OSError, ValueError):
        raise SettingsImportError("DPAPI не подтвердила защищённое сохранение.") from None
    finally:
        del plain


def _read_selected(conn, groups, prefs):
    result = dict(prefs)
    for group in groups:
        if not _credentials_ready(conn, group):
            raise SettingsImportError("Выбранная группа недоступна; отмените её выбор или введите данные вручную.")
        login_key, key, _, _ = GROUPS[group]
        if login_key:
            result[login_key] = _read_setting(conn, login_key).strip()
        result[key] = _reencrypt(_read_setting(conn, key))
        if group == "caldav":
            result["caldav_calendar"] = "CourtMonitor — коммерческий тест"
    # Preserve user-selected appearance/browser after first-start migration.
    if "theme" in prefs:
        result["theme_burgundy_switched"] = "1"
    if "browser" in prefs or "browser_engine" in prefs:
        result["ego_switched"] = "1"
    result.update(DISABLED)
    return result


def _identity(p):
    info = _path_kind(p, directory=False)
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def _inspect(source, groups, *, apply=False):
    from .backup import _validate
    before = _identity(source)
    # Immutable read-only deliberately refuses WAL/SHM sidecars in _inputs.
    # No database migrations, secretstore.migrate, journal or source writes.
    with closing(sqlite3.connect(source.absolute().as_uri() + "?mode=ro&immutable=1", uri=True, timeout=1)) as conn:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
        _validate(conn, full=False)
        # Reject a commercial source rather than copying its identity/session.
        for key in ("account_session_token", "account_email", "commercial_profile_owner_v1", "personal_relay_bundle"):
            if conn.execute("SELECT 1 FROM settings WHERE key=? AND value IS NOT NULL AND value<>\'\' LIMIT 1", (key,)).fetchone():
                raise SettingsImportError("Выбрана не исходная личная резервная копия.")
        prefs, available = _extract(conn, groups)
        vals = None
        if apply:
            if not all(available.values()):
                raise SettingsImportError("Не все выбранные группы подходят для безопасного импорта.")
            vals = _read_selected(conn, groups, prefs)
    if _identity(source) != before or any(source.with_name(source.name + suffix).exists() for suffix in SIDECARS):
        raise SettingsImportError("Файл копии изменился во время проверки.")
    return {"preferences": sorted(prefs), "credentials": available, "automatic_actions_disabled": True}, vals


def _publish(source, destination, values):
    """Prepare a fresh DB in a private sibling, then no-overwrite rename on Windows."""
    from .db import Database
    # Second path validation immediately before creating anything.
    _, destination = _inputs(source, destination)
    work = Path(tempfile.mkdtemp(prefix=".import-", dir=destination.parent))
    db = None
    try:
        db = Database(work / DB_NAME)
        # No source table is copied. Fresh seeded schema only; one transaction.
        with db.conn:
            db.conn.executemany("INSERT INTO settings(key,value) VALUES (?,?) "
                                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                                values.items())
            if (db.conn.execute("SELECT 1 FROM cases LIMIT 1").fetchone()
                    or db.conn.execute("SELECT 1 FROM license_state LIMIT 1").fetchone()
                    or db.conn.execute("SELECT 1 FROM personal_active_ops LIMIT 1").fetchone()):
                raise SettingsImportError("Профиль назначения не новый.")
        db.conn.close()
        db = None
        if any((work / (DB_NAME + suffix)).exists() for suffix in SIDECARS):
            raise SettingsImportError("Свежая база не закрылась полностью; импорт не выполнен.")
        _inputs(source, destination)
        # os.rename on Windows fails if destination exists. No os.replace, no
        # deletion of destination or source; publication is same-volume.
        os.rename(work, destination)
    except BaseException:
        if db is not None:
            db.conn.close()
        shutil.rmtree(work, ignore_errors=True)  # only our private staging directory
        raise


def import_settings(source, destination, *, groups=(), apply=False, source_is_copy=False):
    if not source_is_copy:
        raise SettingsImportError("Подтвердите, что выбран завершённый файл резервной копии, а не работающая база.")
    try:
        source, destination = _inputs(source, destination)
        report, values = _inspect(source, tuple(groups), apply=apply)
        if apply:
            _publish(source, destination, values)
        return {"mode": "applied" if apply else "dry-run", **report}
    except SettingsImportError:
        raise
    except (OSError, ValueError, sqlite3.Error):
        raise SettingsImportError("Импорт не выполнен: ошибка файла, структуры или защищённого хранилища.") from None


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # Invalid command-line values may be pasted secrets; never echo them.
        self.print_usage()
        self.exit(2, "Неверные параметры импорта. Используйте --help.\n")


def main(argv=None):
    parser = _Parser(description="Локальный импорт только настроек в новый коммерческий тестовый профиль.")
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--destination", required=True, type=Path)
    parser.add_argument("--source-is-copy", action="store_true")
    parser.add_argument("--credentials", action="append", choices=sorted(GROUPS), default=[])
    parser.add_argument("--apply", action="store_true", help="Без этого флага только проверка, без расшифровки и записей.")
    args = parser.parse_args(argv)
    try:
        report = import_settings(args.source, args.destination, groups=args.credentials, apply=args.apply,
                                 source_is_copy=args.source_is_copy)
    except Exception as exc:
        # Never print arbitrary exception strings: third-party DPAPI/SQLite
        # errors may contain settings or file paths.
        print(str(exc) if isinstance(exc, SettingsImportError) else "Импорт не выполнен.")
        return 2
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
