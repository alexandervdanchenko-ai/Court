"""Защитные меры: шифрование паролей и токенов в базе, границы файловых инструментов Claude, безопасное открытие
ссылок, коды доступа к боту, проверка обновлений, синхронизация настроек."""
import base64
import hashlib
import sys
from pathlib import Path

import pytest

from courtmon import browser as B
from courtmon import mcp_server as M
from courtmon import secretstore as SS
from courtmon import updater as U
from courtmon.db import Database


# ---------------------------------------------------------------- пароли и токены в базе
def _fake_dpapi(monkeypatch):
    """Имитация DPAPI вне Windows: обратимое преобразование, отличное от исходного текста."""
    monkeypatch.setattr(SS, "available", lambda: True)

    def call(name, data):
        return bytes(b ^ 0x5A for b in data)
    monkeypatch.setattr(SS, "_call", call)


def test_secret_keys():
    for k in ("esia_password", "esia_totp", "gh_token", "sync_key", "caldav_password", "ai_key_deepseek"):
        assert SS.is_secret(k)
    for k in ("tg_pair_code", "cases_dir", "rep_name", "browser_path"):
        assert not SS.is_secret(k)


def test_secrets_encrypted_at_rest(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    db = Database(tmp_path / "court_monitor.db")
    db.set_setting("esia_password", "старый-пароль")            # записан прежней версией открытым текстом
    db.conn.execute("UPDATE settings SET value = 'старый-пароль' WHERE key = 'esia_password'"); db.conn.commit()
    _fake_dpapi(monkeypatch)
    db2 = Database(tmp_path / "court_monitor.db")              # при запуске новой версии — шифруется
    raw = db2.conn.execute("SELECT value FROM settings WHERE key = 'esia_password'").fetchone()[0]
    assert raw.startswith(SS.PREFIX) and "старый" not in raw
    assert db2.get_setting("esia_password") == "старый-пароль"
    db2.set_setting("gh_token", "github_pat_секрет")
    raw = db2.conn.execute("SELECT value FROM settings WHERE key = 'gh_token'").fetchone()[0]
    assert raw.startswith(SS.PREFIX) and "секрет" not in raw
    assert db2.get_setting("gh_token") == "github_pat_секрет"
    db2.set_setting("rep_name", "Данченко А.В.")                # обычные настройки — без изменений
    assert db2.conn.execute("SELECT value FROM settings WHERE key = 'rep_name'").fetchone()[0] == "Данченко А.В."


def test_foreign_secret_is_empty(monkeypatch):
    """Копия базы с другого компьютера: расшифровать нельзя — пустое значение, а не мусор и не сбой."""
    monkeypatch.setattr(SS, "available", lambda: True)

    def fail(name, data):
        raise OSError("ключ другой учётной записи")
    monkeypatch.setattr(SS, "_call", fail)
    assert SS.unprotect(SS.PREFIX + base64.b64encode(b"x").decode()) == ""


# ---------------------------------------------------------------- инструменты Claude: файлы
def _mcp_db(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path / "app"))
    (tmp_path / "app").mkdir()
    db = Database(tmp_path / "app" / "court_monitor.db")
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    a = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-1/2026", "client": "Иванов",
                      "court_id": court, "monitored": 0, "folder": str(tmp_path / "Дела" / "Иванов")})
    (tmp_path / "Дела" / "Иванов").mkdir(parents=True)
    return db, a


def _call(db, name, **args):
    import json
    out = M.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}},
                   lambda: db)
    res = out["result"]
    text = res["content"][0]["text"]
    return (json.loads(text) if not res["isError"] else text), res["isError"]


def test_read_file_boundaries(tmp_path, monkeypatch):
    db, a = _mcp_db(tmp_path, monkeypatch)
    ok = tmp_path / "Дела" / "Иванов" / "иск.txt"; ok.write_text("исковое заявление", encoding="utf-8")
    t, err = _call(db, "read_file", path=str(ok))
    assert not err and "исковое" in t["text"]
    sibling = tmp_path / "Дела" / "Иванов-2"; sibling.mkdir()      # имя папки начинается так же — но это другая папка
    (sibling / "чужое.txt").write_text("не отсюда", encoding="utf-8")
    _msg, err = _call(db, "read_file", path=str(sibling / "чужое.txt"))
    assert err
    _msg, err = _call(db, "read_file", path=str(tmp_path / "app" / "court_monitor.db"))   # база с настройками
    assert err
    _msg, err = _call(db, "read_file", path=str(tmp_path / "Дела" / "Иванов" / ".." / ".." / "app" / "court_monitor.db"))
    assert err


