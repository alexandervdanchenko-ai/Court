"""Сервер инструментов для Claude Desktop (MCP, stdio) и регистрация в настройках Claude Desktop."""
import io
import json
import os
import subprocess
import sys
from pathlib import Path

from courtmon import claude_desktop as CD
from courtmon import mcp_server as M
from courtmon.db import Database

ROOT = Path(__file__).resolve().parent.parent


def _db(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    db = Database(tmp_path / "court_monitor.db")
    court = db.conn.execute("SELECT id FROM courts WHERE name LIKE 'Люберецкий%' LIMIT 1").fetchone()["id"]
    a = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-13803/2026 ~ М-11631/2026", "client": "Сидоров",
                      "court_id": court, "parties": "Истец: Сидоров Олег Павлович; Ответчик: ООО «Ромашка»",
                      "next_hearing": "2099-01-10 11:00", "monitored": 0, "uid": "50RS0026-01-2026-000001-11"})
    b = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "33-1/2027", "client": "Петров",
                      "court_id": court, "monitored": 0, "state": "Архив"})
    db.conn.execute("INSERT INTO events(case_id, event_date, event_time, name, result, fingerprint) VALUES "
                    "(?, '10.01.2026', '10:00', 'Подготовка дела (собеседование)', 'Проведена', 'f1')", (a,))
    act = tmp_path / "решение.txt"; act.write_text("Р Е Ш Е Н И Е\nИменем Российской Федерации", encoding="utf-8")
    db.add_act(a, "Решение", "https://example/act", str(act))
    db.conn.commit()
    return db, a, b


def _call(db, name, **args):
    out = M.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": name, "arguments": args}},
                   lambda: db)
    res = out["result"]
    text = res["content"][0]["text"]
    return (json.loads(text) if not res["isError"] else text), res["isError"]


def test_protocol_roundtrip(tmp_path, monkeypatch):
    db, a, _b = _db(tmp_path, monkeypatch)
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_cases", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 4, "method": "nope"}]
    fin = io.BytesIO(b"".join(json.dumps(m, ensure_ascii=False).encode() + b"\n" for m in msgs))
    fout = io.BytesIO()
    M.serve(fin, fout, lambda: db)
    lines = [json.loads(x) for x in fout.getvalue().decode().splitlines()]
    assert [x["id"] for x in lines] == [1, 2, 3, 4]                  # на уведомление ответа нет
    assert lines[0]["result"]["protocolVersion"] == "2025-06-18"
    assert lines[0]["result"]["serverInfo"]["name"] == "court-monitor"
    names = {t["name"] for t in lines[1]["result"]["tools"]}
    assert {"list_cases", "get_case", "upcoming", "save_document", "prepare_gas_appeal", "prepare_mos_document"} <= names
    assert all(t["inputSchema"]["type"] == "object" for t in lines[1]["result"]["tools"])
    cases = json.loads(lines[2]["result"]["content"][0]["text"])
    assert cases["total"] == 1 and cases["cases"][0]["case_id"] == a       # архив по умолчанию не показывается
    assert lines[3]["error"]["code"] == -32601


def test_read_tools(tmp_path, monkeypatch):
    db, a, b = _db(tmp_path, monkeypatch)
    r, err = _call(db, "list_cases", state="all", client="сидоров о.п.")
    assert not err and [c["case_id"] for c in r["cases"]] == [a]
    r, _ = _call(db, "get_case", number="2-13803/2026")
    assert r["case_id"] == a and r["events"][0]["name"].startswith("Подготовка") and r["acts"][0]["name"] == "Решение"
    t, _ = _call(db, "read_act", act_id=r["acts"][0]["act_id"])
    assert "Именем Российской Федерации" in t["text"]
    up, _ = _call(db, "upcoming", days=365 * 100)
    assert up["hearings"][0]["case_id"] == a
    msg, err = _call(db, "get_case", number="99-999/2099")
    assert err and "не найдено" in msg
    r, _ = _call(db, "find_court", query="люберецкий")
    assert r["courts"]
    r, _ = _call(db, "court_contacts", case_id=a)
    assert "Люберецкий" in r["court"]


