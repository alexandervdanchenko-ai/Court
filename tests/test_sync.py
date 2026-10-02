"""Синхронизация между компьютерами через общую папку: три базы, общий каталог журналов."""
import json
import time

import pytest

from courtmon import sync as SY
from courtmon.db import Database


def _court(db):
    return db.conn.execute("SELECT id FROM courts WHERE name LIKE 'Люберецкий%' LIMIT 1").fetchone()["id"]


@pytest.fixture
def three(tmp_path, monkeypatch):
    shared = tmp_path / "OneDrive" / "Общая"
    cases = tmp_path / "Дела"
    cases.mkdir()
    monkeypatch.setattr(SY, "_cases_root", lambda: cases)
    dbs = []
    for i in range(3):
        d = Database(tmp_path / f"pc{i}.db")
        d.set_setting("sync_node", f"node{i}")
        dbs.append(d)
    return dbs, shared, cases


def _sync_all(dbs, rounds=2):
    for _ in range(rounds):
        for d in dbs:
            SY.run_once(d)


def _case(db, url, client="Сидоров", **kw):
    return db.save_case(dict({"category": "Гражданское дело (ГПК РФ)", "number": "2-1/2026", "court_id": _court(db),
                              "url": url, "client": client, "monitored": 1}, **kw))


def test_merge_and_edit(three):
    (a, b, c), shared, cases = three
    ca = _case(a, "https://lubereckiy.mo.sudrf.ru/case/1", folder=str(cases / "Сидоров" / "2-1"))
    a.conn.execute("INSERT INTO events(case_id, event_date, name, fingerprint) VALUES (?, '01.10.2026', 'Подготовка', 'f1')", (ca,))
    a.add_change(ca, "Новое событие: Подготовка")
    a.set_setting("check_times", "08:00, 12:00")
    a.set_setting("esia_password", "секрет")                    # личная настройка — не передаётся
    _case(b, "https://lubereckiy.mo.sudrf.ru/case/1", client="")  # то же дело у коллеги (до синхронизации)
    _case(b, "https://lubereckiy.mo.sudrf.ru/case/2", client="Петров", number="2-2/2026")
    with pytest.raises(SY.SyncError):
        SY.enable(c, shared, "кор")
    for d in (a, b, c):
        SY.enable(d, shared, "общая фраза 123")
    with pytest.raises(SY.SyncError):
        SY.enable(Database(shared.parent / "x.db"), shared, "другая фраза 123")
    _sync_all((a, b, c))
    for d in (a, b, c):
        rows = {r["url"]: r for r in d.cases()} if hasattr(d, "cases") else None
        urls = sorted(r["url"] for r in d.conn.execute("SELECT url FROM cases"))
        assert urls == ["https://lubereckiy.mo.sudrf.ru/case/1", "https://lubereckiy.mo.sudrf.ru/case/2"], urls
        one = d.conn.execute("SELECT * FROM cases WHERE url LIKE '%/1'").fetchone()
        assert one["client"] == "Сидоров"                        # непустое значение важнее пустого
        assert one["folder"] == str(cases / "Сидоров" / "2-1")
        assert d.conn.execute("SELECT COUNT(*) FROM events WHERE case_id = ?", (one["id"],)).fetchone()[0] == 1
        assert d.get_setting("check_times") == "08:00, 12:00"
    assert c.get_setting("esia_password", "") == "" and b.get_setting("esia_password", "") == ""
    # правка на одном компьютере доходит до остальных; более поздняя правка побеждает
    cb = b.conn.execute("SELECT id FROM cases WHERE url LIKE '%/1'").fetchone()[0]
    b.update_case_fields(cb, notes="Позвонить доверителю")
    _sync_all((a, b, c))
    time.sleep(0.01)
    cc = c.conn.execute("SELECT id FROM cases WHERE url LIKE '%/1'").fetchone()[0]
    c.update_case_fields(cc, notes="Позвонил")
    _sync_all((a, b, c))
    for d in (a, b, c):
        assert d.conn.execute("SELECT notes FROM cases WHERE url LIKE '%/1'").fetchone()[0] == "Позвонил"
    # группа, план, удаление
    gid = a.add_group("Трудовые споры")
    a.add_to_group(gid, [ca])
    from courtmon import plan as PL
    PL.add(a, ca, "Подготовить возражения", "Возражения")
    _sync_all((a, b, c))
    assert c.conn.execute("SELECT COUNT(*) FROM case_group_members").fetchone()[0] == 1
    assert c.conn.execute("SELECT text FROM hearing_plan").fetchone()[0] == "Подготовить возражения"
    cp = c.conn.execute("SELECT id FROM cases WHERE url LIKE '%/2'").fetchone()[0]
    c.delete_case(cp)
    _sync_all((a, b, c))
    for d in (a, b, c):
        assert d.conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0] == 1