def test_save_document_rejects_programs(tmp_path, monkeypatch):
    db, a = _mcp_db(tmp_path, monkeypatch)
    for fn in ("обновление.exe", "запуск.bat", "ярлык.lnk", "сценарий.ps1"):
        msg, err = _call(db, "save_document", case_id=a, filename=fn, base64=base64.b64encode(b"MZ").decode())
        assert err and "только документ" in msg
    assert not any(p.suffix in (".exe", ".bat", ".lnk", ".ps1") for p in (tmp_path / "Дела" / "Иванов").rglob("*"))
    r, err = _call(db, "export_calendar", path=str(tmp_path / "календарь.bat"))
    assert not err and r["saved"].endswith(".ics")


# ---------------------------------------------------------------- ссылки
def test_open_url_only_web(monkeypatch):
    started = []
    monkeypatch.setattr(B, "resolve", lambda db: ("/usr/bin/chrome", "Chrome"))
    monkeypatch.setattr(B.subprocess, "Popen", lambda args, **k: started.append(args))
    assert not B.open_url("--gpu-launcher=calc.exe")
    assert not B.open_url("file:///C:/Windows/System32/calc.exe")
    assert not B.open_url("javascript:alert(1)")
    assert not started
    assert B.open_url("https://mos-gorsud.ru/rs/lyublinskij")
    assert started[-1][-1] == "https://mos-gorsud.ru/rs/lyublinskij" and "--" in started[-1]


def test_open_link_blocks_programs_and_network_paths(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda u: opened.append(u.toString()) or True)
    assert not B.open_link(QUrl.fromLocalFile("/tmp/акт.exe"))
    assert not B.open_link(QUrl("file://server/share/акт.pdf"))
    assert not B.open_link(QUrl("javascript:alert(1)"))
    assert not B.open_link(QUrl.fromLocalFile("/tmp/акт.pdf"), allow_local=False)
    assert B.open_link(QUrl.fromLocalFile("/tmp/акт.pdf"))
    assert B.open_link(QUrl("tel:+74951234567"))
    assert len(opened) == 2


# ---------------------------------------------------------------- бот: коды доступа
def test_bot_codes_and_bruteforce(tmp_path, monkeypatch):
    from courtmon import bot as BT
    code = BT.new_code()
    assert len(code) == 12 and set(code) <= set(BT.CODE_ALPHABET)
    assert BT.norm_code(" abcd-efgh ") == "ABCDEFGH"
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    db = Database(tmp_path / "court_monitor.db")
    sent = []
    b = BT.Bot.__new__(BT.Bot)
    b.db, b._fails, b.username = db, {}, "test_bot"
    b.on_status = lambda s: None
    b.api = type("A", (), {"send": lambda self, cid, text, *a, **k: sent.append(text)})()
    db.set_setting("tg_pair_code", "PAIRCODE2345")
    chat = {"type": "private", "id": 5}
    for i in range(BT.FAIL_LIMIT):
        b.cmd_start(chat, {"id": 5, "first_name": "X"}, f"WRONG{i}")
    b.cmd_start(chat, {"id": 5, "first_name": "X"}, "paircode2345")      # верный код — но после перебора не принимается
    assert "Слишком много" in sent[-1] and db.tg_user(5) is None
    b.cmd_start({"type": "private", "id": 6}, {"id": 6, "first_name": "Владелец"}, "paircode2345")
    assert db.tg_user(6)["role"] == "owner" and db.get_setting("tg_pair_code") == ""


# ---------------------------------------------------------------- обновление
class _Resp:
    status_code = 200

    def __init__(self, data):
        self.data = data
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_content(self, n):
        yield self.data

    def json(self):
        return self.data