def test_write_tools(tmp_path, monkeypatch):
    db, a, _b = _db(tmp_path, monkeypatch)
    db.update_case_fields(a, folder=str(tmp_path / "Сидоров"))
    (tmp_path / "Сидоров").mkdir()
    r, err = _call(db, "save_document", case_id=a, filename="Ходатайство об ознакомлении", title="ХОДАТАЙСТВО",
                   text="> В Люберецкий городской суд\n# ХОДАТАЙСТВО\nПрошу ознакомить с материалами дела.")
    assert not err and r["saved"].endswith(".docx") and Path(r["saved"]).exists()
    t, _ = _call(db, "read_file", path=r["saved"])
    assert "Прошу ознакомить" in t["text"]
    r2, _ = _call(db, "save_document", case_id=a, filename="Ходатайство об ознакомлении.docx", text="второй")
    assert r2["saved"] != r["saved"]                                   # существующий файл не перезаписывается
    files, _ = _call(db, "case_files", case_id=a)
    assert len(files["files"]) == 2
    msg, err = _call(db, "read_file", path=str(Path(sys.executable)))
    assert err and "только файлы" in msg
    _call(db, "add_note", case_id=a, text="позвонить в канцелярию")
    assert "позвонить в канцелярию" in db.case(a)["notes"]
    r, err = _call(db, "add_deadline", case_id=a, title="Подача апелляционной жалобы", due_date="15.02.2099")
    assert not err and r["due_date"] == "2099-02-15"
    msg, err = _call(db, "prepare_gas_appeal", case_id=a, subject="о выдаче решения", text="Прошу…",
                     files=[str(tmp_path / "нет.pdf")])
    assert err and "файлы не найдены" in msg


def test_claude_desktop_config(tmp_path):
    cfg = tmp_path / "Claude" / "claude_desktop_config.json"
    cfg.parent.mkdir()
    cfg.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "globalShortcut": "Ctrl+Space"}), encoding="utf-8")
    entry = {"command": "C:/Программы/CourtMonitor.exe", "args": ["--mcp"]}
    assert CD.status([cfg]) == "none"
    CD.install([cfg], entry)
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["mcpServers"]["court-monitor"] == entry and data["mcpServers"]["other"] == {"command": "x"}
    assert data["globalShortcut"] == "Ctrl+Space" and cfg.with_suffix(".json.bak").exists()
    assert CD.status([cfg]) == "other"                 # запись указывает не на этот экземпляр программы
    CD.install([cfg])
    assert CD.status([cfg]) == "ok"
    CD.uninstall([cfg])
    assert "court-monitor" not in json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]
    new = tmp_path / "new" / "claude_desktop_config.json"
    CD.install([new], entry)
    assert json.loads(new.read_text(encoding="utf-8"))["mcpServers"]["court-monitor"] == entry


def test_main_mcp_subprocess(tmp_path):
    """«CourtMonitor --mcp»: сервер запускается без окна программы и отвечает по каналам ввода-вывода."""
    env = dict(os.environ, COURTMON_HOME=str(tmp_path), QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
    req = (json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}) + "\n" +
           json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                       "params": {"name": "list_cases", "arguments": {}}}) + "\n")
    p = subprocess.run([sys.executable, str(ROOT / "main.py"), "--mcp"], input=req.encode(), capture_output=True,
                       env=env, timeout=120, cwd=str(ROOT))
    lines = [json.loads(x) for x in p.stdout.decode("utf-8").splitlines() if x.strip()]
    assert [x["id"] for x in lines] == [1, 2], (p.stdout, p.stderr)
    assert json.loads(lines[1]["result"]["content"][0]["text"])["total"] == 0
    assert (tmp_path / "court_monitor.db").exists()


