"""Карточка КАД с раскрытой хронологией (все производства и все страницы) - сверка с сохранёнными страницами
живой карточки дела А40-366112/2025 (05.11.2026). Ошибки, найденные на этом деле:
- хронология не читалась вовсе (0 событий), не было даты следующего заседания, судьи и ролей участников;
- в одной карточке два производства АС Московского округа (компенсация за разумный срок) не различались;
- PDF актов не скачивались (ссылка карточки ведёт на страницу просмотра, а не на файл);
- дело КАД связывалось в цепочку с делами суда общей юрисдикции «предположительно»;
- память процессов в app_status выводилась «кракозябрами» (кодировка OEM)."""
import pathlib

import pytest

from courtmon import arb, kad

DATA = pathlib.Path(__file__).parent / "data" / "kad"
URL = "https://kad.arbitr.ru/Card/7c689983-b9ae-45ef-9692-553d13396cc4"


@pytest.fixture(scope="module")
def card():
    return kad.parse_card((DATA / "card_a40_366112_2025_expanded.html").read_text(encoding="utf-8"), URL)


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from courtmon import paths
    from courtmon.db import Database
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    monkeypatch.setattr(paths, "cases_root", lambda: tmp_path / "Дела")
    return Database(tmp_path / "t.db")


def test_instances_and_labels(card):
    labels = [i["label"] for i in card.instances]
    assert labels == ["АС Московского округа, первая инстанция (итог 22.09.2026)",
                      "АС Московского округа, первая инстанция (итог 29.05.2026)",
                      "АС города Москвы, первая инстанция"]
    main = card.instances[2]
    assert main["next"].startswith("17.11.2026, 15:30")


def test_chronology_all_pages_without_duplicates(card):
    by = {}
    for e in card.events:
        by[e.instance] = by.get(e.instance, 0) + 1
    assert by["АС Московского округа, первая инстанция (итог 22.09.2026)"] == 18
    assert by["АС Московского округа, первая инстанция (итог 29.05.2026)"] == 14
    assert by["АС города Москвы, первая инстанция"] >= 60        # три страницы хронологии
    first = [e for e in card.events if e.instance == "АС города Москвы, первая инстанция"][-1]
    assert first.date == "30.12.2025" and "признании должника банкротом" in first.text
    # «[Подписано]» не попадает в содержание
    assert not any("Подписано" in e.text for e in card.events)


def test_hearings_judge_parties(card):
    cal = {(h.date, h.time) for h in card.calendar}
    assert ("17.11.2026", "15:30") in cal              # следующее заседание из заголовка производства
    assert ("29.09.2026", "14:30") in cal              # из «Дата и время судебного заседания» в записи
    assert ("21.09.2026", "15:20") in cal              # заседание производства в АС округа
    nxt = [h for h in card.calendar if h.date == "17.11.2026"][0]
    assert "11021" in nxt.place and nxt.instance == "АС города Москвы, первая инстанция"
    assert card.judge == "Бубнова Н.Л."
    roles = dict((n, r) for r, n, _ in card.parties)
    assert roles["Ионова Ольга Владимировна"] == "Кредитор (заявитель)"
    assert roles['ООО "ПРИЗМА"'] == "Должник"


def test_acts_from_chronology_and_electronic_case(card):
    ids = [a.ext_id for a in card.acts]
    assert len(ids) == len(set(ids)) == 22
    names = " ".join(a.name for a in card.acts)
    assert "Об оставлении заявления/жалобы без рассмотрения" in names       # из «Электронного дела»
    assert "О принятии заявления о признании должника банкротом" in names
    assert all(a.instance and a.instance != "Первая инстанция" for a in card.acts)


def test_pdf_viewer_uses_only_same_document_link():
    u = ("https://kad.arbitr.ru/Kad/PdfDocument/7c689983-b9ae-45ef-9692-553d13396cc4/"
         "ce9e48b9-0162-4b60-94c3-29f7e946fa77/A40-366112-2025_20260922_Reshenija_i_postanovlenija.pdf")
    c = kad.pdf_candidates(u)
    assert c == [u]
    inner=u.replace("/Kad/PdfDocument/","/Document/Pdf/")+"?isAddStamp=True"
    other=inner.replace("ce9e48b9-0162-4b60-94c3-29f7e946fa77","ffffffff-ffff-ffff-ffff-ffffffffffff")
    assert kad._pdf_links_in_html(f'<iframe src="{inner}"></iframe><a href="{other}">wrong</a>',u)==[inner]
    assert kad._pdf_links_in_html(f'<html>pravocaptcha <a href="{inner}">file</a></html>',u)==[]


def test_apply_writes_events_judge_next_hearing(db, card):
    cid = db.save_case({"category": "Арбитражное дело (АПК РФ)", "number": "А40-366112/2025", "url": URL,
                        "client": "Ионова О.В.", "monitored": 1})
    c = db.case(cid)
    out = arb.apply_arb_card(db, c, card, session=None, acts_with_analysis=[], appt_list=[])
    row = db.case(cid)
    assert len(db.events(cid)) == len(card.events)
    assert row["judge"] == "Бубнова Н.Л."
    # заседание 17.11.2026 к моменту запуска могло пройти: тогда ближайшего заседания нет
    assert (row["next_hearing"] or "") in ("2026-11-17 15:30", "") or row["next_hearing"] > "2026-11-17"
    assert "Кредитор (заявитель): Ионова Ольга Владимировна" in row["parties"]
    assert any("записей хронологии" in line for line in out)
    # повторная проверка той же карточки не плодит ни событий, ни записей в журнале
    n_changes = db.conn.execute("SELECT COUNT(*) FROM changes WHERE case_id = ?", (cid,)).fetchone()[0]
    out2 = arb.apply_arb_card(db, db.case(cid), card, session=None, acts_with_analysis=[], appt_list=[])
    assert len(db.events(cid)) == len(card.events)
    assert out2 == []
    assert db.conn.execute("SELECT COUNT(*) FROM changes WHERE case_id = ?", (cid,)).fetchone()[0] == n_changes


def test_arbitration_case_not_chained_with_general_court(db):
    from courtmon import chains
    a = db.save_case({"category": "Арбитражное дело (АПК РФ)", "number": "А40-366112/2025", "client": "Ионова О.В.",
                      "instance": "Первая инстанция", "parties": "Кредитор: Ионова Ольга; Должник: ООО ПРИЗМА", "monitored": 1})
    b = db.save_case({"category": "Административное дело (КАС РФ)", "number": "33а-4755/2026", "client": "Ионова О.В.",
                      "instance": "Апелляция", "uid": "77RS0006-02-2025-000001-11",
                      "parties": "Истец: Ионова Ольга; Заинтересованное лицо: ООО ПРИЗМА", "monitored": 1})
    ms, _basis = chains.members(db, a)
    assert [m["id"] for m in ms] == [a]
    assert b not in [m["id"] for m in ms]


def test_console_text_oem():
    from courtmon.appctl import _console_text
    raw = '"CourtMonitor.exe","13940","Console","1","121\xa0628 КБ"'.encode("cp866")
    assert "121\xa0628 КБ" in _console_text(raw)
