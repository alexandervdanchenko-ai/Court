from types import SimpleNamespace

import pytest

from courtmon import highcourts as H
from courtmon.sudrf import SudrfError


def _ks_rows(*numbers):
    return '<form name="statusSearchForm"></form><ol>' + ''.join(
        f'<li><span>{number}</span><span>Тестовый Заявитель</span>'
        '<span>Находится на изучении</span></li>' for number in numbers
    ) + '</ol>'


def test_ksrf_never_selects_other_number_when_exact_missing():
    html = _ks_rows("111/15-01/2026", "222/15-01/2026")
    with pytest.raises(SudrfError):
        H.parse_ksrf(html, H.ksrf_url("333/15-01/2026"))
    with pytest.raises(SudrfError):
        H.parse_ksrf(html, H.ksrf_url(fio="Тестовый Заявитель"))


def test_ksrf_selects_exact_number_not_first_row():
    html = _ks_rows("111/15-01/2026", "222/15-01/2026")
    card = H.parse_ksrf(html, H.ksrf_url("222/15-01/2026"))
    assert card.number == "222/15-01/2026"


def test_vsrf_number_resolution_rejects_ambiguous_and_wrong_number(monkeypatch):
    first = ("https://www.vsrf.ru/lk/practice/claims/1", "5-КГ26-1-К2", {})
    second = ("https://www.vsrf.ru/lk/practice/claims/2", "5-КГ26-1-К2", {})

    class NoNetwork:
        def get(self, *args, **kwargs):
            raise AssertionError("ambiguous candidate must not fetch card")

    monkeypatch.setattr(H, "vsrf_find", lambda *args, **kwargs: [first, second])
    with pytest.raises(SudrfError):
        H.fetch(NoNetwork(), H.vsrf_search_url("5-КГ26-1-К2"))
    monkeypatch.setattr(H, "vsrf_find", lambda *args, **kwargs: [first])
    with pytest.raises(SudrfError):
        H.fetch(NoNetwork(), H.vsrf_search_url("5-КГ26-2-К2"))


def test_vsrf_confirms_number_on_fetched_card(monkeypatch):
    candidate = ("https://www.vsrf.ru/lk/practice/claims/1", "5-КГ26-1-К2", {})
    monkeypatch.setattr(H, "vsrf_find", lambda *args, **kwargs: [candidate])
    monkeypatch.setattr(H, "parse_vsrf_card", lambda *args: SimpleNamespace(number="5-КГ26-9-К2"))
    session = SimpleNamespace(get=lambda *args, **kwargs: "<html></html>")
    with pytest.raises(SudrfError):
        H.fetch(session, H.vsrf_search_url("5-КГ26-1-К2"))
