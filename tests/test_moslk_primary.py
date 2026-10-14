"""Личный кабинет mos-gorsud.ru: «Заведён первичный документ № …» — материал ставится в мониторинг автоматически."""
from courtmon import moslk
from courtmon import mosgorsud as MG


def _db(tmp_path):
    from courtmon.db import Database
    return Database(tmp_path / "t.db")


def _items(days_ago=1):
    """Записи из образца страницы; даты подачи сдвинуты относительно сегодняшнего дня (тест не зависит от даты)."""
    from datetime import datetime, timedelta
    rows = MG.parse_lk_docs(open("tests/data/mos_lk_docs.html", encoding="utf-8").read())
    d = (datetime.now() - timedelta(days=days_ago)).strftime("%d.%m.%Y 10:00:00")
    return [dict(r, filed=d) for r in rows]


def test_primary_auto_added(tmp_path):
    db = _db(tmp_path)
    moslk.sync(db, "doc", _items())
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
    moslk.sync(db, "doc", _items())
    ch = moslk.auto_add_primary(db, add=lambda d, rows, df: [(rows[0]["url"], "ошибка: сайт недоступен", "", "", None)])
    assert ch == [] and len(moslk.primary_to_add(db)) == 1     # повторная попытка при следующем чтении


def test_deleted_case_not_readded(tmp_path):
    """Дело, удалённое пользователем вручную (не добавленное автоматически), по записи кабинета не возвращается."""
    db = _db(tmp_path)
    moslk.sync(db, "doc", _items())
    url = moslk.primary_to_add(db)[0]["url"]
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    cid = db.conn.execute("INSERT INTO cases(category, court_id, number, url, monitored) VALUES ('Уголовное', ?, '1', ?, 1)",
                          (court, url)).lastrowid
    db.conn.commit()
    db.delete_case(cid)
    assert db.is_deleted(url) and moslk.primary_to_add(db) == []
    assert all(x["url"] != url for x in moslk.missing_cases(db))


def test_duplicate_removal_not_remembered(tmp_path):
    db = _db(tmp_path)
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    url = "https://mos-gorsud.ru/rs/x/services/cases/civil/details/abc"
    cid = db.conn.execute("INSERT INTO cases(category, court_id, number, url) VALUES ('Гражданское', ?, '1', ?)",
                          (court, url)).lastrowid
    db.conn.commit()
    db.delete_case(cid, remember=False)
    assert not db.is_deleted(url)


def test_old_primary_not_added(tmp_path):
    """Давние записи (дочитанные с дальних страниц списка) в мониторинг автоматически не ставятся."""
    db = _db(tmp_path)
    moslk.sync(db, "doc", _items(days_ago=moslk.PRIMARY_DAYS + 10))
    assert moslk.primary_to_add(db) == []


def test_deleted_list_synced():
    from courtmon import sync
    assert "deleted_cases" in sync.TABLES


def test_deep_read_not_repeated(monkeypatch):
    """Все страницы читаются один раз; при неизменном числе записей на сайте — только первые страницы."""
    import contextlib
    from courtmon import cdp
    opened = []

    class Tab:
        url = ""
        def navigate(self, url, timeout=0):
            self.url = url; opened.append(url)
        def wait(self, *a, **k):
            return True
        def eval(self, *a, **k):
            return self.url

    class FakeChrome:
        def __init__(self, *a):
            pass
        def running(self):
            return True
        @contextlib.contextmanager
        def background_tab(self):
            yield Tab()
    monkeypatch.setattr(cdp, "Chrome", FakeChrome)
    monkeypatch.setattr(MG, "lk_logged_in", lambda html: True)
    monkeypatch.setattr(MG, "lk_pages", lambda html: 10)
    monkeypatch.setattr(MG, "lk_total", lambda html: 100)
    monkeypatch.setattr(MG, "lk_page_url", lambda html, page, url: None)
    n = [0]

    def rows(html, url=None):
        n[0] += 1
        return [{"id": str(n[0])}]
    monkeypatch.setattr(MG, "parse_lk_docs", rows)
    monkeypatch.setattr(MG, "parse_lk_access", rows)
    monkeypatch.setattr(moslk, "KINDS", {"doc": ("Мои документы", "https://mos-gorsud.ru/lk/docs")})
    totals = {}
    moslk.fetch(0, pages=2, known={"doc": 5}, read_totals={}, totals_out=totals)
    assert len(opened) == 10 and totals == {"doc": 100}      # первое чтение — все страницы
    opened.clear()
    moslk.fetch(0, pages=2, known={"doc": 50}, read_totals=totals, totals_out={})
    assert len(opened) == 2                                    # число записей на сайте не изменилось
    opened.clear()
    moslk.fetch(0, pages=2, known={"doc": 50}, read_totals={"doc": 99}, totals_out={})
    assert len(opened) == 10                                   # на сайте появились новые записи
