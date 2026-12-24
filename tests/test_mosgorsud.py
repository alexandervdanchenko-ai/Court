"""Суды г. Москвы (mos-gorsud.ru): разбор карточек, проверка дела, другие инстанции по ссылкам, личный кабинет.
Образцы — страницы портала от 28.09.2026 (фамилии участников и судей заменены)."""
from pathlib import Path

import pytest

from courtmon import monitor, moslk
from courtmon import mosgorsud as MG

DATA = Path(__file__).parent / "data"
CIVIL = "https://www.mos-gorsud.ru/rs/butyrskij/services/cases/civil/details/d1d73821-9df0-11f0-a75c-091555e9d5ce"
APPEAL = "https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/9c67e0d0-2e79-11f1-ba5c-6b63d60e8bb6"
MATERIAL = "https://www.mos-gorsud.ru/rs/meshchanskij/services/cases/criminal-materials/details/ec950560-97b5-11f1-a8e7-855af7c8bce0"
EXEC = "https://www.mos-gorsud.ru/rs/meshchanskij/services/cases/civil-exec/details/9099f3b0-b00c-11f0-8801-d108cae1f54f"
PAGES = {CIVIL: "mos_civil.html", APPEAL: "mos_appeal.html", MATERIAL: "mos_material.html", EXEC: "mos_exec.html"}


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from courtmon import paths
    from courtmon.db import Database
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    monkeypatch.setattr(paths, "cases_root", lambda: tmp_path / "Дела")
    return Database(tmp_path / "t.db")


def page(url):
    return (DATA / PAGES[url.split("?")[0]]).read_text(encoding="utf-8")


class FakeSession:
    browser_port = None

    def __init__(self):
        self.asked = []

    def get(self, url, encoding="cp1251"):
        self.asked.append(url)
        return page(url)

    def get_exact(self, url, encoding="utf-8"):
        return self.get(url, encoding)


def test_civil_first_instance_card():
    c = MG.parse_card(page(CIVIL), CIVIL)
    assert c.number == "02-6633/2025" and c.uid == "77RS0003-02-2025-011439-70"
    assert c.court_name == "Бутырский районный суд" and c.instance == "Первая инстанция"
    assert c.info["Судья"] == "Сидорова А.А." and c.info["Дата поступления"] == "26.09.2025"
    assert c.info["Результат рассмотрения"] == "Удовлетворено" and c.info["Дата рассмотрения"] == "23.12.2025"
    assert c.info["Номер материала (жалобы)"] == "М-6101/2025"
    assert c.parties == [("ИСТЕЦ", "Иванов И.И."), ("ОТВЕТЧИК", 'ООО "Ромашка"')]
    assert c.links == [("Номер дела в суде вышестоящей инстанции", APPEAL)]
    assert c.tabs == ["ДВИЖЕНИЕ ДЕЛА", "СУДЕБНЫЕ ЗАСЕДАНИЯ", "ДОКУМЕНТЫ"] and not c.empty_tabs
    hearings = [e for e in c.events if monitor.HEARING_RE.search(e.name)]
    assert len(hearings) == 6 and hearings[-1].time == "15:00" and hearings[-1].place == "зал 526"
    assert any(e.name == "Вынесено решение" and e.basis == "Решение" for e in c.events)
    assert any(e.name.startswith("Местонахождение дела: Направлено в апелляционную") for e in c.events)
    assert c.acts == [("Решение от 23.12.2025", "https://www.mos-gorsud.ru/rs/butyrskij/cases/docs/content/3c466920-dffe-11f0-93b8-5f4cdae731b7")]
    assert c.info["Исполнительный лист 1"].startswith("Бумажный исполнительный лист; ФС №046909922")
    from courtmon import kartoteki as K
    assert K.classify_title(c.title) == ("civil", 1)


