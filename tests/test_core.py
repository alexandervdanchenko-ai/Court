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
    assert "Ответчик: Работодатель" in bot_views.defn(c)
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
    assert "_hideJudge=0" in v[0] and v[1] == url and "case_uid=ce493795-f4d5-4b3a-8b1f-fddc2dc2f603" in v[2] and "delo_id=1540005" in v[2]


def test_no_card_case_is_named_and_marked(db):
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "client": "Иванов", "monitored": 1})
    assert monitor.case_label(db.case(cid)) == "дело без номера — суд не указан — доверитель Иванов"
    monitor.record_check(db, cid, monitor.CHECK_ERROR, monitor.NO_CARD_TEXT)
    assert db.case(cid)["check_status"] == "error"


# ---------- Верховный Суд и Конституционный Суд (искусственные образцы по разметке сайтов) ----------
VS_PAGE = """<html><body><div>Сбросить настройки</div><div>English</div><h1>Карточка производства</h1>
<div><span>5-КГ26-1-К2.&nbsp;</span><span>Жалоба</span></div><div>01.06.2026</div>
<div>Ключевые сведения</div><div><div>Дата поступления:</div><div>01.06.2026</div></div>
<div><div>Суд 1-й инстанции:</div><div>Тестовый районный суд. Решение от 01.02.2025.<br>Номер дела 1-й инстанции: 2-100/2025</div></div>
<div><div>Участники</div></div><div><div>В интересах:</div><div><span>ИСТЦОВ ИВАН ИВАНОВИЧ</span></div></div>
<div>Ход рассмотрения</div><div><span>1</span><div><div>10.07.2026</div><div>Отказано в передаче жалобы для рассмотрения в судебном заседании</div></div></div>
<div>ВЕРХОВНЫЙ СУД РОССИЙСКОЙ ФЕДЕРАЦИИ</div><div>Общая информация</div></body></html>"""

KS_PAGE = """<html><body><form name="statusSearchForm" action="CurrentStatus.php"></form><ol class="container list-hover">
<li class="row"><span class="col-md-2">100/15-01/2026</span> <span class="col-md-5">ИСТЦОВ ИВАН ИВАНОВИЧ</span>
<span class="col-md-5">Находится на предварительном изучении</span></li></ol></body></html>"""


def test_supreme_court_card(db):
    from courtmon import highcourts as H
    url = "https://www.vsrf.ru/lk/practice/claims/21-1"
    card = H.parse_vsrf_card(VS_PAGE, url)
    assert card.number == "5-КГ26-1-К2" and card.instance == "Верховный Суд РФ"
    assert card.info["Номер дела в первой инстанции"] == "2-100/2025"
    assert card.info["Суд (судебный участок) первой инстанции"] == "Тестовый районный суд"
    assert monitor.case_result(card)[1] == "10.07.2026"
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "url": url, "monitored": 1})
    monitor.apply_card(db, db.case(cid), card, None, download_acts=False)
    c = db.case(cid)
    assert c["court_name"] == "Верховный Суд Российской Федерации" and c["state"] == "Рассмотрено"
    assert bot_views.defn(c) == "Заявитель: Истцов И.И."


def test_constitutional_court_status_change(db):
    from courtmon import highcourts as H
    url = H.ksrf_url("100/15-01/2026")
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "url": url, "monitored": 1})
    monitor.apply_card(db, db.case(cid), H.parse_ksrf(KS_PAGE, url), None, download_acts=False)
    assert db.case(cid)["instance"] == "Конституционный Суд РФ"
    changed = KS_PAGE.replace("Находится на предварительном изучении", "Вынесено определение от 01.10.2026")
    out = monitor.apply_card(db, db.case(cid), H.parse_ksrf(changed, url), None, download_acts=False)
    assert any("Состояние обращения" in x for x in out) and db.case(cid)["state"] == "Рассмотрено"


def test_high_court_numbers_recognized():
    from courtmon.parsing_input import detect
    assert detect("5-КФ26-3174-К2")["platform"] == "vsrf"
    assert detect("7443/15-01/2026")["platform"] == "ksrf"
    assert detect("8Г-30619/2023")["platform"] is None


