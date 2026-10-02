"""Сводка по делу в Markdown с реестром проанализированных файлов; доступ доверителей через Telegram-бот."""
import os
import time

from courtmon import bot_clients as BC
from courtmon import casebrief as CB
from courtmon import mcp_server as M
from courtmon.db import Database
from courtmon.monitor import case_folder


def _db(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    db = Database(tmp_path / "court_monitor.db")
    court = db.conn.execute("SELECT id FROM courts WHERE name LIKE 'Люберецкий%' LIMIT 1").fetchone()["id"]
    a = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-100/2026", "client": "Сидоров О.П.",
                      "court_id": court, "next_hearing": "2099-01-10 11:00", "monitored": 0, "state": "Назначено"})
    b = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-200/2026", "client": "Петров",
                      "court_id": court, "monitored": 0})
    db.conn.commit()
    return db, a, b


def test_brief_registry(tmp_path, monkeypatch):
    db, a, _b = _db(tmp_path, monkeypatch)
    c = db.case(a)
    folder = case_folder(c)
    (folder / "иск.txt").write_text("Исковое заявление", encoding="utf-8")
    (folder / "скан.pdf").write_bytes(b"%PDF-1.4")
    st = CB.status(db, c)
    assert not st["brief_exists"] and st["new"] == 2 and st["already_analyzed"] == 0
    r = CB.save(db, c, "# Анализ дела\n\nСуть спора.", analyzed=["иск.txt"], unreadable=["скан.pdf"], skipped=["нет.doc"])
    assert r["not_found"] == ["нет.doc"] and r["registry_files"] == 2
    text = (folder / CB.BRIEF_NAME).read_text(encoding="utf-8")
    assert "Суть спора." in text and CB.REG_HEAD in text and "courtmon-registry" in text
    st = CB.status(db, c)
    assert st["brief_exists"] and st["to_analyze"] == [] and st["already_analyzed"] == 1
    assert len(st["unreadable"]) == 1 and st["brief"].strip().endswith("Суть спора.")
    # новый и изменённый файлы попадают в анализ, прочитанные — нет
    (folder / "возражения.txt").write_text("Возражения", encoding="utf-8")
    p = folder / "иск.txt"; p.write_text("Исковое заявление (уточнённое)", encoding="utf-8")
    t = time.time() + 120; os.utime(p, (t, t))
    st = CB.status(db, c)
    assert sorted(x["file"] for x in st["to_analyze"]) == ["возражения.txt", "иск.txt"]
    assert st["new"] == 1 and st["changed"] == 1
    # повторное сохранение не дублирует реестр
    CB.save(db, c, text + "\n\nДополнение.", analyzed=["возражения.txt", "иск.txt"])
    text2 = (folder / CB.BRIEF_NAME).read_text(encoding="utf-8")
    assert text2.count(CB.REG_HEAD) == 1 and text2.count("courtmon-registry") == 1 and "Дополнение." in text2
    assert CB.status(db, c)["to_analyze"] == []


def test_brief_mcp_tools(tmp_path, monkeypatch):
    db, a, _b = _db(tmp_path, monkeypatch)
    (case_folder(db.case(a)) / "иск.txt").write_text("Иск", encoding="utf-8")
    tools = {t[0]: t for t in M.TOOLS}
    assert "brief_status" in tools and "save_brief" in tools
    st = tools["brief_status"][3](db, {"case_id": a})
    assert st["new"] == 1
    res = tools["save_brief"][3](db, {"case_id": a, "markdown": "# Анализ", "analyzed": ["иск.txt"]})
    assert res["registry_files"] == 1
    assert tools["brief_status"][3](db, {"case_id": a})["to_analyze"] == []


def test_client_invite_and_matching(tmp_path, monkeypatch):
    db, a, b = _db(tmp_path, monkeypatch)
    db.tg_new_invite("11112222", "client", "Сидоров О.П.")
    inv = db.tg_invite("11112222")
    assert inv["role"] == "client" and inv["client"] == "Сидоров О.П."
    db.tg_add_user(501, "Олег", "member")
    db.tg_add_user(777, "Клиент", "client", "Сидоров")
    assert [u["user_id"] for u in db.tg_clients()] == [777]
    assert 501 in db.tg_recipients() and 777 not in db.tg_recipients()
    assert BC.matches("Сидоров О.П.", "Сидоров") and not BC.matches("Петров", "Сидоров") and not BC.matches("", "")
    assert [c["id"] for c in BC.cases_of(db, "Сидоров")] == [a]