def test_appeal_card_and_lower_court():
    c = MG.parse_card(page(APPEAL), APPEAL)
    assert c.number == "33-17916/2026" and c.instance == "Апелляция" and c.court_name == "Московский городской суд"
    assert c.info["Номер дела в первой инстанции"] == "02-6633/2025"
    assert c.info["Суд (судебный участок) первой инстанции"] == "Бутырский районный суд"
    assert c.info["Дата рассмотрения"] == "23.04.2026" and c.info["Результат рассмотрения"].startswith("Оставить")
    assert c.links == [("Номер дела в суде нижестоящей инстанции", CIVIL)]
    assert len(c.acts) == 2


def test_material_and_exec_cards():
    m = MG.parse_card(page(MATERIAL), MATERIAL)
    assert m.number == "3/12-0464/2026" and m.parties == [("ЗАЯВИТЕЛЬ", "Петров П.П. (Ст. 125 УПК РФ)")]
    assert m.info["Результат рассмотрения"] == "Отказано в принятии" and m.info["Дата рассмотрения"] == "26.08.2026"
    assert not m.acts                                    # «Публикация запрещена» — не документ для скачивания
    assert any(e.note == "публикация запрещена" for e in m.events)
    from courtmon import kartoteki as K
    assert K.classify_title(m.title) == ("material", 1)
    x = MG.parse_card(page(EXEC), EXEC)
    assert x.number == "13-2540/2026" and x.info["Прежний номер"] == "13-5455/2025"
    assert x.info["Результат рассмотрения"] == "Отказано в удовлетворении"


def test_not_a_card():
    from courtmon.sudrf import SudrfError
    with pytest.raises(SudrfError):
        MG.parse_card("<html><body>Проверка браузера</body></html>", CIVIL)


def test_check_case_resolves_moscow_court_and_downloads_documents(db, monkeypatch, tmp_path):
    saved = []

    def fake_download(session, url, folder, name, port=None):
        p = tmp_path / (name + ".pdf"); p.write_bytes(b"%PDF"); saved.append(url); return p
    monkeypatch.setattr(MG, "download_doc", fake_download)
    court = db.conn.execute("SELECT * FROM courts WHERE name LIKE 'Бутырский%'").fetchone()
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "court_id": court["id"], "number": "02-6633/2025",
                        "url": CIVIL + "?uid=77RS0003-02-2025-011439-70&formType=fullForm", "client": "Иванов И.И.",
                        "monitored": 1, "state": "В производстве"})
    out = monitor.check_case(FakeSession(), db, db.case(cid))
    c = db.case(cid)
    assert c["uid"] == "77RS0003-02-2025-011439-70" and c["judge"] == "Сидорова А.А."
    assert c["result"] == "Удовлетворено" and c["decision_date"] == "23.12.2025" and c["state"] == "Рассмотрено"
    court = db.court(c["court_id"])
    assert court["name"].startswith("Бутырский") and court["platform"] == "mos-gorsud"
    assert court["url"] == "https://www.mos-gorsud.ru/rs/butyrskij"
    assert saved == ["https://www.mos-gorsud.ru/rs/butyrskij/cases/docs/content/3c466920-dffe-11f0-93b8-5f4cdae731b7"]
    assert any("загружены" in x for x in out)
    # вторая проверка — без новых изменений
    assert not [x for x in monitor.check_case(FakeSession(), db, db.case(cid)) if not x.startswith("Проверка")]


def test_other_instances_by_links(db, monkeypatch):
    monkeypatch.setattr(MG, "download_doc", lambda *a, **k: Path(__file__))
    court = db.conn.execute("SELECT * FROM courts WHERE name LIKE 'Бутырский%'").fetchone()
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "court_id": court["id"], "number": "02-6633/2025",
                        "url": CIVIL, "client": "Иванов И.И.", "monitored": 1, "uid": "77RS0003-02-2025-011439-70"})
    monitor.check_case(FakeSession(), db, db.case(cid))
    monkeypatch.setattr(monitor, "uid_candidates", lambda *a, **k: [])      # сайты sudrf.ru в проверке не участвуют
    found, _notes = monitor.find_all_instances(FakeSession(), db, db.case(cid))
    mos = [(c["name"], u, k.number) for c, u, k in found if MG.is_mos(u)]
    assert mos == [("Московский городской суд", APPEAL, "33-17916/2026")]