def test_journal_encrypted_and_offsets(three):
    (a, b, _c), shared, _cases = three
    SY.enable(a, shared, "общая фраза 123"); SY.enable(b, shared, "общая фраза 123")
    _case(a, "https://x.sudrf.ru/case/9", client="Иванов Иван")
    SY.run_once(a)
    raw = (shared / SY.DIR_NAME / "journal" / "node0.jsonl").read_text(encoding="ascii")
    assert "Иванов" not in raw and "x.sudrf" not in raw
    r1 = SY.run_once(b)
    assert r1["applied"] >= 1
    assert SY.run_once(b)["applied"] == 0                     # повторно не применяется
    # неполная строка в конце журнала (OneDrive ещё не докачал) не мешает
    with (shared / SY.DIR_NAME / "journal" / "node0.jsonl").open("a", encoding="ascii") as f:
        f.write("AAAA")
    assert SY.run_once(b)["applied"] == 0


def test_bot_decision_and_claims(three):
    (a, b, _c), shared, _cases = three
    now = 10_000.0
    n = [{"node": "node0", "alive": True, "bot": True, "started": now - 1000},
         {"node": "node1", "alive": True, "bot": True, "started": now - 500}]
    assert SY.bot_decision("node0", n, now) == (None, True)
    assert SY.bot_decision("node1", n, now) == (None, False)
    n[1]["bot_since"] = now - 100
    assert SY.bot_decision("node0", n, now) == ("node1", False)
    n[0]["bot_since"] = now - 50                               # два ведущих — остаётся взявший раньше
    assert SY.bot_decision("node0", n, now)[0] == "node1"
    n[1]["alive"] = False; n[0]["bot_since"] = None
    assert SY.bot_decision("node0", n, now) == (None, True)
    for d in (a, b):
        d.set_setting("sync_dir", str(shared))
    assert SY.claim(a, "check_x", now=now) == "wait"
    assert SY.claim(b, "check_x", now=now + 5) == "wait"
    assert SY.claim(a, "check_x", now=now + SY.SETTLE + 1) == "won"
    assert SY.claim(b, "check_x", now=now + SY.SETTLE + 6) == "lost"


def test_triggers_off_without_sync(tmp_path):
    d = Database(tmp_path / "solo.db")
    d.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "1", "court_id": _court(d), "monitored": 1})
    assert d.conn.execute("SELECT COUNT(*) FROM sync_outbox").fetchone()[0] == 0


def test_paths_and_acts(three):
    (a, b, _c), shared, cases = three
    for d in (a, b):
        SY.enable(d, shared, "общая фраза 123")
    ca = _case(a, "https://x.sudrf.ru/case/7")
    f = cases / "Сидоров" / "2-1" / "Решение.pdf"
    a.add_act(ca, "Решение", "https://x.sudrf.ru/act/7", str(f))
    _sync_all((a, b))
    row = b.conn.execute("SELECT saved_path FROM acts").fetchone()
    assert row[0] == str(f)
    j = (shared / SY.DIR_NAME / "journal" / "node0.jsonl").read_text(encoding="ascii").splitlines()
    key = SY.key_of(a)
    vals = [SY.unseal(key, x) for x in j]
    assert any(v["v"].get("saved_path") == "@cases/Сидоров/2-1/Решение.pdf" for v in vals if v.get("t") == "acts")


def test_service_claims_without_sync(tmp_path, monkeypatch, qtbot=None):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    from courtmon.service import Service
    from courtmon.paths import db_path
    svc = Service(Database(db_path()))
    assert svc.sync_enabled() is False and svc._claim("check_x") == "won"
    svc.timer.stop()
