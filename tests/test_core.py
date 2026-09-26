"""Проверки без обращения к сайтам судов и без окон программы. Запускаются перед каждой сборкой.
Образцы страниц — искусственные (без персональных данных), повторяют разметку модуля «Судебное делопроизводство» sudrf.ru."""
from datetime import datetime

import pytest

from courtmon import bot_views, kartoteki, monitor, sudrf
from courtmon.db import Database
from courtmon.display import defendant, natural_key

URL = "https://test--mo.sudrf.ru/modules.php?name=sud_delo&srv_num=1&name_op=case&case_id=1&delo_id=1540006"


def page(number="ДЕЛО № 2-100/2026", title="Гражданские дела - первая инстанция", tabs=None):
    """Карточка дела: tabs — список (название вкладки, html содержимого)."""
    tabs = tabs if tabs is not None else [TAB_CASE, TAB_MOVE, TAB_SIDES]
    lis = "".join(f'<li id="tab{i}">{name}</li>' for i, (name, _b) in enumerate(tabs, 1))
    divs = "".join(f'<div id="cont{i}"><table><tr><th colspan="9">{name}</th></tr>{body}</table></div>'
                   for i, (name, body) in enumerate(tabs, 1))
    return (f'<html><head><title>Тестовый районный суд Московской области</title></head><body><div id="content">'
            f'<div class="title">{title}</div><div class="casenumber">{number}</div><ul>{lis}</ul>{divs}</div></body></html>')


def rows(*rs):
    return "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rs)


TAB_CASE = ("ДЕЛО", rows(("Уникальный идентификатор дела", "50RS0001-01-2026-000001-11"), ("Дата поступления", "10.01.2026"),
                         ("Судья", "Судьина Анна Петровна"), ("Дата рассмотрения", "20.03.2026"),
                         ("Результат рассмотрения", "Иск (заявление, жалоба) УДОВЛЕТВОРЕН")))
TAB_MOVE = ("ДВИЖЕНИЕ ДЕЛА", rows(("Наименование события", "Дата", "Время", "Место", "Результат", "Основание", "Примечание", "Дата размещения"),
                                  ("Регистрация иска (заявления, жалобы) в суде", "10.01.2026", "10:00", "", "", "", "", "10.01.2026"),
                                  ("Судебное заседание", "20.03.2026", "11:00", "зал 5", "Вынесено решение по делу", "", "", "20.03.2026")))
TAB_SIDES = ("СТОРОНЫ ПО ДЕЛУ", rows(("Вид лица, участвующего в деле", "Фамилия / наименование", "ИНН"),
                                     ("ИСТЕЦ", "Истцов Иван Иванович", ""), ("ОТВЕТЧИК", "ООО «Работодатель»", "")))
TAB_WRIT = ("ИСПОЛНИТЕЛЬНЫЕ ЛИСТЫ", rows(("Дата выдачи", "Серия, номер бланка", "Номер электронного ИД", "Статус", "Кому выдан / направлен"),
                                         ("05.05.2026", "", "50RS0001#2-100/2026#1", "Выдан", "Истцов И.И.")))


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "test.db")


def add(db, number="2-100/2026"):
    return db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": number, "url": URL, "monitored": 1})


# ---------- разбор карточки ----------
def test_parse_card_result_and_writ():
    card = sudrf.parse_card(page(tabs=[TAB_CASE, TAB_MOVE, TAB_SIDES, TAB_WRIT]), URL)
    assert card.number == "2-100/2026"
    assert card.uid == "50RS0001-01-2026-000001-11"
    assert monitor.case_result(card) == ("Иск (заявление, жалоба) УДОВЛЕТВОРЕН", "20.03.2026")
    assert card.info["Исполнительный лист 1"].startswith("выдан 05.05.2026; Выдан")
    assert len(card.events) == 2 and card.events[1].place == "зал 5"
    assert card.tabs == ["ДЕЛО", "ДВИЖЕНИЕ ДЕЛА", "СТОРОНЫ ПО ДЕЛУ", "ИСПОЛНИТЕЛЬНЫЕ ЛИСТЫ"]
    assert card.empty_tabs == []


def test_parse_material_number_and_koap_complaint():
    card = sudrf.parse_card(page("МАТЕРИАЛ № 3/10-5/2026", "Производство по материалам"), URL)
    assert card.number == "3/10-5/2026"
    koap = sudrf.parse_card(page("ДЕЛО № 16-1/2026", "Дела об административных правонарушениях - жалобы на вступившие "
                                 "в законную силу решения, постановления", [("ЖАЛОБА", TAB_CASE[1])]), URL)
    assert koap.info.get("Результат рассмотрения")
    assert kartoteki.classify_title(koap.title) == ("offense", 3)