def test_moscow_court_created_when_missing(db):
    c = db.mos_court("https://www.mos-gorsud.ru/rs/novyj/services/cases/civil/details/x", "Новый районный суд")
    assert c["name"] == "Новый районный суд г. Москвы" and c["platform"] == "mos-gorsud" and c["region"] == "г. Москва"
    assert db.court_by_host("www.mos-gorsud.ru") is None      # один сайт для всех судов — по адресу раздела


def test_lk_documents_and_petitions(db):
    docs = MG.parse_lk_docs((DATA / "mos_lk_docs.html").read_text(encoding="utf-8"))
    acc = MG.parse_lk_access((DATA / "mos_lk_access.html").read_text(encoding="utf-8"))
    assert MG.lk_logged_in((DATA / "mos_lk_docs.html").read_text(encoding="utf-8"))
    assert MG.lk_pages((DATA / "mos_lk_docs.html").read_text(encoding="utf-8")) == 6
    d = docs[1]
    assert d["number"] == "27023/2026" and d["court"] == "Тверской районный суд" and d["case_number"] == "02а-1053/2026"
    assert d["status"].startswith("Приобщён к судебному делу") and d["status_case"] == "02а-1053/2026"
    assert "/rs/tverskoj/services/cases/kas/details/" in d["status_url"]
    assert acc[3]["status"] == "Доступ предоставлен до 22.06.2027" and "Останкинский" in acc[3]["comment"]
    # первая загрузка — без уведомлений; затем новый статус
    assert moslk.sync(db, "doc", docs) == [] and moslk.sync(db, "access", acc) == []
    court = db.conn.execute("SELECT id FROM courts WHERE name LIKE 'Тверской%'").fetchone()
    cid = db.save_case({"category": "Административное дело (КАС РФ)", "court_id": court["id"], "number": "02а-1053/2026",
                        "url": d["status_url"], "monitored": 1})
    docs[1]["status"] = "Отказано в приобщении"
    ch = moslk.sync(db, "doc", docs)
    assert len(ch) == 1 and ch[0][1] == cid and "Отказано в приобщении" in ch[0][2]
    assert any("Личный кабинет" in r["kind"] for r in db.conn.execute("SELECT kind FROM changes WHERE case_id = ?", (cid,)))
    missing = moslk.missing_cases(db)
    assert [m["number"] for m in missing] == ["3/12-0189/2026", "М-2064/2026"]      # дело 02а-1053/2026 уже в реестре (по точной ссылке)
    assert all(MG.is_card_url(m["url"]) for m in missing)


def test_batch_key_and_search_parsing():
    from courtmon.batch import case_key
    assert case_key(CIVIL + "?participant=x") == case_key(CIVIL.replace("www.", ""))
    rows = MG.parse_search((DATA / "mos_search.html").read_text(encoding="utf-8"), MG.SEARCH)
    assert len(rows) == 3
    r = rows[1]
    assert r["number"] == "33-31341/2026" and r["alt"] == "Ж-36890/2026" and "?" not in r["url"]
    assert r["parties"] == [("ИСТЕЦ", "Петров П.П."), ("ОТВЕТЧИК", 'ООО "Ромашка"')]
    assert r["state"] == "Завершено, 09.09.2026" and r["court"] == "Московский городской суд"
    assert r["category"].startswith("54 - Трудовые споры о взыскании невыплаченной заработной платы, других выплат (и")
    url = MG.search_url(uid="77RS0003-02-2025-011439-70")
    assert "uid=77RS0003-02-2025-011439-70" in url and "limit=500" in url and "courtAlias=" in url
    # запасной разбор (другая разметка результатов)
    html = f'<table><tr><td><a href="{CIVIL}?x=1">02-6633/2025</a></td><td>Иванов И.И.</td></tr></table>'
    assert MG.parse_search(html)[0]["url"] == CIVIL


