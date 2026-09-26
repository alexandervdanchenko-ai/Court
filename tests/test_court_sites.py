"""Актуализация адресов сайтов судов субъекта РФ: разбор перечней судов и сверка со справочником программы."""
from courtmon import court_sites as CS

PORTAL = """<html><body><form><select name="court_subj"><option value="50">Московская область</option></select></form>
<ul class="search-results">
<li><b>Балашихинский городской суд Московской области</b> | Московская область<br>Классный код: 50RS0001<br>
Адрес: 143907, Московская обл., г. Балашиха, шоссе Энтузиастов, д. 39 А<br>Телефон: 8(495)521-16-71<br>
E-mail: balashihinsky.mo@sudrf.ru<br>Официальный сайт: <a href="http://balashihinsky.mo.sudrf.ru">http://balashihinsky.mo.sudrf.ru</a></li>
<li><b>Мытищинский городской суд Московской области</b><br>Классный код: 50RS0028<br>
Адрес: 141009, Московская обл., г. Мытищи, ул. Колонцова, д. 15<br>Официальный сайт: <a href="http://mitishy-new.mo.sudrf.ru">http://mitishy-new.mo.sudrf.ru</a></li>
<li><b>Новый городской суд Московской области</b><br>Классный код: 50RS0099<br>
Официальный сайт: <a href="http://novy.mo.sudrf.ru">http://novy.mo.sudrf.ru</a></li>
<li><b>Судебный участок № 1 мирового судьи</b><br>Классный код: 50MS0001<br>
Официальный сайт: <a href="http://1.mo.msudrf.ru">http://1.mo.msudrf.ru</a></li>
<li><b>Арбитражный суд Московской области</b><br>Официальный сайт: <a href="https://asmo.arbitr.ru">https://asmo.arbitr.ru</a></li>
</ul><a href="https://ej.sudrf.ru">Подача документов</a></body></html>"""

COURT_PAGE = """<html><body><div id="content"><ul>
<li><a href="http://balashihinsky.mo.sudrf.ru">Балашихинский городской суд</a><br>143907, Московская обл., г. Балашиха<br>8(495)521-16-71</li>
<li><a href="http://vidnoe.mo.sudrf.ru">Видновский городской суд</a><br>142700, Московская обл., г. Видное</li>
</ul></div></body></html>"""


def test_parse_portal_list():
    items = CS.parse_court_list(PORTAL, CS.SEARCH_URL.format(code="50"))
    by = {x["name"]: x for x in items}
    b = by["Балашихинский городской суд Московской области"]
    assert b["code"] == "50RS0001" and b["site"] == "https://balashihinsky.mo.sudrf.ru"
    assert b["address"].startswith("143907") and b["email"] == "balashihinsky.mo@sudrf.ru"
    assert not any("Арбитражный" in n for n in by)              # не на sudrf.ru
    assert "Подача документов" not in by


def test_parse_court_site_list():
    items = CS.parse_court_list(COURT_PAGE, "https://mitishy.mo.sudrf.ru/modules.php?name=sud")
    assert [(x["name"], x["site"]) for x in items] == [("Балашихинский городской суд", "https://balashihinsky.mo.sudrf.ru"),
                                                      ("Видновский городской суд", "https://vidnoe.mo.sudrf.ru")]


def test_apply_updates_adds_and_moves_case_links(tmp_path):
    from courtmon.db import Database
    db = Database(tmp_path / "t.db")
    region = "Московская область"
    mit = db.conn.execute("SELECT * FROM courts WHERE name LIKE 'Мытищинский%'").fetchone()
    assert "mitishy" in mit["url"]
    db.conn.execute("INSERT INTO cases(category, court_id, number, url, monitored) VALUES ('Гражданское', ?, '2-5/2026', ?, 1)",
                    (mit["id"], "https://mitishy--mo.sudrf.ru/modules.php?name=sud_delo&case_id=1"))
    db.conn.commit()
    items = [x for x in CS.parse_court_list(PORTAL, CS.SEARCH_URL.format(code="50")) if x["code"][2:4] != "MS"]
    rep = CS.apply(db, region, items)
    assert any("Мытищинский" in x and "mitishy-new.mo.sudrf.ru" in x for x in rep["updated"])
    assert rep["cases"] == 1
    url = db.conn.execute("SELECT url FROM cases WHERE number = '2-5/2026'").fetchone()["url"]
    assert url.startswith("https://mitishy-new.mo.sudrf.ru/") and "case_id=1" in url
    assert any("Новый городской суд" in x for x in rep["added"])
    new = db.conn.execute("SELECT * FROM courts WHERE name = 'Новый городской суд Московской области'").fetchone()
    assert new["enabled"] == 0 and new["vnkod"] == "50RS0099" and new["region"] == region
    bal = db.conn.execute("SELECT vnkod FROM courts WHERE name LIKE 'Балашихинский%'").fetchone()
    assert bal["vnkod"] == "50RS0001"
    assert rep["missing"]                                        # остальные суды области не вошли в образец перечня
    assert CS.apply(db, region, items)["updated"] == []           # повторная сверка — без изменений
    assert "Изменён адрес сайта" in CS.report_text(region, rep, "sudrf.ru")


def test_region_code_and_name_key():
    assert CS.region_code("Тверская область") == "69"
    assert CS.name_key("Королёвский городской суд Московской области") == "королевский городской суд"


def test_fetch_list_falls_back_to_court_site(tmp_path):
    from courtmon.db import Database
    db = Database(tmp_path / "t.db")
    asked = []

    def fetch(url):
        asked.append(url)
        if "sudrf.ru/index.php" in url:
            raise RuntimeError("портал недоступен")
        return COURT_PAGE, url
    items, source = CS.fetch_list(fetch, "Московская область", db)
    assert source.endswith("modules.php?name=sud") and len(items) == 2
    assert asked[0] == CS.SEARCH_URL.format(code="50")
    items, _ = CS.fetch_list(lambda u: (PORTAL, u), "Московская область", db)
    assert not any(x["code"].startswith("50MS") for x in items) and len(items) == 3
