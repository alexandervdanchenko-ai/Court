"""«Поиск по документам» (index_osr): папки индексации, MCP-канал к kensaku-cli, объединение с собственным
индексом программы, чтение документов и сканов, команда бота /docs.

Настоящий комплект в проверках не нужен: вместо kensaku-cli запускается маленький сервер MCP на Python,
который отвечает так же, как index_osr (search, read_document, index_state, setup)."""
import json
import os
import stat
import sys
from pathlib import Path

import pytest

from courtmon import docsearch as DS
from courtmon.db import Database

FAKE_CLI = r'''#!{python}
import json, os, sys
docs = json.load(open(os.environ["FAKE_DOCS"], encoding="utf-8"))
if sys.argv[1:2] == ["setup"]:
    roots = [sys.argv[i + 1] for i, a in enumerate(sys.argv) if a == "--root"]
    cfg = os.path.join(os.environ["KENSAKU_DATA_DIR"], "config.json")
    old = json.load(open(cfg, encoding="utf-8")).get("watched_dirs") if os.path.exists(cfg) else None
    json.dump({"watched_dirs": roots}, open(cfg, "w", encoding="utf-8"), ensure_ascii=False)
    print(json.dumps({"changed": old != roots}))
    sys.exit(0)
assert sys.argv[1:2] == ["mcp"], sys.argv
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    m, p = msg["method"], msg.get("params") or {}
    result = {}
    if m == "tools/call":
        name, a = p["name"], p["arguments"]
        if name == "index_state":
            payload = {"content_docs": len(docs)}
        elif name == "search":
            q = a["query"].lower()[:5]
            payload = {"results": [{"path": path, "snippet": text[:60]} for path, text in docs.items()
                                   if q in text.lower() and (not a.get("path") or path.startswith(a["path"]))]}
        elif name == "document_outline":
            payload = {"path": a["path"], "sections": [{"id": "1", "level": 1, "title": "РЕШЕНИЕ", "pages": "1"},
                                                       {"id": "2", "level": 2, "title": "РЕШИЛ", "pages": "1"}]}
        elif name == "read_section":
            payload = {"path": a["path"], "text": "РЕШИЛ: Восстановить истца на работе.", "next_offset": None,
                       "section": {"id": a["section"], "title": "РЕШИЛ"}}
        elif name == "read_document":
            if a["path"] not in docs:
                print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"isError": True,
                      "content": [{"type": "text", "text": "not in the index yet"}]}}), flush=True)
                continue
            text = docs[a["path"]]
            o, n = a.get("offset", 0), a.get("max_chars", 30000)
            payload = {"path": a["path"], "text": text[o:o + n], "offset": o, "total_chars": len(text),
                       "next_offset": None, "source": "index"}
        else:
            payload = {}
        result = {"isError": False, "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]}
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}, ensure_ascii=False), flush=True)
'''


def _db(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(exist_ok=True)
    db = Database(tmp_path / "home" / "court_monitor.db")
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-1/2026", "client": "Петров",
                        "court_id": court, "monitored": 0})
    return db, cid


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    """Поддельный комплект: kensaku (окно не запускается) и kensaku-cli (сервер MCP на Python)."""
    if os.name == "nt":
        pytest.skip("поддельный kensaku-cli - сценарий с #!, только для Linux и macOS")
    b = tmp_path / "index_osr"
    b.mkdir()
    cli = b / DS.CLI_EXE
    cli.write_text(FAKE_CLI.replace("{python}", sys.executable), encoding="utf-8")
    cli.chmod(cli.stat().st_mode | stat.S_IEXEC)
    (b / DS.GUI_EXE).write_text("", encoding="utf-8")
    docs = tmp_path / "docs.json"
    monkeypatch.setenv("COURTMON_INDEX_OSR", str(b))
    monkeypatch.setenv("COURTMON_INDEX_DATA", str(tmp_path / "osr-data"))
    monkeypatch.setenv("FAKE_DOCS", str(docs))
    DS._mcp.close()
    yield docs
    DS._mcp.close()