def test_find_mos_card_by_number(db, monkeypatch):
    class S(FakeSession):
        def get(self, url, encoding="cp1251"):
            self.asked.append(url)
            return (DATA / "mos_search.html").read_text(encoding="utf-8")
    court = db.conn.execute("SELECT id FROM courts WHERE name = 'Московский городской суд'").fetchone()
    s = S()
    from courtmon.sudrf import CaseCard
    monkeypatch.setattr(MG, "fetch_card", lambda session, url, port: CaseCard(url, number="33-31341/2026", info={"Номер материала (жалобы)": "Ж-36890/2026"}))
    url = monitor.find_mos_card(s, db, {"uid": "", "number": "Ж-36890/2026", "court_id": court["id"]})
    assert url.endswith("/87414060-6ec1-11f1-97fb-77771f71df69") and "caseNumber=" in s.asked[0]


def test_batch_add_by_search_links(db, monkeypatch, tmp_path):
    """Пакетное добавление по ссылкам на поиск портала (…/search?query=УИД или номер) и по УИД без ссылки."""
    from courtmon import batch, paths, sudrf
    monkeypatch.setattr(paths, "db_path", lambda: tmp_path / "t.db")
    monkeypatch.setattr(MG, "download_doc", lambda *a, **k: Path(__file__))
    results_page = ('<table class="search-form__table"><thead><tr><th>№ дела</th><th>Стороны</th></tr></thead><tbody>'
                    f'<tr><td><a href="{CIVIL}?participant=x">02-6633/2025</a></td><td></td></tr>'
                    f'<tr><td><a href="{APPEAL}">33-17916/2026</a> (Ж-18170/2026)</td><td></td></tr></tbody></table>')

    class S(FakeSession):
        def get(self, url, encoding="cp1251"):
            self.asked.append(url)
            if "/search" in url:
                return results_page if ("uid=77RS0003" in url or "caseNumber=02-6633" in url) else "<html>Ничего не найдено</html>"
            return page(url)
    monkeypatch.setattr(sudrf, "Session", S)
    text = ("https://mos-gorsud.ru/search?query=77RS0003-02-2025-011439-70 ; Иванов И.И.\n"
            "https://mos-gorsud.ru/search?query=02-6633/2025\n"
            "https://mos-gorsud.ru/search?query=0046\n"
            "77RS0003-02-2025-011439-70\n")
    items = batch.parse_lines(text)
    assert len(items) == 4 and items[3]["url"].endswith("query=77RS0003-02-2025-011439-70")
    res = batch.add_many(db, items, {"status": "", "client": "", "monitored": True}, workers=1)
    assert res[0][1] == "добавлено (02-6633/2025, 33-17916/2026)", res
    assert res[1][1].startswith("уже в реестре") and res[3][1].startswith("повтор") or res[3][1].startswith("уже в реестре")
    assert "ничего не найдено" in res[2][1]
    from courtmon.db import Database
    d = Database(tmp_path / "t.db")
    cases = {c["number"]: c for c in d.cases()}
    assert set(cases) == {"02-6633/2025", "33-17916/2026"} and cases["02-6633/2025"]["client"] == "Иванов И.И."
    assert d.court(cases["33-17916/2026"]["court_id"])["name"] == "Московский городской суд"


def test_moscow_courts_outside_portal_stay_on_sudrf(tmp_path):
    from courtmon.db import Database
    d = Database(tmp_path / "x.db")
    d.conn.execute("INSERT INTO courts(name, region, platform, url, level) VALUES "
                   "('Второй кассационный суд общей юрисдикции (Город Москва)', 'г. Москва', 'mos-gorsud', 'https://2kas.sudrf.ru', 'cassation')")
    d.set_setting("mos_platform_v2", "0"); d.conn.commit()
    d._migrate_mos()
    assert d.conn.execute("SELECT platform FROM courts WHERE name LIKE 'Второй кассационный суд общей юрисдикции (Город%'").fetchone()[0] == "sudrf"
    assert d.conn.execute("SELECT platform FROM courts WHERE name LIKE 'Бутырский%'").fetchone()[0] == "mos-gorsud"


