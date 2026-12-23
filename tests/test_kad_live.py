"""КАД: новые возможности разбора на реальных сохранённых страницах (банкротное и обычное дело).

Образцы - tests/data/kad (страницы без персональных данных сверх опубликованных на сайте).
"""
import pathlib
from datetime import datetime

from courtmon import kad

DATA = pathlib.Path(__file__).parent / "data" / "kad"


def _card(name):
    # The saved public fixture's actual card ID is necessary for verifying
    # that each PDF belongs to exactly this case.
    case_id=("21d2135e-23af-4789-a727-f0f40d987620" if "77343" in name
             else "7c689983-b9ae-45ef-9692-553d13396cc4")
    return kad.parse_card((DATA / name).read_text(encoding="utf-8"),f"https://kad.arbitr.ru/Card/{case_id}")


def test_header_bankruptcy():
    c = _card("card_a40_366112_2025.html")
    assert c.is_bankruptcy
    assert c.stage == "первая инстанция"
    assert c.category == "о несостоятельности (банкротстве) организаций и граждан"
    assert c.entry_date == "30 декабря 2025"
    assert "месяц" in c.age
    assert c.numbers == ["А40-366112/2025"]


def test_header_civil_appeal():
    c = _card("card_a40_77343_2025.html")
    assert not c.is_bankruptcy
    assert c.stage == "апелляционная инстанция"
    assert c.category == "экономические споры по гражданским правоотношениям"
    assert c.entry_date == "01 апреля 2025"
    # в шапке два номера: апелляции и первой инстанции; номер дела - арбитражный А40-...
    assert c.numbers == ["09АП-55736/2026", "А40-77343/2025"]
    assert c.number == "А40-77343/2025"


def test_expanded_publish_info_and_judges():
    c = _card("card_a40_366112_2025_expanded.html")
    pubs = [ev for ev in c.events if ev.publish_at]
    assert pubs, "у опубликованных документов есть дата публикации"
    assert any(ev.judges for ev in c.events), "судебный состав/докладчик из rollover записи"
    # судья из «Электронного дела» проставлен актам
    assert sum(1 for a in c.acts if a.judge) >= 15
    ev0810 = next(ev for ev in c.events if ev.date == "08.10.2026" and ev.ext_id)
    assert ev0810.publish_at.startswith("09.10.2026")


def test_hearing_questions_two_appointments():
    c = _card("card_a40_366112_2025_expanded.html")
    h = next(h for h in c.calendar if h.date == "17.11.2026")
    assert len(h.questions) == 2, "заседание назначено двумя записями хронологии"
    assert any(q["has_pdf"] for q in h.questions), "одна из записей - определение с PDF"
    assert "О принятии заявления" in h.subject


def test_upcoming_hearings_sorted_and_filtered():
    c = _card("card_a40_366112_2025_expanded.html")
    up = kad.upcoming_hearings(c, now=datetime(2026, 11, 1))
    assert [(h.date, h.time) for h in up] == [("17.11.2026", "15:30")]
    assert kad.upcoming_hearings(c, now=datetime(2026, 12, 1)) == []


def test_match_keeps_chronology_subject_without_acts():
    c = _card("card_a40_366112_2025_expanded.html")
    h = next(h for h in c.calendar if h.date == "17.11.2026")
    before = h.subject
    kad.match_calendar_to_acts(c.calendar, [])
    assert h.subject == before, "без разобранных актов предмет из хронологии не затирается"
    assert h.subject != "предмет не установлен"


def test_today_unknown_or_invalid_time_is_not_lost():
    card = kad.ArbCard(url="fixture")
    past = kad.ArbHearing(date="22.12.2026", time="")
    elapsed = kad.ArbHearing(date="23.12.2026", time="09:00")
    unknown = kad.ArbHearing(date="23.12.2026", time="")
    bad = kad.ArbHearing(date="23.12.2026", time="25:61")
    future = kad.ArbHearing(date="23.12.2026", time="18:00")
    tomorrow = kad.ArbHearing(date="24.12.2026", time="")
    invalid_date = kad.ArbHearing(date="31.02.2026", time="11:00")
    card.calendar = [past, elapsed, unknown, bad, tomorrow, invalid_date, future]
    assert kad.upcoming_hearings(card, datetime(2026, 12, 23, 12)) == [future, unknown, bad, tomorrow]
    assert kad.upcoming_hearings(card, datetime(2026, 12, 23, 23, 59, 59)) == [unknown, bad, tomorrow]
    assert kad.upcoming_hearings(card, datetime(2026, 12, 24)) == [tomorrow]
    assert kad.hearing_time("9:05") == "09:05"
    assert kad.hearing_time(bad.time) == ""
