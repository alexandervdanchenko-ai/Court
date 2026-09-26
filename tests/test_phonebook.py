"""Телефонный справочник судов: разбор страниц сайтов судов, обход сайта, хранение и изменения, окно программы."""
from pathlib import Path

import pytest

from courtmon import phonebook as PB

SAMPLE = (Path(__file__).parent / "data" / "phonebook_sample.html").read_text(encoding="utf-8")
BASE = "https://mitishy.mo.sudrf.ru/"


def test_header_and_links():
    h = PB.extract_header(SAMPLE)
    assert h["address"].startswith("141009") and h["email"] == "mitishy.mo@sudrf.ru"
    assert h["phones"] == ["(495)-586-24-44", "498-687-24-85"]
    links = PB.candidate_links(SAMPLE, BASE)
    assert BASE + "modules.php?name=information&rid=2" in links
    assert not any("vacance" in u for u in links)


def test_parse_table_and_text():
    p = PB.parse_page(SAMPLE, BASE + "modules.php?name=information&rid=2")
    e = {x["name"] or x["position"]: x for x in p["entries"]}
    assert e["Иванова Мария Петровна"]["position"] == "Председатель суда"
    assert e["Иванова Мария Петровна"]["section"] == "Судебный состав по гражданским делам"
    assert e["Сидорова А.А."]["phone"] == "8(495)588-36-83 доб. 125"
    assert e["Кузнецова Ольга Игоревна"]["room"] == "12" and e["Кузнецова Ольга Игоревна"]["section"] == "Отделы"
    assert e["Главный специалист"]["phone"] == "8(495)586-20-20"
    assert e["Экспедиция"]["phone"] == "8 (495) 586-22-44"
    assert p["files"][0]["url"].endswith("struct.pdf")


def test_phone_detection():
    assert PB.phones_in("Тел.: 8 (495) 586-24-44, факс 586-24-45") == ["8 (495) 586-24-44", "586-24-45"]
    assert PB.phones_in("141009, г. Мытищи, 2026 год") == []
    assert PB.judge_key("Петров Пётр Сергеевич") == PB.judge_key("Петров П.С.") == "петров п"


def _site():
    other = SAMPLE.replace("8(498)687-24-79", "8(498)687-24-99")
    return {
        BASE: (SAMPLE, BASE),
        "https://mitishy--mo.sudrf.ru/": (SAMPLE, BASE),          # старый адрес сайта перенаправляет на новый
        BASE + "modules.php?name=information": ('<a href="/modules.php?name=information&rid=2">Телефонный справочник</a>'
                                                '<a href="/modules.php?name=information&rid=5">Реквизиты госпошлины</a>', None),
        BASE + "modules.php?name=information&rid=2": (SAMPLE, None),
    }, other


def test_collect_save_and_diff(tmp_path):
    from courtmon.db import Database
    pages, changed_page = _site()

    def fetch(url):
        if url not in pages:
            raise RuntimeError("404")
        h, u = pages[url]
        return h, u or url
    data = PB.collect(fetch, "https://mitishy--mo.sudrf.ru/modules.php?name=sud_delo")
    assert data["header"]["email"] == "mitishy.mo@sudrf.ru"
    assert any(e["name"] == "Петров Пётр Сергеевич" for e in PB.all_entries(data))
    db = Database(tmp_path / "t.db")
    cid = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    assert PB.save(db, cid, data) == []                    # первая загрузка — без «изменений»
    pages[BASE + "modules.php?name=information&rid=2"] = (changed_page, None)
    data2 = PB.collect(fetch, BASE)
    ch = PB.save(db, cid, data2)
    assert any("Петров Пётр Сергеевич" in x and "8(498)687-24-99" in x for x in ch)
    r = PB.load(db, cid)
    assert r["changes"] == ch and r["updated_at"]
    PB.save(db, cid, None, "нет связи")                     # ошибка не стирает прежние сведения
    r = PB.load(db, cid)
    assert r["error"] == "нет связи" and PB.all_entries(r["data"])


def test_window_shows_court_and_search(tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from courtmon import paths
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    from courtmon.db import Database
    from courtmon.service import Service
    from courtmon.ui_phonebook import PhonebookWindow
    db = Database(tmp_path / "t.db")
    court = db.conn.execute("SELECT id, name FROM courts WHERE platform = 'sudrf' LIMIT 1").fetchone()
    db.conn.execute("INSERT INTO cases(category, court_id, number, judge, monitored) VALUES ('Гражданское', ?, '2-1/2026', 'Петров П.С.', 1)",
                    (court["id"],))
    db.conn.commit()
    pages, _ = _site()
    PB.save(db, court["id"], PB.collect(lambda u: (pages[u][0], pages[u][1] or u) if u in pages else (_ for _ in ()).throw(RuntimeError()), BASE))
    svc = Service(db)
    w = PhonebookWindow(db, svc)
    assert w.select_court(court["id"])
    names = [w.table.item(i, 2).text() for i in range(w.table.rowCount())]
    assert "Петров Пётр Сергеевич" in names
    row = names.index("Петров Пётр Сергеевич")
    assert "2-1/2026" in w.table.item(row, 2).toolTip()          # судья по нашему делу выделен
    assert "mitishy.mo@sudrf.ru" in w.header.toPlainText()
    w.select_court(-1); w.find.setText("586-20")
    assert w.table.rowCount() == 1 and w.table.item(0, 4).text() == "8(495)586-20-20"
    svc.timer.stop(); w.close()
