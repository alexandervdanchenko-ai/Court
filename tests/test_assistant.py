"""ИИ-помощник: изменения карточек через инструменты, отмена изменений, запросы к Claude API (без сети)."""
import json
import os

from courtmon import ai, assistant as A, ai_policy as P
from courtmon.db import Database

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _db(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    db = Database(tmp_path / "court_monitor.db")
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    a = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-8198/2026", "client": "", "court_id": court,
                      "monitored": 1, "state": "В производстве"})
    b = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "33-1/2027", "client": "Юхимук",
                      "court_id": court, "monitored": 1})
    return db, a, b


class FakeConv:
    """Модель-заглушка: по очереди выдаёт заранее заданные ответы (текст, вызовы инструментов)."""

    def __init__(self, script):
        self.script, self.seen, self.results_log, self.usage, self.messages = list(script), [], [], {}, []

    def say(self, text):
        self.seen.append(text)

    def step(self, timeout=300):
        return self.script.pop(0)

    def results(self, results):
        self.results_log.append(results)


def test_update_case_groups_and_revert(tmp_path, monkeypatch):
    db, a, b = _db(tmp_path, monkeypatch)
    s = A.Session()
    tools = A.tools(s)
    names = {t["name"] for t in tools}
    assert {"update_case", "set_case_groups", "program_overview", "get_case", "save_document"} <= names
    conv = FakeConv([
        ("Сейчас исправлю.", [("t1", "update_case", {"number": "2-8198/2026",
                                                      "fields": {"client": "Юхимук Ольга Петровна", "state": "Приостановлено",
                                                                 "next_hearing": "08.10.2026 14:00"}}),
                              ("t2", "set_case_groups", {"case_id": a, "add": ["Семейные"]}),
                              ("t3", "update_case", {"case_id": a, "fields": {"category": "Неизвестный вид"}}),
                              ("t4", "add_deadline", {"case_id": a, "title": "Возражения", "due_date": "20.10.2026"})]),
        ("Готово: доверитель указан, дело добавлено в группу «Семейные».", []),
    ])
    events = []
    ans = A.run_turn(conv, tools, db, "у дела 2-8198 доверитель Юхимук Ольга Петровна", lambda k, d: events.append((k, d)))
    assert ans.startswith("Готово")
    c = db.case(a)
    assert c["client"] == "Юхимук Ольга Петровна" and c["state"] == "Приостановлено"
    assert c["next_hearing"] == "2026-10-08 14:00"
    assert [n for _i, n in db.groups_by_case()[a]] == ["Семейные"]
    res = conv.results_log[0]
    assert res[2][2] is True and "недопустимый вид дела" in res[2][1]       # ошибка возвращена модели
    assert [k for k, _d in events].count("tool") == 4
    log = [r[0] for r in db.conn.execute("SELECT description FROM changes WHERE case_id = ?", (a,))]
    assert any("«Доверитель»" in x and "Юхимук Ольга Петровна" in x for x in log)
    assert db.conn.execute("SELECT COUNT(*) FROM deadlines WHERE case_id = ?", (a,)).fetchone()[0] == 1
    # отмена всех изменений разговора
    assert s.revert(db) == 3
    c = db.case(a)
    assert (c["client"] or "") == "" and c["state"] == "В производстве" and c["next_hearing"] is None
    assert db.groups_by_case().get(a) is None
    assert db.conn.execute("SELECT COUNT(*) FROM deadlines WHERE case_id = ?", (a,)).fetchone()[0] == 0


def test_archive_sets_monitoring_off_and_overview(tmp_path, monkeypatch):
    db, a, b = _db(tmp_path, monkeypatch)
    s = A.Session()
    r = s.update_case(db, {"case_id": b, "fields": {"state": "Архив"}})
    assert db.case(b)["monitored"] == 0 and "Состояние" in r["changed"]
    ov = A.program_overview(db)
    assert a in ov["not_archived_without_client"] and ov["cases_total"] == 2
    assert "Вкладка «Дела»" in A.system_prompt(db, db.case(a)) and f"case_id={a}" in A.system_prompt(db, db.case(a))


class _Resp:
    def __init__(self, code, data):
        self.status_code, self._d = code, data

    def json(self):
        return self._d


