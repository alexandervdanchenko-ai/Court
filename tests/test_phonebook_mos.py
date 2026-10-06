"""Телефонный справочник судов г. Москвы (портал mos-gorsud.ru): разделы судов, контакты, судьи, помощники и секретари.

Разметка страниц ниже — типовые варианты публикации (таблица аппаратов судей, карточки сотрудников, личная страница
судьи); разборщик не опирается на конкретные классы вёрстки портала."""
from courtmon import phonebook as PB
from courtmon import phonebook_mos as M

B = "https://www.mos-gorsud.ru"
MAIN = f"""<html><head><title>Бутырский районный суд</title></head><body>
<nav><a href="/rs/butyrskij/info/structure">Структура суда</a> <a href="/rs/butyrskij/info/contacts">Контакты</a>
<a href="/rs/meshchanskij/info/structure/judges">Судьи Мещанского суда</a>
<a href="/rs/butyrskij/services/cases/civil">Гражданские дела</a> <a href="/rs/butyrskij/news">Новости</a></nav>
<div class="court-info"><p>Адрес: 127015, г. Москва, ул. Бутырская, д. 1</p><p>Телефон: 8 (495) 111-22-33</p>
<p>E-mail: butyrsky.msk@sudrf.ru</p></div>
<footer>Московский городской суд, тел. 8 (499) 999-99-99, mgs@mos-gorsud.ru, г. Москва</footer>
</body></html>"""
STRUCTURE = """<html><head><title>Структура суда</title></head><body><h1>Структура суда</h1>
<ul><li><a href="/rs/butyrskij/info/structure/judges">Судьи</a></li>
<li><a href="/rs/butyrskij/info/structure/judges-assistant">Аппараты судей</a></li>
<li><a href="/rs/butyrskij/info/structure/kancelyariya">Канцелярия по гражданским делам</a></li></ul></body></html>"""
JUDGES = """<html><head><title>Судьи</title></head><body><h1>Судьи</h1>
<div class="judge"><a href="/rs/butyrskij/info/structure/judges/1"><img src="a.jpg"></a>
<a href="/rs/butyrskij/info/structure/judges/1">Петров Пётр Сергеевич</a><span>Председатель суда</span></div>
<div class="judge"><a href="/rs/butyrskij/info/structure/judges/2">Иванова Ирина Ивановна</a><span>Судья</span></div>
<div class="judge"><a href="/rs/butyrskij/info/structure/judges/3">Смирнов Олег Павлович</a><span>Судья</span></div>
</body></html>"""
ASSIST = """<html><head><title>Аппараты судей</title></head><body><h1>Аппараты судей</h1>
<table><tr><th>Судья</th><th>Помощник судьи</th><th>Секретарь судебного заседания</th><th>Телефон</th><th>Кабинет</th></tr>
<tr><td>Иванова Ирина Ивановна</td><td>Кузнецова Анна Олеговна</td><td>Орлов Денис Игоревич</td>
<td>8 (495) 111-22-44</td><td>305</td></tr>
<tr><td>Петров Пётр Сергеевич</td><td>Соколова Мария Андреевна</td><td>Белова Ольга Сергеевна</td>
<td>8 (495) 111-22-55</td><td>101</td></tr></table></body></html>"""
KANC = """<html><head><title>Канцелярия</title></head><body><h1>Канцелярия по гражданским делам</h1>
<p>Начальник отдела: Морозова Светлана Викторовна</p><p>Телефон: 8 (495) 111-22-66</p><p>Кабинет: 110</p>
<p>Экспедиция — 8 (495) 111-22-77</p></body></html>"""
JUDGE3 = """<html><head><title>Смирнов Олег Павлович</title></head><body><h1>Смирнов Олег Павлович</h1>
<div>Судья</div><div>Кабинет: 412</div><div>Помощник судьи: Зайцева Елена Викторовна</div>
<div>Секретарь судебного заседания: Новиков Артём Сергеевич</div><div>Телефон: 8 (495) 111-22-88</div></body></html>"""
NOT_FOUND = "<html><head><title>Ошибка 404 — страница не найдена</title></head><body><h1>Страница не найдена</h1></body></html>"