def test_lk_paging_helpers():
    html = ('<a href="https://www.mos-gorsud.ru/lk/access/list?sort=p.ts&direction=desc&page=2">2</a>'
            '<div>По вашему запросу найдено записей: 62</div>')
    assert MG.lk_page_url(html, 2, MG.LK_ACCESS).endswith("sort=p.ts&direction=desc&page=2")
    assert MG.lk_total(html) == 62 and MG.lk_page_url(html, 3, MG.LK_ACCESS) == ""
    assert moslk._recent("01.01.2020 10:00:00") is False and moslk._recent("") is True


def test_sudrf_retries_on_429(monkeypatch):
    from courtmon import sudrf
    calls = []

    class R:
        def __init__(self, code):
            self.status_code, self.headers, self.content, self.url = code, {"Retry-After": "7"}, "ok".encode(), "https://x.sudrf.ru/"
    s = sudrf.Session()
    monkeypatch.setattr(s.s, "get", lambda url, timeout: calls.append(url) or R(429 if len(calls) < 2 else 200))
    slept = []
    monkeypatch.setattr(sudrf.time, "sleep", lambda d: slept.append(d))
    assert s.get("https://x.sudrf.ru/") == "ok" and len(calls) == 2 and 7 in slept
    calls.clear()
    monkeypatch.setattr(s.s, "get", lambda url, timeout: calls.append(url) or R(429))
    with pytest.raises(sudrf.SudrfError, match="429"):
        s.get("https://y.sudrf.ru/")
    assert len(calls) == 3


def test_chain_links_cassation_without_uid_to_moscow_case(db):
    """Кассация (2КСОЮ) без УИД связывается с делом районного суда Москвы по номеру дела первой инстанции,
    хотя mos-gorsud.ru пишет номер с ведущими нулями («3/12-0168/2025»), а sudrf.ru — без них («3/12-168/2025»)."""
    from courtmon import chains as CH
    mos = db.conn.execute("SELECT id FROM courts WHERE name LIKE 'Симоновский%'").fetchone()["id"]
    kas = db.conn.execute("SELECT id FROM courts WHERE name LIKE 'Второй кассационный%'").fetchone()["id"]
    a = db.save_case({"category": "Материал по УПК РФ", "court_id": mos, "number": "3/12-0168/2025", "monitored": 1,
                      "instance": "Первая инстанция", "uid": "77RS0024-02-2025-000001-01"})
    b = db.save_case({"category": "Материал по УПК РФ", "court_id": kas, "number": "7У-5044/2026", "monitored": 1,
                      "instance": "Кассация"})
    db.update_case_fields(b, fi_number="3/12-168/2025", fi_court="Симоновский районный суд")
    chain_of, basis = CH.build(db)
    assert chain_of[a] == chain_of[b]


def test_search_dialog_includes_moscow_courts(db, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from courtmon.ui_check import SearchDialog
    court = db.conn.execute("SELECT id FROM courts WHERE name LIKE 'Бутырский%'").fetchone()["id"]
    monkeypatch.setattr(MG, "search", lambda session, port=None, **kw: [
        {"number": "02-6633/2025", "alt": "", "url": CIVIL, "parties": [("ИСТЕЦ", "Иванов И.И.")], "state": "Рассмотрено",
         "category": "74 - Иные", "judge": "", "court": "Бутырский районный суд", "section": "", "first": "", "appeal": ""},
        {"number": "33-1/2026", "alt": "", "url": APPEAL, "parties": [], "state": "", "category": "", "judge": "",
         "court": "Московский городской суд", "section": "", "first": "", "appeal": ""}])
    dlg = SearchDialog(db)
    monkeypatch.setattr(dlg.courts, "checked_ids", lambda: [court])
    dlg.crit.setCurrentIndex(dlg.crit.findData("uid")); dlg.query.setText("77RS0003-02-2025-011439-70")
    dlg.search()
    assert dlg.table.rowCount() == 1 and dlg.table.item(0, 1).text() == "02-6633/2025"   # только отмеченный суд
    dlg.close()
