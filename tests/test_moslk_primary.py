"""Личный кабинет mos-gorsud.ru: «Заведён первичный документ № …» — материал ставится в мониторинг автоматически."""
from courtmon import moslk
from courtmon import mosgorsud as MG


def _db(tmp_path):
    from courtmon.db import Database
    return Database(tmp_path / "t.db")


def test_primary_auto_added(tmp_path):
    db = _db(tmp_path)
    html = open("tests/data/mos_lk_docs.html", encoding="utf-8").read()
    moslk.sync(db, "doc", MG.parse_lk_docs(html))
    items = moslk.primary_to_add(db)
    assert len(items) == 1 and items[0]["number"] == "3/12-0189/2026"
    assert "/criminal-materials/details/" in items[0]["url"]
    calls = []
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]

    def fake_add(db_, rows, defaults):
        calls.append((rows, defaults))
        cid = db_.conn.execute("INSERT INTO cases(category, court_id, number, url, client, monitored) "
                               "VALUES ('Уголовное', ?, '3/12-0189/2026', ?, ?, 1)",
                               (court, rows[0]["url"], rows[0]["client"])).lastrowid
        db_.conn.commit()
        return [(rows[0]["url"], "добавлено", "", "", cid)]
    ch = moslk.auto_add_primary(db, add=fake_add)
    assert len(calls) == 1 and calls[0][1]["monitored"] is True
    assert len(ch) == 1 and "поставлен в мониторинг автоматически" in ch[0][2]
    cid = ch[0][1]
    assert db.conn.execute("SELECT case_id FROM mos_lk WHERE status LIKE 'Заведён первичный%'").fetchone()[0] == cid
    assert moslk.primary_to_add(db) == []                      # уже в реестре
    db.delete_case(cid)
    assert moslk.primary_to_add(db) == []                      # удалён пользователем — повторно не добавляется


def test_primary_not_added_when_site_fails(tmp_path):
    db = _db(tmp_path)
    moslk.sync(db, "doc", MG.parse_lk_docs(open("tests/data/mos_lk_docs.html", encoding="utf-8").read()))
    ch = moslk.auto_add_primary(db, add=lambda d, rows, df: [(rows[0]["url"], "ошибка: сайт недоступен", "", "", None)])
    assert ch == [] and len(moslk.primary_to_add(db)) == 1     # повторная попытка при следующем чтении