# ---------- новое оформление модуля sudrf (сайты ряда регионов) ----------
V4_CARD = """<html><head><title>Тестовый районный суд Тверской области</title></head><body><div id="modSdpContent">
<div id="search_results"><div class="name-instanse"> Гражданские дела - первая инстанция </div>
<div class="container" id="case_window"><div class="case-num">ДЕЛО № 2-5/2026 ~ М1/2026</div>
<ul id="case_bookmarks"><li id="tab_id_Case">Дело</li><li id="tab_id_EventList">Движение дела</li><li id="tab_id_PersonList">Стороны</li></ul>
<div class="lawcase-tab-content" id="tab_content_Case"><table class="law-case-table"><tbody>
<tr><td><b>Уникальный идентификатор дела</b></td><td><a>69RS0001-02-2026-000001-11</a></td></tr>
<tr><td><b>Дата поступления</b></td><td>16.06.2026</td></tr><tr><td><b>Судья</b></td><td>Судьина Анна Петровна</td></tr></tbody></table></div>
<div class="lawcase-tab-content" id="tab_content_EventList"><table class="law-case-table list none-mobile"><thead><tr>
<td>Наименование события</td><td>Дата</td><td>Время слушания</td><td>Место проведения</td><td>Результат события</td>
<td>Основание</td><td>Примечание</td><td>Дата размещения</td></tr></thead><tbody>
<tr><td>Судебное заседание</td><td>22.10.2030</td><td>14:30</td><td>кабинет 9</td><td></td><td></td><td></td><td>18.09.2026</td></tr></tbody></table>
<div class="mobile-lawcase-item block-mobile"><h2>22.10.2030 14:30</h2><ul><li><b>Судебное заседание</b></li></ul></div></div>
<div class="lawcase-tab-content" id="tab_content_PersonList"><table class="law-case-table list none-mobile"><thead><tr>
<td>Вид лица, участвующего в деле</td><td>Фамилия / наименование</td><td>ИНН</td></tr></thead><tbody>
<tr><td>ИСТЕЦ</td><td>Истцов Иван Иванович</td><td></td></tr><tr><td>ОТВЕТЧИК</td><td>ООО "Работодатель"</td><td>1</td></tr>
</tbody></table></div></div></div></div></body></html>"""


def test_v4_card(db):
    url = "https://test.twr.sudrf.ru/modules.php?name=sud_delo&name_op=case&_uid=abc&_deloId=1540005&_new=0&srv_num=2"
    card = sudrf.parse_card(V4_CARD, url)
    assert card.layout == "v4" and card.number == "2-5/2026 ~ М1/2026"
    assert card.uid == "69RS0001-02-2026-000001-11" and card.info["Судья"] == "Судьина Анна Петровна"
    assert len(card.events) == 1 and card.events[0].place == "кабинет 9"
    assert ("ОТВЕТЧИК", 'ООО "Работодатель"') in card.parties
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "url": url, "monitored": 1})
    monitor.apply_card(db, db.case(cid), card, None, download_acts=False)
    c = db.case(cid)
    assert c["next_hearing"] == "2030-10-22 14:30" and c["judge"] == "Судьина Анна Петровна"
    assert monitor.v4_servers({"url": "https://test--twr.sudrf.ru"}) == ["2"]


def test_all_themes_build():
    """Каждый вариант оформления собирается без незаполненных меток палитры."""
    import re
    from courtmon import theme
    keys = [k for k, _ in theme.choices()]
    assert len(keys) == len(set(keys)) >= 13
    for k in keys:
        if k in theme.THEMES:
            s = theme.build_qss(k)
            left = set(re.findall(r"@(\w+)@", s)) - {"ARROW", "CHECK", "PART", "STARS",
                                                    "SWON", "SWONH", "SWOFF", "SWOFFH", "SWDIS", "SWONDIS"}
            assert not left, (k, left)
    assert theme.normalize("seal") == "brand" and theme.normalize("нет такого") == theme.DEFAULT == "burgundy"


def test_cm_icon_family():
    """Собственное семейство значков: каждый значок программы есть в семействе и даёт корректный SVG."""
    import xml.etree.ElementTree as ET
    from courtmon import cm_icons
    from courtmon.bp_icons import ICONS as BP
    missing = set(BP) - set(cm_icons.ICONS)
    assert not missing, missing
    for name in cm_icons.ICONS:
        root = ET.fromstring(cm_icons.svg(name, "#C9A45C"))
        assert root.get("viewBox") == "0 0 24 24" and root.get("stroke-width") == "1.5", name
    assert cm_icons.svg("нет такого", "#000") is None