def test_update_digest_checked(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    exe = b"MZ" + b"\0" * 1_100_000
    monkeypatch.setattr(U.requests, "get", lambda *a, **k: _Resp(exe))
    good = {"build": 2, "download_url": "u", "size": len(exe), "sha256": hashlib.sha256(exe).hexdigest()}
    assert U.download(good).exists()
    with pytest.raises(U.UpdateError, match="Контрольная сумма"):
        U.download(dict(good, sha256="0" * 64))


def test_update_rejects_manual_upload(monkeypatch):
    rel = {"tag_name": "v1-build99", "assets": [{"name": "CourtMonitor.exe", "url": "a", "size": 5,
                                                 "uploader": {"login": "someone"}, "digest": "sha256:" + "ab" * 32}]}
    monkeypatch.setattr(U.requests, "get", lambda *a, **k: _Resp(rel))
    with pytest.raises(U.UpdateError, match="не сборкой"):
        U.latest()
    rel["assets"][0]["uploader"]["login"] = "github-actions[bot]"
    assert U.latest()["sha256"] == "ab" * 32


# ---------------------------------------------------------------- синхронизация: личные настройки
def test_sync_cannot_touch_private_settings(tmp_path, monkeypatch):
    from courtmon import sync as SY
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    db = Database(tmp_path / "court_monitor.db")
    db.set_setting("browser_path", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    rid = db.conn.execute("SELECT rowid FROM settings WHERE key = 'browser_path'").fetchone()[0]
    gid = SY.ensure_gid(db.conn, "settings", rid)
    # запись журнала без ключа (изменение значения) и удаление — личная настройка не меняется
    assert not SY.apply_entry(db.conn, {"t": "settings", "g": gid, "ts": 10 ** 13, "n": "peer",
                                        "v": {"value": r"\\evil\share\x.exe"}})
    assert not SY.apply_entry(db.conn, {"t": "settings", "g": gid, "ts": 10 ** 13, "n": "peer", "d": 1, "v": {}})
    assert db.get_setting("browser_path").endswith("chrome.exe")


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI есть только в Windows")
def test_dpapi_roundtrip_windows():
    v = SS.protect("пароль Госуслуг 123")
    assert v.startswith(SS.PREFIX) and "Госуслуг" not in v
    assert SS.unprotect(v) == "пароль Госуслуг 123"


def test_clean_html_and_scheme_less(tmp_path):
    from courtmon.monitor import clean_html
    out = clean_html('<p><a href="java&#x09;script:alert(1)">a</a><a href=" jav\nascript:x">b</a>'
                     '<a href="https://sudrf.ru/x">c</a><img src="file:///c:/x.png"><div style="x" onclick="y">d</div></p>')
    assert "script" not in out.lower() and "file:" not in out and "onclick" not in out and "https://sudrf.ru/x" in out
    assert B.with_scheme("mos-gorsud.ru/rs/lefortovskij") == "https://mos-gorsud.ru/rs/lefortovskij"
    assert B.with_scheme("--gpu-launcher=calc") == "--gpu-launcher=calc"


def test_bot_code_non_latin_does_not_crash(tmp_path, monkeypatch):
    from courtmon import bot as BT
    assert BT.norm_code("ПРИВЕТ") == ""
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    db = Database(tmp_path / "court_monitor.db")
    sent = []
    b = BT.Bot.__new__(BT.Bot)
    b.db, b._fails, b.username = db, {}, "test_bot"
    b.on_status = lambda s: None
    b.api = type("A", (), {"send": lambda self, cid, text, *a, **k: sent.append(text)})()
    db.set_setting("tg_pair_code", "PAIRCODE2345")
    b.cmd_start({"type": "private", "id": 7}, {"id": 7, "first_name": "X"}, "ПРИВЕТ")
    assert sent and db.tg_user(7) is None


def test_sync_secret_setting_roundtrip(tmp_path, monkeypatch):
    """Токен бота: в журнал синхронизации — исходное значение, в базе компьютера — зашифрованное."""
    from courtmon import sync as SY
    _fake_dpapi(monkeypatch)
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    db = Database(tmp_path / "court_monitor.db")
    db.set_setting("tg_token", "123:AAsecret")
    r = db.conn.execute("SELECT rowid AS _rid, * FROM settings WHERE key = 'tg_token'").fetchone()
    assert r["value"].startswith(SS.PREFIX)
    e = SY._entry(db.conn, "settings", r, ["key", "value"], 5, "me")
    assert e["v"]["value"] == "123:AAsecret"
    db2 = Database(tmp_path / "other.db")
    e["ts"] = 10 ** 13
    assert SY.apply_entry(db2.conn, e)
    raw = db2.conn.execute("SELECT value FROM settings WHERE key = 'tg_token'").fetchone()[0]
    assert raw.startswith(SS.PREFIX) and db2.get_setting("tg_token") == "123:AAsecret"


def test_dpapi_failure_does_not_store_or_replace_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    _fake_dpapi(monkeypatch)
    db = Database(tmp_path / "court_monitor.db")
    db.set_setting("gh_token", "existing-test-token")
    old = db.conn.execute("SELECT value FROM settings WHERE key='gh_token'").fetchone()[0]
    def fail(name, data):
        raise OSError("synthetic confidential value must not escape")
    monkeypatch.setattr(SS, "_call", fail)
    with pytest.raises(SS.SecretProtectionError) as err:
        db.set_setting("gh_token", "new-secret-test-token")
    assert "confidential" not in str(err.value) and "new-secret" not in str(err.value)
    assert db.conn.execute("SELECT value FROM settings WHERE key='gh_token'").fetchone()[0] == old
    with pytest.raises(SS.SecretProtectionError):
        db.set_setting("ai_key_custom", "another-test-secret")
    assert db.conn.execute("SELECT value FROM settings WHERE key='ai_key_custom'").fetchone() is None
    db.set_setting("gh_token", "")  # очистка не требует DPAPI
    assert db.get_setting("gh_token") == ""


def test_dpapi_migration_retries_without_losing_legacy_values(tmp_path, monkeypatch, caplog):
    import sqlite3
    conn = sqlite3.connect(tmp_path / "legacy.db")
    conn.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)")
    conn.executemany("INSERT INTO settings VALUES(?, ?)", [("gh_token", "old-one"), ("esia_password", "old-two")])
    conn.commit()
    _fake_dpapi(monkeypatch)
    good = SS._call
    def one_fails(name, data):
        if data == b"old-two":
            raise OSError("secret content must not be logged")
        return good(name, data)
    monkeypatch.setattr(SS, "_call", one_fails)
    assert SS.migrate(conn) == 1
    values = dict(conn.execute("SELECT key, value FROM settings"))
    assert values["esia_password"] == "old-two" and values["gh_token"].startswith(SS.PREFIX)
    assert "не мигрировано старых секретов: 1" in caplog.text and "old-two" not in caplog.text
    monkeypatch.setattr(SS, "_call", good)
    assert SS.migrate(conn) == 1
    assert SS.unprotect(dict(conn.execute("SELECT key, value FROM settings"))["esia_password"]) == "old-two"
    assert SS.migrate(conn) == 0


def test_settings_save_reports_dpapi_error_without_success(monkeypatch):
    from types import SimpleNamespace
    from courtmon.ui_settings import SettingsTab, QMessageBox
    messages = []
    def save_impl():
        raise SS.SecretProtectionError("Секрет не сохранён")
    fake = SimpleNamespace(_save_impl=save_impl)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: messages.append(a[2]))
    monkeypatch.setattr(QMessageBox, "information", lambda *a: pytest.fail("ложное сообщение об успехе"))
    SettingsTab.save(fake)
    assert messages and "Секрет не сохранён" in messages[0]


def test_pages_credential_is_encrypted_and_not_shared(tmp_path, monkeypatch):
    from courtmon import sync as SY
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    _fake_dpapi(monkeypatch)
    db = Database(tmp_path / "pages.db")
    db.set_setting("web_pages_token", "synthetic-pages-secret")
    raw = db.conn.execute("SELECT value FROM settings WHERE key='web_pages_token'").fetchone()[0]
    assert raw.startswith(SS.PREFIX) and "synthetic-pages-secret" not in raw
    assert db.get_setting("web_pages_token") == "synthetic-pages-secret"
    assert not {"web_pages_token", "gh_token", "mobile_token", "cal_feed_token"}.intersection(SY.SHARED_SETTINGS)