def test_unavailable_tab_detected():
    card = sudrf.parse_card(page(tabs=[TAB_CASE, ("ДВИЖЕНИЕ ДЕЛА", rows(("Информация временно недоступна",))), TAB_SIDES]), URL)
    assert "ДВИЖЕНИЕ ДЕЛА" in card.empty_tabs


# ---------- учёт изменений и сбоев ----------
def test_apply_card_partial_and_restore(db):
    cid = add(db)
    full = sudrf.parse_card(page(), URL)
    monitor.apply_card(db, db.case(cid), full, None, download_acts=False)
    c = db.case(cid)
    assert c["result"] and c["decision_date"] == "20.03.2026" and c["entry_date"] == "10.01.2026"
    assert c["state"] == "Рассмотрено" and c["check_status"] == "ok"

    broken = sudrf.parse_card(page(tabs=[TAB_CASE, TAB_SIDES]), URL)       # вкладка движения не загрузилась
    out = monitor.apply_card(db, db.case(cid), broken, None, download_acts=False)
    assert any(x.startswith("Сбой проверки") for x in out)
    assert not any("удалено событие" in x.lower() for x in out)             # это не удаление событий
    assert db.case(cid)["check_status"] == "partial"
    assert monitor.apply_card(db, db.case(cid), broken, None, download_acts=False) == []   # без повторов

    out = monitor.apply_card(db, db.case(cid), full, None, download_acts=False)
    assert out == ["Проверка восстановлена: Сведения с сайта суда снова получены полностью (ранее: "
                   "не загрузились вкладки «Движение дела»)"]


def test_record_check_error_once(db):
    cid = add(db)
    assert len(monitor.record_check(db, cid, monitor.CHECK_ERROR, "Сайт не отвечает")) == 1
    assert monitor.record_check(db, cid, monitor.CHECK_ERROR, "Сайт не отвечает") == []
    assert monitor.record_check(db, cid, monitor.CHECK_OK)[0].startswith("Проверка восстановлена")


def test_new_writ_is_reported(db):
    cid = add(db)
    monitor.apply_card(db, db.case(cid), sudrf.parse_card(page(), URL), None, download_acts=False)
    out = monitor.apply_card(db, db.case(cid), sudrf.parse_card(page(tabs=[TAB_CASE, TAB_MOVE, TAB_SIDES, TAB_WRIT]), URL),
                             None, download_acts=False)
    assert any(x.startswith("Исполнительный лист:") for x in out)


# ---------- бот ----------
def test_defendant_always_shown(db):
    cid = add(db)
    monitor.apply_card(db, db.case(cid), sudrf.parse_card(page(), URL), None, download_acts=False)
    c = db.case(cid)
    assert "Ответчик: ООО Работодатель" in bot_views.defn(c)
    db.update_case_fields(cid, opponent="ГУ МВД")
    assert bot_views.defn(db.case(cid)) == "Ответчик: ГУ МВД"
    db.update_case_fields(cid, opponent=None, parties="")
    assert bot_views.defn(db.case(cid)) == "Ответчик: не указан"
    line = bot_views.hearing_lines(db, [(datetime(2026, 3, 20, 11), db.case(cid), "Судебное заседание", "")])[0]
    assert "Ответчик:" in line


def test_person_roles():
    assert defendant("Ф.И.О. лица: Петров Пётр Петрович") == "Петров П.П."
    assert defendant("Привлекаемое лицо: Сидорова А.Б.; Защитник: Адвокатов В.Г.") == "Сидорова А.Б."


def test_parse_period_and_change_text():
    a, b = bot_views.parse_period("01.10-07.10")
    assert (a.day, a.month, (b - a).days) == (1, 10, 7)
    assert bot_views.parse_period("абракадабра") is None
    assert bot_views.change_text("Судья", "Изменено «Судья»: было «А», стало «Б»") == "Судья: А → Б"


def test_natural_order():
    assert sorted(["2-1370/2026", "2-240/2026"], key=natural_key) == ["2-240/2026", "2-1370/2026"]


def test_uid_style_link_is_card():
    url = ("https://kalininsky--twr.sudrf.ru/modules.php?name=sud_delo&name_op=case&_uid=ce493795-f4d5-4b3a-8b1f-fddc2dc2f603"
           "&_deloId=1540005&_caseType=0&_new=0&srv_num=2&_hideJudge=1")
    assert sudrf.is_card_url(url)
    v = sudrf.card_url_variants(url)
    assert v[0] == url and "case_uid=ce493795-f4d5-4b3a-8b1f-fddc2dc2f603" in v[1] and "delo_id=1540005" in v[1]


def test_no_card_case_is_named_and_marked(db):
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "client": "Иванов", "monitored": 1})
    assert monitor.case_label(db.case(cid)) == "дело без номера — суд не указан — доверитель Иванов"
    monitor.record_check(db, cid, monitor.CHECK_ERROR, monitor.NO_CARD_TEXT)
    assert db.case(cid)["check_status"] == "error"