def site():
    return {
        f"{B}/rs/butyrskij": MAIN,
        f"{B}/rs/butyrskij/info/structure": STRUCTURE,
        f"{B}/rs/butyrskij/info/structure/judges": JUDGES,
        f"{B}/rs/butyrskij/info/structure/judges-assistant": ASSIST,
        f"{B}/rs/butyrskij/info/structure/kancelyariya": KANC,
        f"{B}/rs/butyrskij/info/structure/judges/1": "<h1>Петров Пётр Сергеевич</h1>" + "x" * 100,
        f"{B}/rs/butyrskij/info/structure/judges/3": JUDGE3,
    }


def fetcher(pages, log=None):
    def fetch(url):
        if log is not None:
            log.append(url)
        return pages.get(url, NOT_FOUND), url
    return fetch


def test_header_ignores_portal_footer():
    h = M.mos_header(MAIN)
    assert h["phones"] == ["8 (495) 111-22-33"] and h["email"] == "butyrsky.msk@sudrf.ru"
    assert h["address"].startswith("127015, г. Москва, ул. Бутырская")


def test_links_stay_within_court_section():
    links = M.links_of(MAIN, f"{B}/rs/butyrskij", "/rs/butyrskij")
    assert f"{B}/rs/butyrskij/info/contacts" in links and f"{B}/rs/butyrskij/info/structure" in links
    assert not any("meshchanskij" in u or "/services/" in u or "/news" in u for u in links)


def test_table_row_with_judge_assistant_secretary():
    p = PB.parse_page(ASSIST, f"{B}/rs/butyrskij/info/structure/judges-assistant", cards=True)
    e = {x["name"]: x for x in p["entries"]}
    assert e["Кузнецова Анна Олеговна"]["position"] == "Помощник судьи"
    assert e["Орлов Денис Игоревич"]["position"] == "Секретарь судебного заседания"
    assert e["Орлов Денис Игоревич"]["phone"] == "8 (495) 111-22-44" and e["Орлов Денис Игоревич"]["room"] == "305"
    assert e["Иванова Ирина Ивановна"]["section"] == "Аппарат судьи Иванова Ирина Ивановна"
    assert e["Иванова Ирина Ивановна"]["position"] == "Судья"


def test_cards_on_judge_page():
    p = PB.parse_page(JUDGE3, f"{B}/rs/butyrskij/info/structure/judges/3", cards=True)
    e = {x["name"]: x for x in p["entries"]}
    assert e["Смирнов Олег Павлович"]["position"] == "Судья" and e["Смирнов Олег Павлович"]["room"] == "412"
    assert e["Зайцева Елена Викторовна"]["position"] == "Помощник судьи"
    assert e["Новиков Артём Сергеевич"]["phone"] == "8 (495) 111-22-88"
    assert all(x["section"] == "Аппарат судьи Смирнов Олег Павлович" for x in p["entries"])


def test_collect_moscow_court():
    log = []
    data = M.collect(fetcher(site(), log), f"{B}/rs/butyrskij/services/cases/civil/details/x",
                     judges={PB.judge_key("Смирнов О.П.")})
    assert data["site"] == f"{B}/rs/butyrskij" and data["header"]["email"] == "butyrsky.msk@sudrf.ru"
    es = PB.all_entries(data)
    by = {(e["name"], e["position"]): e for e in es}
    assert by[("Кузнецова Анна Олеговна", "Помощник судьи")]["phone"] == "8 (495) 111-22-44"
    assert by[("Морозова Светлана Викторовна", "Начальник отдела")]["phone"] == "8 (495) 111-22-66"
    assert any(e["position"] == "Экспедиция" and e["phone"] == "8 (495) 111-22-77" for e in es)
    # у Смирнова на странице аппаратов сведений нет — прочитана его личная страница
    assert by[("Новиков Артём Сергеевич", "Секретарь судебного заседания")]["section"].endswith("Смирнов Олег Павлович")
    assert f"{B}/rs/butyrskij/info/structure/judges/3" in log
    assert f"{B}/rs/butyrskij/info/structure/judges/1" not in log      # аппарат Петрова уже известен
    assert not any("meshchanskij" in u for u in log)
    # судья без телефона со страницы «Судьи» не дублирует запись с телефоном
    assert len([e for e in es if e["name"] == "Иванова Ирина Ивановна"]) == 1