def test_edit_tools_via_claude_desktop(tmp_path, monkeypatch):
    db, a, _b = _db(tmp_path, monkeypatch)
    M._SESSION.clear()
    r, err = _call(db, "update_case", case_id=a, fields={"client": "Сидоров Олег Павлович", "opponent": "ООО «Ромашка»"})
    assert not err and db.case(a)["client"] == "Сидоров Олег Павлович"
    r, err = _call(db, "set_case_groups", case_id=a, add=["Трудовые споры"])
    assert not err and [n for _i, n in db.groups_by_case()[a]] == ["Трудовые споры"]
    r, _ = _call(db, "program_overview")
    assert "guide" in r and r["cases_total"] == 2
    r, _ = _call(db, "undo_changes")
    assert r["reverted"] == 2 and db.case(a)["client"] == "Сидоров" and not db.groups_by_case().get(a)


def test_delete_deadline_calendar_and_parallel(tmp_path, monkeypatch):
    db, a, b = _db(tmp_path, monkeypatch)
    M._SESSION.clear()
    msg, err = _call(db, "delete_case", case_id=b)
    assert err and "confirm" in msg
    r, err = _call(db, "delete_case", case_id=b, confirm=True, reason="дубль")
    assert not err and db.case(b) is None
    _call(db, "add_deadline", case_id=a, title="Кассационная жалоба", due_date="03.10.2026")
    did = _call(db, "get_case", case_id=a)[0]["deadlines"][0]["deadline_id"]
    r, err = _call(db, "set_deadline_done", deadline_id=did, note="не требуется")
    assert not err and db.conn.execute("SELECT done FROM deadlines WHERE id = ?", (did,)).fetchone()[0] == 1
    r, _ = _call(db, "export_calendar")
    assert Path(r["saved"]).read_bytes().startswith(b"BEGIN:VCALENDAR")
    r, _ = _call(db, "undo_changes")
    assert db.case(b) is not None and db.case(b)["number"] == "33-1/2027"          # удалённое дело возвращено
    assert db.conn.execute("SELECT done FROM deadlines WHERE id = ?", (did,)).fetchone()[0] == 0
    # одновременные вызовы: каждый поток — со своим подключением к базе
    import threading
    local = threading.local()

    def factory():
        if getattr(local, "db", None) is None:
            local.db = Database(tmp_path / "court_monitor.db")
        return local.db
    msgs = [{"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": "get_case", "arguments": {"case_id": a}}}
            for i in range(1, 7)]
    fin = io.BytesIO(b"".join(json.dumps(m).encode() + b"\n" for m in msgs))
    fout = io.BytesIO()
    M.serve(fin, fout, factory, parallel=True)
    got = sorted(json.loads(x)["id"] for x in fout.getvalue().decode().splitlines())
    assert got == [1, 2, 3, 4, 5, 6]


def test_mcp_license_denies_all_tool_calls_when_commercial_locked(tmp_path, monkeypatch):
    from courtmon import license as LIC
    from courtmon import mcp_consultant as MC
    db, a, _ = _db(tmp_path, monkeypatch)
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", True)
    db.set_setting(LIC.SETTING_ENABLED, "0")
    for srv in (M.COURT, MC.CONSULTANT, MC.FLASH):
        name = next(iter(srv.handlers))
        def unexpected(*_a):
            raise AssertionError("locked tool handler must not run")
        monkeypatch.setitem(srv.handlers, name, unexpected)
        response = M.handle({"jsonrpc": "2.0", "id": 8, "method": "tools/call",
                             "params": {"name": name, "arguments": {}}}, lambda: db, srv)
        assert response["result"]["isError"]
        assert "Доступ заблокирован" in response["result"]["content"][0]["text"]


def test_mcp_license_rechecks_after_prior_success(tmp_path, monkeypatch):
    from courtmon import license as LIC
    db, a, _ = _db(tmp_path, monkeypatch)
    assert not _call(db, "list_cases")[1]
    db.set_setting(LIC.SETTING_ENABLED, "1")
    reply, err = _call(db, "list_cases")
    assert err and "Доступ заблокирован" in reply
    assert db.case(a) is not None