def test_without_bundle_everything_falls_back(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_INDEX_OSR", str(tmp_path / "нет комплекта"))
    db, _ = _db(tmp_path, monkeypatch)
    assert not DS.available() and not DS.ready()
    assert DS.start(db) is False
    with pytest.raises(RuntimeError):
        DS.open_window(db)
    hits, engine, _ = DS.search_all(db, "доверенность", time_budget=0)
    assert engine == "fileindex" and hits == []


def test_data_dir_is_outside_onedrive(tmp_path, monkeypatch):
    monkeypatch.delenv("COURTMON_INDEX_DATA", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    d = DS.data_dir()
    assert d.is_dir() and "onedrive" not in str(d).lower()
    assert DS.child_env()["KENSAKU_DATA_DIR"] == str(d)


def test_index_roots_cover_case_folders_without_nesting(tmp_path, monkeypatch):
    db, cid = _db(tmp_path, monkeypatch)
    root = tmp_path / "OneDrive" / "001 ДЕЛА"
    inner = root / "Петров" / "2-1-2026"
    outside = tmp_path / "Архив" / "Сидоров"
    inner.mkdir(parents=True); outside.mkdir(parents=True)
    db.set_setting("case_roots", str(root))
    db.update_case_fields(cid, folder=str(inner))
    cid2 = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-2/2026", "client": "Сидоров",
                         "court_id": db.case(cid)["court_id"], "monitored": 0})
    db.update_case_fields(cid2, folder=str(outside))
    # несуществующие папки не попадают в индекс
    db.conn.execute("INSERT INTO case_folders(case_id, path, is_primary) VALUES (?, ?, 0)",
                    (cid2, str(tmp_path / "нет такой папки")))
    roots = DS.index_roots(db)
    assert str(root.resolve()) in roots
    assert str(outside.resolve()) in roots
    assert not any(r == str(inner.resolve()) for r in roots)     # вложена в «Корень папок дел»
    assert not any("нет такой папки" in r for r in roots)


def test_configure_reports_changes(tmp_path, monkeypatch, bundle):
    bundle.write_text("{}", encoding="utf-8")
    db, _ = _db(tmp_path, monkeypatch)
    assert DS.configure(db) is True
    assert DS.configure(db) is False
    cfg = json.loads((tmp_path / "osr-data" / "config.json").read_text(encoding="utf-8"))
    assert cfg["watched_dirs"]


def test_search_and_read_through_mcp_channel(tmp_path, monkeypatch, bundle):
    case = tmp_path / "home" / "Дела" / "Петров"
    case.mkdir(parents=True)
    scan = case / "приказ.png"
    scan.write_bytes(b"\x89PNG")
    bundle.write_text(json.dumps({str(scan): "ПРИКАЗ № 47-к. Уволить Петрова С.И. за прогул.",
                                  str(case): "папка"}, ensure_ascii=False), encoding="utf-8")
    db, cid = _db(tmp_path, monkeypatch)
    db.update_case_fields(cid, folder=str(case))
    assert DS.ready()  # намеренный вызов низкоуровневого компонента в тесте
    hits = DS.search("приказ", limit=5)
    assert [h["file"] for h in hits] == [str(scan)]               # папки в выдачу не попадают
    assert hits[0]["source"] == "Поиск по документам"
    assert DS.search("приказ", folders=[str(tmp_path / "другое")]) == []
    page = DS.read_document(scan)
    assert page["text"].startswith("ПРИКАЗ") and page["source"] == "index"

    # При установленном, уже использованном компоненте обычные MCP/Telegram-запросы всё равно не
    # должны обращаться к тяжёлому индексу. Запрещаем любые вызовы его протокола.
    DS._mcp.close()
    monkeypatch.setattr(DS, "_call", lambda *a, **k: pytest.fail("неявный запуск векторного поиска"))
    db.set_setting("docsearch", "1")  # даже старое значение настройки не даёт разрешения
    from courtmon import mcp_server as M
    out = M.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "read_document", "arguments": {"path": str(scan)}}}, lambda: db)["result"]
    assert out["isError"] and "вручную" in out["content"][0]["text"]
    out = M.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                    "params": {"name": "read_file", "arguments": {"path": str(scan)}}}, lambda: db)["result"]
    assert out["isError"] and "вручную" in out["content"][0]["text"]

    # Полнотекстовый индекс по-прежнему находит электронные документы, сканы — по имени/описи.
    (case / "заметка.txt").write_text("Доверенность сотрудника", encoding="utf-8")
    from courtmon import fileindex
    fileindex.refresh(db, time_budget=60)
    from courtmon.bot import docs_text
    text = docs_text(db, "доверенность")
    assert "заметка.txt" in text
    assert "ничего не найдено" in docs_text(db, "алименты")
    hits, engine, _ = DS.search_all(db, "доверенность", time_budget=0)
    assert engine == "fileindex" and any(item["file"].endswith("заметка.txt") for item in hits)
    assert DS._mcp.proc is None