def test_resolve_moscow_sections():
    found = {"/rs/butyrskij": "Бутырский районный суд", "/rs/khamovnicheskij": ""}
    assert M.resolve(None, "Бутырский районный суд г. Москвы", found) == f"{B}/rs/butyrskij"
    assert M.resolve(None, "Хамовнический районный суд г. Москвы", found) == f"{B}/rs/khamovnicheskij"
    assert M.resolve(None, "Московский городской суд", {}) == f"{B}/mgs"
    pages = {f"{B}/rs/savelovskij": "<h1>Савеловский районный суд города Москвы</h1>" + "текст " * 30}
    assert M.resolve(fetcher(pages), "Савёловский районный суд г. Москвы", {}) == f"{B}/rs/savelovskij"
    assert M.resolve(fetcher({}), "Троицкий районный суд г. Москвы", {}) == ""
    assert "troickij" in M.translit_variants("троицкий") and "troitskij" in M.translit_variants("троицкий")
    links = M.discover(fetcher({f"{B}/": '<a href="/rs/butyrskij">Бутырский районный суд</a><a href="/mgs">МГС</a>'}))
    assert links == {"/rs/butyrskij": "Бутырский районный суд"}


def test_moscow_courts_in_phonebook_and_case_contacts(tmp_path):
    from courtmon.db import Database
    db = Database(tmp_path / "t.db")
    court = db.conn.execute("SELECT id FROM courts WHERE name = 'Бутырский районный суд г. Москвы'").fetchone()["id"]
    db.conn.execute("UPDATE courts SET url = ? WHERE id = ?", (f"{B}/rs/butyrskij", court))
    db.conn.execute("INSERT INTO cases(category, court_id, number, judge, monitored) VALUES "
                    "('Гражданское', ?, '02-1/2026', 'Ивановой И.И.', 1)", (court,))
    db.conn.commit()
    rows = PB.courts_with_cases(db)
    assert rows[0][0] == court and rows[0][3] == 1                    # суды с делами — первыми
    moscow = [r for r in rows if "г. Москвы" in r[1]]
    assert len(moscow) >= 30                                         # все районные суды Москвы
    assert any(r[1] == "Московский городской суд" for r in rows)
    db.set_setting("phonebook_moscow", "0")
    assert [r[0] for r in PB.courts_with_cases(db) if "Москв" in r[1]] == [court]
    assert PB.judges_of(db, court) == {"ивановой и"}
    PB.save(db, court, M.collect(fetcher(site()), f"{B}/rs/butyrskij"))
    c = db.conn.execute("SELECT * FROM cases").fetchone()
    info = PB.case_contacts(db, c)
    names = [s["name"] for s in info["staff"]]
    assert names[0] == "Иванова Ирина Ивановна"                       # «Ивановой И.И.» в карточке дела — то же лицо
    assert {"Кузнецова Анна Олеговна", "Орлов Денис Игоревич"} <= set(names)
    assert info["phones"] == ["8 (495) 111-22-33"]
    assert PB.same_judge("Ивановой И.И.", "Иванова Ирина Ивановна") and not PB.same_judge("Иванов И.И.", "Петров И.И.")
    from courtmon import mobile
    snap = mobile.build(db)
    assert snap["cases"][0]["contacts"]["staff"][0]["name"] == "Иванова Ирина Ивановна"