def test_event_removed_only_after_two_checks(db):
    """mos-gorsud.ru и sudrf временно скрывают события: удаление фиксируется, только если события нет две проверки
    подряд; вернувшееся событие не порождает записей «удалено» и «снова опубликовано»."""
    cid = add(db)
    full = sudrf.parse_card(page(), URL)
    monitor.apply_card(db, db.case(cid), full, None, download_acts=False)
    short_move = ("ДВИЖЕНИЕ ДЕЛА", rows(("Наименование события", "Дата", "Время", "Место", "Результат", "Основание", "Примечание", "Дата размещения"),
                                        ("Судебное заседание", "20.03.2026", "11:00", "зал 5", "Вынесено решение по делу", "", "", "20.03.2026")))
    short = sudrf.parse_card(page(tabs=[TAB_CASE, short_move, TAB_SIDES]), URL)
    out = monitor.apply_card(db, db.case(cid), short, None, download_acts=False)
    assert not any("удалено событие" in x.lower() for x in out)
    out = monitor.apply_card(db, db.case(cid), full, None, download_acts=False)        # событие вернулось
    assert not any("снова опубликовано" in x.lower() or "удалено событие" in x.lower() for x in out)
    monitor.apply_card(db, db.case(cid), short, None, download_acts=False)
    out = monitor.apply_card(db, db.case(cid), short, None, download_acts=False)       # вторая проверка подряд
    assert any("удалено событие" in x.lower() for x in out)


def test_publication_forbidden_flip_is_silent(db):
    cid = add(db)
    def move(res):
        return ("ДВИЖЕНИЕ ДЕЛА", rows(("Наименование события", "Дата", "Время", "Место", "Результат", "Основание", "Примечание", "Дата размещения"),
                                      ("Определение о принятии заявления к производству", "15.05.2026", "", "", res, "", "", "")))
    monitor.apply_card(db, db.case(cid), sudrf.parse_card(page(tabs=[TAB_CASE, move(""), TAB_SIDES]), URL), None, download_acts=False)
    out = monitor.apply_card(db, db.case(cid), sudrf.parse_card(page(tabs=[TAB_CASE, move("публикация запрещена"), TAB_SIDES]), URL),
                             None, download_acts=False)
    assert not any("было «" in x for x in out)


def test_transfer_by_jurisdiction_state(db):
    cid = add(db)
    tab = ("ДЕЛО", rows(("Уникальный идентификатор дела", "50RS0001-01-2026-000001-11"), ("Дата поступления", "10.01.2026"),
                        ("Дата рассмотрения", "26.10.2026"), ("Результат рассмотрения", "Передано по подсудности")))
    monitor.apply_card(db, db.case(cid), sudrf.parse_card(page(), URL), None, download_acts=False)
    db.update_case_fields(cid, state="В производстве")
    out = monitor.apply_card(db, db.case(cid), sudrf.parse_card(page(tabs=[tab, TAB_MOVE, TAB_SIDES]), URL), None,
                             download_acts=False)
    assert db.case(cid)["state"] == "Передано по подсудности"
    assert any("частной жалобой" in x for x in out)


def test_branding_and_contact_privacy():
    """Legal attribution stays available in Settings, unused private contacts are not shipped."""
    from courtmon import author, bot, webdemo
    from courtmon.web_ui import PAGE
    html = author.about_html("1.2.3")
    assert author.AUTHOR in html and author.COMPANY in html and "1.2.3" in html
    assert author.BRAND_TITLE in html and "mailto:" not in html and "tel:" not in html
    assert not any(hasattr(author, key) for key in ("PHONE", "EMAIL", "CONTACTS"))
    assert author.BRAND_TITLE in bot.HELP and author.CREDIT not in bot.HELP
    page = webdemo.demo_page()
    assert "{{CREDIT}}" in PAGE and "{{CREDIT}}" not in page
    assert webdemo.DEMO_CONTACT_NOTICE in page and "mailto:" not in page
    assert author.CREDIT not in page
    vi = author.version_info("0.59.0", 77)
    assert "(0, 59, 0, 77)" in vi and "LegalCopyright" in vi and author.COMPANY in vi
    assert author.BRAND_TITLE in vi and "Связь:" not in vi