def test_read_document_keeps_program_boundary_and_falls_back_to_file(tmp_path, monkeypatch, bundle):
    bundle.write_text("{}", encoding="utf-8")
    db, cid = _db(tmp_path, monkeypatch)
    case = tmp_path / "home" / "Дела" / "Петров"
    case.mkdir(parents=True)
    note = case / "заметка.txt"
    note.write_text("Иск подан 01.03.2026. " * 200, encoding="utf-8")
    db.update_case_fields(cid, folder=str(case))
    from courtmon import mcp_server as M

    def call(**args):
        out = M.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                        "params": {"name": "read_document", "arguments": args}}, lambda: db)["result"]
        return out["isError"], out["content"][0]["text"]
    err, text = call(path=str(tmp_path / "секрет.txt"))
    assert err and "папок дел" in text
    err, text = call(path=str(note), max_chars=1000)              # в индексе ещё нет - текст из файла
    data = json.loads(text)
    assert not err and data["source"] == "file" and len(data["text"]) == 1000 and data["next_offset"] == 1000
    assert "read_document" in {t[0] for t in M.TOOLS}


def _serve(directory):
    import functools
    import http.server
    import threading
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(directory))
    handler.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _zip(path, files):
    import zipfile
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_install_verifies_checksum_and_replaces_old_bundle(tmp_path, monkeypatch):
    monkeypatch.delenv("COURTMON_INDEX_OSR", raising=False)
    web = tmp_path / "web"; web.mkdir()
    good = _zip(web / "good.zip", {DS.GUI_EXE: "gui", DS.CLI_EXE: "cli", "tesseract/tessdata/rus.traineddata": "x"})
    _zip(web / "slip.zip", {"../../evil.txt": "x", DS.GUI_EXE: "gui", DS.CLI_EXE: "cli"})
    srv, base = _serve(web)
    try:
        target = tmp_path / "Local" / "CourtMonitor" / "index_osr"
        target.mkdir(parents=True); (target / "old.txt").write_text("old")
        with pytest.raises(RuntimeError, match="контрольная сумма"):
            DS.install(url=f"{base}/good.zip", sha256="0" * 64, target=target)
        assert (target / "old.txt").exists()                   # старый комплект не тронут
        seen = []
        out = DS.install(lambda d, t: seen.append(d), url=f"{base}/good.zip", sha256=good, target=target)
        assert (target / DS.RELEASE_MARK).read_text(encoding="utf-8") == "custom"
        assert out == target and (target / DS.GUI_EXE).read_text() == "gui"
        assert not (target / "old.txt").exists() and seen
        assert (target / "tesseract" / "tessdata" / "rus.traineddata").exists()
        import hashlib
        slip = hashlib.sha256((web / "slip.zip").read_bytes()).hexdigest()
        with pytest.raises(RuntimeError, match="повреждён"):
            DS.install(url=f"{base}/slip.zip", sha256=slip, target=target)
        assert not (tmp_path / "Local" / "evil.txt").exists()
    finally:
        srv.shutdown()


def test_bundle_dir_prefers_installed_component(tmp_path, monkeypatch):
    monkeypatch.delenv("COURTMON_INDEX_OSR", raising=False)
    monkeypatch.setattr(DS, "_local_root", lambda: tmp_path / "Local" / "CourtMonitor")
    assert not DS.available()
    inst = DS.install_dir(); inst.mkdir(parents=True)
    (inst / DS.GUI_EXE).write_text(""); (inst / DS.CLI_EXE).write_text("")
    assert DS.bundle_dir() == inst and DS.available()


