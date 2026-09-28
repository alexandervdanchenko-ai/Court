"""Восполнение скрытых сведений о сторонах по делам с тем же УИД (данные вымышлены)."""
from pathlib import Path

from courtmon import parties as PT
from courtmon.db import Database
from courtmon.display import defendant, short_parties

HID = "Истец: Информация скрыта; Ответчик: Информация скрыта"
OPEN = "Истец: Сидоров Олег Павлович; Ответчик: ООО «Ромашка»; Прокурор: Прокурор района"
UID = "50RS0001-01-2025-000001-11"


def _db(tmp_path):
    return Database(Path(tmp_path) / "t.db")


def _case(db, **kw):
    data = {"category": "Гражданское дело (ГПК РФ)", "monitored": 1}
    data.update(kw)
    return db.save_case(data)


def test_hidden_detection():
    assert PT.has_hidden(HID) and PT.score(HID) == 0
    assert PT.has_hidden("") and PT.has_hidden("Истец: ***")
    assert not PT.has_hidden(OPEN) and PT.score(OPEN) > 0
    assert defendant(HID) == "" and short_parties(HID) == "стороны скрыты"
    assert defendant("Ответчик: Информация скрыта; Ответчик: Базаров") == "Базаров"


def test_merge_keeps_own_and_prefers_full_names():
    own = "Истец: Сидоров; Ответчик: Информация скрыта; Третье лицо: ГИТ в г. Москве"
    m = PT.merge(own, OPEN)
    assert "Сидоров Олег Павлович" in m and "Ромашка" in m and "ГИТ в г. Москве" in m
    assert "скрыта" not in m and m.count("Сидоров") == 1


def test_share_fills_hidden_parties_client_opponent(tmp_path):
    db = _db(tmp_path)
    a = _case(db, number="2-1/2025", uid=UID, instance="Первая инстанция", parties=OPEN, client="Сидоров")
    b = _case(db, number="33-2/2026", uid=UID.lower(), instance="Апелляция", parties=HID)
    c = _case(db, number="8Г-3/2026", uid=UID, instance="Кассация", parties="")
    other = _case(db, number="2-9/2025", uid="50RS0001-01-2025-000009-99", parties=HID)
    assert PT.share(db) == 2
    for cid in (b, c):
        row = db.case(cid)
        assert "Сидоров Олег Павлович" in row["parties"] and "скрыта" not in row["parties"]
        assert row["client"] == "Сидоров"
    assert db.case(a)["parties"] == OPEN
    assert db.case(other)["parties"] == HID                      # другой УИД — сведения не переносятся
    assert PT.share(db) == 0                                       # повторно ничего не меняется
    log = db.conn.execute("SELECT description FROM changes WHERE case_id = ?", (b,)).fetchall()
    assert any("тем же УИД" in r[0] and "2-1/2025" in r[0] for r in log)


def test_share_opponent_when_all_hidden(tmp_path):
    db = _db(tmp_path)
    a = _case(db, number="2-1/2025", uid=UID, parties=HID, client="Сидоров", opponent="ООО «Ромашка»")
    b = _case(db, number="33-2/2026", uid=UID, parties=HID)
    PT.share(db, [b])
    row = db.case(b)
    assert row["client"] == "Сидоров" and row["opponent"] == "ООО «Ромашка»" and row["parties"] == HID
    assert db.case(a)["opponent"] == "ООО «Ромашка»"


def test_apply_card_replaces_hidden_parties(tmp_path):
    from courtmon import monitor, sudrf
    db = _db(tmp_path)
    cid = _case(db, number="2-1/2025", parties=HID)
    card = sudrf.CaseCard(url="https://x.sudrf.ru/", number="2-1/2025")
    card.parties = [("ИСТЕЦ", "Сидоров Олег Павлович"), ("ОТВЕТЧИК", "ООО «Ромашка»")]
    monitor.apply_card(db, db.case(cid), card, None, download_acts=False)
    assert "Сидоров Олег Павлович" in db.case(cid)["parties"]
    card.parties = [("ИСТЕЦ", "Информация скрыта"), ("ОТВЕТЧИК", "Информация скрыта")]
    monitor.apply_card(db, db.case(cid), card, None, download_acts=False)
    assert "Сидоров Олег Павлович" in db.case(cid)["parties"]   # скрытые сведения не затирают опубликованные