class _Api:
    def __init__(self):
        self.sent = []

    def send(self, cid, text, buttons=None, **_k):
        self.sent.append((cid, text, buttons))


class _Bot:
    def __init__(self, db):
        self.db, self.api = db, _Api()


def test_client_bot_sees_only_own_cases(tmp_path, monkeypatch):
    db, a, b = _db(tmp_path, monkeypatch)
    db.tg_add_user(777, "Клиент", "client", "Сидоров")
    user = db.tg_user(777)
    bot = _Bot(db)
    chat = {"id": 777, "type": "private"}
    BC.handle(bot, chat, user, "cases", "", "")
    text = bot.api.sent[-1][1]
    assert "2-100/2026" in text and "2-200/2026" not in text
    BC.on_callback(bot, chat, user, "cl", str(b))
    assert bot.api.sent[-1][1] == "Дело не найдено."
    BC.on_callback(bot, chat, user, "cl", str(a))
    assert "Дело № 2-100/2026" in bot.api.sent[-1][1]
    BC.handle(bot, chat, user, "", "", "2-100")
    assert "Дело № 2-100/2026" in bot.api.sent[-1][1]
    BC.handle(bot, chat, user, "notes", "", "")
    assert "/cases" in bot.api.sent[-1][1]


def test_client_notify(tmp_path, monkeypatch):
    db, a, b = _db(tmp_path, monkeypatch)
    db.tg_add_user(777, "Клиент", "client", "Сидоров")
    api = _Api()
    items = [(a, "Назначено заседание", "Заседание 10.01.2099 11:00"), (b, "Новое событие", "Чужое дело"),
             (a, None, "Служебная запись")]
    BC.notify(api, db, items)
    assert len(api.sent) == 1 and api.sent[0][0] == 777
    assert "Заседание 10.01.2099" in api.sent[0][1] and "Чужое" not in api.sent[0][1] and "Служебная" not in api.sent[0][1]
    db.set_setting("tg_client_notify", "0")
    api2 = _Api(); BC.notify(api2, db, items)
    assert api2.sent == []


class _DocApi(_Api):
    def __init__(self):
        super().__init__(); self.docs = []

    def document(self, cid, content, filename, caption=""):
        self.docs.append((cid, content, filename))


def test_brief_in_bot_for_owner_not_client(tmp_path, monkeypatch):
    from courtmon import bot_briefs as BB
    from courtmon.bot_views import case_buttons
    db, a, b = _db(tmp_path, monkeypatch)
    assert CB.existing_brief(db.case(b)) is None
    CB.save(db, db.case(a), "# Анализ дела\n\n## Суть спора\n\n- **Требование:** восстановление на работе\n\n"
                            "| Дата | Событие |\n|---|---|\n| 01.10 | Иск |")
    assert CB.existing_brief(db.case(a)) is not None
    assert any(btn.get("callback_data") == f"br:{a}" for row in case_buttons(db.case(a)) for btn in row)
    assert not any(btn.get("callback_data") == f"br:{b}" for row in case_buttons(db.case(b)) for btn in row)
    bot = _Bot(db); bot.api = _DocApi()
    BB.handle(bot, {"id": 1, "type": "private"}, 1, "")
    assert "2-100/2026" in bot.api.sent[-1][1] and bot.api.sent[-1][2][0][0]["callback_data"] == f"br:{a}"
    BB.handle(bot, {"id": 1, "type": "private"}, 1, "2-100")
    text = bot.api.sent[-1][1]
    assert "<b>Суть спора</b>" in text and "• <b>Требование:</b>" in text and "courtmon-registry" not in text
    assert "|---|" not in text and bot.api.docs[-1][2] == "Анализ дела 2-100_2026.md"
    BB.handle(bot, {"id": -5, "type": "group"}, -5, "2-100")
    assert "личном чате" in bot.api.sent[-1][1]
    # доверителю сводка недоступна
    db.tg_add_user(777, "Клиент", "client", "Сидоров")
    cb = _Bot(db)
    BC.handle(cb, {"id": 777, "type": "private"}, db.tg_user(777), "brief", "", "")
    assert "Анализ" not in cb.api.sent[-1][1] and "Суть спора" not in cb.api.sent[-1][1]