def test_outline_and_section_through_program_boundary(tmp_path, monkeypatch, bundle):
    case = tmp_path / "home" / "Дела" / "Петров"
    case.mkdir(parents=True)
    doc = case / "решение.txt"
    doc.write_text("РЕШЕНИЕ\nРЕШИЛ\nВосстановить истца на работе.", encoding="utf-8")
    bundle.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(DS, "_call", lambda *a, **k: pytest.fail("неявный запуск векторного поиска"))
    db, cid = _db(tmp_path, monkeypatch)
    db.update_case_fields(cid, folder=str(case))
    from courtmon import mcp_server as M

    def call(name, **args):
        out = M.handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                        "params": {"name": name, "arguments": args}}, lambda: db)["result"]
        return out["isError"], out["content"][0]["text"]
    err, text = call("document_outline", path=str(doc))
    assert not err and [s["title"] for s in json.loads(text)["sections"]] == ["РЕШЕНИЕ", "РЕШИЛ"]
    section = json.loads(text)["sections"][1]
    err, text = call("read_section", path=str(doc), section=section["id"])
    assert not err and "Восстановить" in json.loads(text)["text"]
    doc.write_text("РЕШЕНИЕ\nРЕШИЛ\nИзменённый документ.", encoding="utf-8")
    err, text = call("read_section", path=str(doc), section=section["id"])
    assert err and "файл изменился" in text
    err, text = call("document_outline", path=str(tmp_path / "чужое.pdf"))
    assert err and "папок дел" in text


def test_outline_without_component_uses_file(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_INDEX_OSR", str(tmp_path / "нет"))
    db, cid = _db(tmp_path, monkeypatch)
    case = tmp_path / "home" / "Дела" / "Петров"
    case.mkdir(parents=True)
    (case / "a.txt").write_text("текст", encoding="utf-8")
    db.update_case_fields(cid, folder=str(case))
    from courtmon import mcp_server as M
    out = M.handle({"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                    "params": {"name": "document_outline", "arguments": {"path": str(case / "a.txt")}}},
                   lambda: db)["result"]
    assert not out["isError"] and json.loads(out["content"][0]["text"])["source"] == "file"


def test_outdated_component_is_detected(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_INDEX_OSR", str(tmp_path / "osr"))
    monkeypatch.setattr(DS, "installable", lambda: True)
    b = tmp_path / "osr"; b.mkdir()
    (b / DS.GUI_EXE).write_text(""); (b / DS.CLI_EXE).write_text("")
    assert DS.outdated()                                      # установка 0.60.0: отметки выпуска нет
    (b / DS.RELEASE_MARK).write_text(DS.BUNDLE_RELEASE, encoding="utf-8")
    assert not DS.outdated()
    (b / DS.RELEASE_MARK).write_text("osr-build-1", encoding="utf-8")
    assert DS.outdated()

@pytest.fixture
def installed_placeholder(tmp_path,monkeypatch):
    """Portable installed-layout stub; these P0 tests must never run the native CLI."""
    installed=tmp_path/"index_osr"
    installed.mkdir()
    (installed/DS.GUI_EXE).write_bytes(b"")
    (installed/DS.CLI_EXE).write_bytes(b"")
    monkeypatch.setenv("COURTMON_INDEX_OSR",str(installed))
    monkeypatch.setenv("COURTMON_INDEX_DATA",str(tmp_path/"osr-data"))
    DS._mcp.close()
    assert DS.available()
    try:
        yield installed
    finally:
        DS._mcp.close()


def test_default_settings_and_start_do_not_launch_component(monkeypatch, installed_placeholder):
    class EmptySettings:
        def get_setting(self, key, default=""):
            return default
    assert not DS.setting_on(EmptySettings())
    monkeypatch.setattr(DS, "_gui_running", lambda: pytest.fail("неявный запуск"))
    assert not DS.start()

def test_explicit_start_requires_successful_setup(monkeypatch, installed_placeholder):
    launched = []
    monkeypatch.setattr(DS, "_gui_running", lambda: False)
    monkeypatch.setattr(DS, "_gui", None)
    monkeypatch.setattr(DS, "child_env", lambda: {})
    monkeypatch.setattr(DS.subprocess, "Popen", lambda *a, **k: launched.append(a) or object())
    def error(_db):
        raise RuntimeError("нет папок")
    monkeypatch.setattr(DS, "configure", error)
    with pytest.raises(RuntimeError, match="нет папок"):
        DS.start(object(), explicit=True)
    assert not launched
    monkeypatch.setattr(DS, "configure", lambda db: True)
    assert DS.start(object(), explicit=True)
    assert len(launched) == 1
