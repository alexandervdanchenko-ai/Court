"""DeepSeek через браузер: разбор вызовов инструментов и разговор с помощником (окно браузера подменено)."""
from courtmon import ai, ai_policy as P
from courtmon import assistant as A
from courtmon import webchat as W
from courtmon.db import Database


def test_parse_calls():
    text = ('Сначала посмотрю дело.\njson\nКопировать\n{"tool": "get_case", "arguments": {"case_id": 5}}\n'
            '```json\n{"tool": "upcoming", "arguments": {"days": 4}}\n```')
    calls, rest = W.parse_calls(text)
    assert [(n, a) for _i, n, a in calls] == [("get_case", {"case_id": 5}), ("upcoming", {"days": 4})]
    assert "tool" not in rest and rest.startswith("Сначала посмотрю дело.")
    assert W.parse_calls("Ответ: срок {не указан}.")[0] == []


def test_web_conversation(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    db = Database(tmp_path / "court_monitor.db")
    db.set_setting("ai_provider", "deepseek_web")
    cfg = ai.settings(db)
    assert cfg["web"] and cfg["port"]
    sent = []
    replies = iter(['{"tool": "program_overview", "arguments": {}}', "В реестре дел нет. Добавьте первое дело."])

    def fake_ask(port, prompt, chat_url=None, timeout=900, status=None):
        sent.append((prompt, chat_url))
        return next(replies), "https://chat.deepseek.com/a/chat/s/abc"
    monkeypatch.setattr(W, "ask", fake_ask)
    session = A.Session()
    tools = A.tools(session)
    conv = ai.Conversation(cfg, A.system_prompt(db), tools)
    with P.operation(db, cfg, P.approve(db, cfg, "text")):
        out = A.run_turn(conv, tools, db, "Что у меня в реестре?")
    assert out == "В реестре дел нет. Добавьте первое дело."
    assert "ИНСТРУМЕНТЫ ПРОГРАММЫ" in sent[0][0] and "Что у меня в реестре?" in sent[0][0] and sent[0][1] is None
    assert sent[1][1] == "https://chat.deepseek.com/a/chat/s/abc" and "[program_overview]" in sent[1][0]
    # простой запрос (документ по делу)
    monkeypatch.setattr(W, "ask", lambda *a, **k: ("Текст документа", "u"))
    with P.operation(db, cfg, P.approve(db, cfg, "text")):
        assert ai.chat(cfg, [{"role": "system", "content": "Правила"}, {"role": "user", "content": "Составь"}])[0] == "Текст документа"


def test_prompt_limit():
    import pytest
    with pytest.raises(W.WebChatError):
        W.ask(1, "x" * (W.MAX_PROMPT + 1))
