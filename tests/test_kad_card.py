"""Разбор карточки дела КАД (kad.arbitr.ru) - проверка на реальных сохранённых страницах карточек."""
import pathlib

from courtmon import kad
from courtmon.parsing_input import detect

DATA = pathlib.Path(__file__).parent / "data" / "kad"


def _card(name, card_id):
    html = (DATA / name).read_text(encoding="utf-8")
    return kad.parse_card(html, f"https://kad.arbitr.ru/Card/{card_id}")


def test_parse_bankruptcy_card():
    c = _card("card_a40_366112_2025.html", "7c689983-b9ae-45ef-9692-553d13396cc4")
    assert c.number == "А40-366112/2025"
    assert c.is_bankruptcy is True
    assert c.court == "Арбитражный суд города Москвы"
    # стороны: доверитель и должник распознаны
    names = {n for _role, n, _inn in c.parties}
    assert "Ионова Ольга Владимировна" in names
    assert any("ПРИЗМА" in n for n in names)
    # опубликованные акты с PDF-ссылками и устойчивым идентификатором
    assert c.acts, "акты не разобраны"
    assert all(a.url.endswith(".pdf") for a in c.acts)
    assert all(a.ext_id for a in c.acts)
    assert all(a.date for a in c.acts)


def test_parse_takes_arbitrazh_number_not_appeal():
    # на странице есть и номер апелляции (09АП-.../2026), и номер дела А40-77343/2025 - берём второй
    c = _card("card_a40_77343_2025.html", "21d2135e-23af-4789-a727-f0f40d987620")
    assert c.number == "А40-77343/2025"
    assert c.acts and c.acts[0].ext_id


def test_detect_recognizes_kad_card_url():
    r = detect("https://kad.arbitr.ru/Card/7c689983-b9ae-45ef-9692-553d13396cc4")
    assert r["kind"] == "url"
    assert r["platform"] == "kad"
    assert kad.is_kad_url(r["url"]) and kad.is_card_url(r["url"])


def test_card_id_from_url():
    assert kad.card_id_from_url("https://kad.arbitr.ru/Card/7c689983-b9ae-45ef-9692-553d13396cc4") \
        == "7c689983-b9ae-45ef-9692-553d13396cc4"