def test_anthropic_requests(monkeypatch):
    sent = []

    class S:
        proxies = {}

        def post(self, url, headers=None, json=None, timeout=None, allow_redirects=True):
            assert allow_redirects is False
            sent.append((url, headers, json))
            if len(sent) == 1:
                return _Resp(200, {"content": [{"type": "text", "text": "Смотрю."},
                                               {"type": "tool_use", "id": "tu1", "name": "upcoming", "input": {"days": 7}}],
                                   "usage": {"input_tokens": 100, "output_tokens": 20}, "stop_reason": "tool_use"})
            return _Resp(200, {"content": [{"type": "text", "text": "Заседаний нет."}],
                               "usage": {"input_tokens": 150, "output_tokens": 5}})
    monkeypatch.setattr(ai, "_session", lambda cfg: S())
    cfg = {"provider": "anthropic", "base": "https://api.anthropic.com", "key": " sk-test ", "model": "claude-sonnet-5",
           "context": 1000, "proxy": ""}
    tools = [{"name": "upcoming", "description": "заседания", "schema": {"type": "object", "properties": {}},
              "fn": lambda db, a: {"hearings": []}}]
    conv = ai.Conversation(cfg, "системная инструкция", tools)
    with P.operation(None, cfg, P.approve(None, cfg, "text")):
        ans = A.run_turn(conv, tools, None, "что на неделе?")
    assert ans == "Заседаний нет."
    url, headers, body = sent[0]
    assert url == "https://api.anthropic.com/v1/messages"
    assert headers["x-api-key"] == "sk-test" and headers["anthropic-version"] == "2023-06-01"
    assert body["system"] == "системная инструкция" and body["tools"][0]["input_schema"]["type"] == "object"
    second = sent[1][2]["messages"]
    assert second[-1]["content"][0]["type"] == "tool_result" and second[-1]["content"][0]["tool_use_id"] == "tu1"
    assert json.loads(second[-1]["content"][0]["content"]) == {"hearings": []}
    assert conv.usage == {"in": 250, "out": 25}
    # разовый запрос (окно «Документ по делу») и ошибка ключа
    with P.operation(None, cfg, P.approve(None, cfg, "text")):
        text, usage = ai.chat(cfg, [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}])
    assert text == "Заседаний нет." and usage["prompt_tokens"] == 150
    monkeypatch.setattr(ai, "_session", lambda cfg: type("E", (), {"post": lambda *a, **k: _Resp(
        401, {"error": {"type": "authentication_error", "message": "invalid x-api-key"}})})())
    try:
        with P.operation(None, cfg, P.approve(None, cfg, "text")):
            ai.chat(cfg, [{"role": "user", "content": "u"}])
        raise AssertionError("ожидалась ошибка")
    except ai.AIError as ex:
        assert "401" in str(ex)


def test_openai_tool_calls(monkeypatch):
    calls = []

    class S:
        def post(self, url, headers=None, json=None, timeout=None, allow_redirects=True):
            assert allow_redirects is False
            calls.append(json)
            if len(calls) == 1:
                return _Resp(200, {"choices": [{"message": {"content": "", "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "upcoming", "arguments": "{\"days\": 3}"}}]}}]})
            return _Resp(200, {"choices": [{"message": {"content": "Ничего."}}]})
    monkeypatch.setattr(ai, "_session", lambda cfg: S())
    cfg = {"provider": "deepseek", "base": "https://api.deepseek.com", "key": "k", "model": "deepseek-chat", "proxy": ""}
    got = []
    tools = [{"name": "upcoming", "description": "d", "schema": {"type": "object", "properties": {}},
              "fn": lambda db, a: got.append(a) or {"ok": 1}}]
    conv = ai.Conversation(cfg, "sys", tools)
    with P.operation(None, cfg, P.approve(None, cfg, "text")):
        assert A.run_turn(conv, tools, None, "?") == "Ничего."
    assert got == [{"days": 3}] and calls[1]["messages"][-1] == {"role": "tool", "tool_call_id": "c1", "content": "{\"ok\": 1}"}


def test_assistant_window_smoke(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    db, a, b = _db(tmp_path, monkeypatch)
    db.set_setting("ai_provider", "anthropic"); db.set_setting("ai_key_anthropic", "k")
    from courtmon import ui_assistant as UA
    monkeypatch.setattr(UA.QMessageBox, "question", lambda *a, **k: UA.QMessageBox.Yes)
    w = UA.AssistantWindow(db)
    script = [("", [("t1", "update_case", {"case_id": a, "fields": {"client": "Иванов"}})]), ("Доверитель указан.", [])]
    monkeypatch.setattr(ai, "Conversation", lambda cfg, system, tools: FakeConv(script))
    w.input.setPlainText("доверитель — Иванов")
    w.ask()
    for _ in range(200):
        app.processEvents()
        if not w.busy:
            break
        import time; time.sleep(0.02)
    assert not w.busy and "Доверитель указан." in w.view.toPlainText() and db.case(a)["client"] == "Иванов"
    assert w.undo.isEnabled()
    monkeypatch.setattr(UA.QMessageBox, "question", staticmethod(lambda *a, **k: UA.QMessageBox.Yes))
    w.revert()
    assert (db.case(a)["client"] or "") == "" and not w.undo.isEnabled()
