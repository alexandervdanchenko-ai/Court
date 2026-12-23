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


def _vs_search_row(number, ident, court="Первый районный суд"):
    return (f'<div><a href="/lk/practice/claims/{ident}">{number}</a><span>Жалоба</span></div>'
            '<div>Ключевые сведения</div><div>Суд 1-й инстанции:</div>'
            f'<div>{court}</div><div>Номер дела 1-й инстанции: 2-1/2026</div>')


def _vs_card(number="5-КГ26-1-К2", court="Первый районный суд", name="Иванов Иван Иванович"):
    return ('<h1>Карточка производства</h1>'
            + _vs_search_row(number, "correct", court)
            + f'<div>Участники</div><div>В интересах:</div><div>{name}</div>')


def test_vsrf_search_does_not_shift_links_with_repeated_anchor():
    n1, n2 = "5-КГ26-1-К2", "5-КГ26-2-К2"
    html = ('<a href="/lk/practice/claims/one">' + n1 + '</a><div>Найдено 2</div>'
            + _vs_search_row(n1, "one") + _vs_search_row(n2, "two"))
    rows = H.parse_vsrf_search(html, H.VSRF)
    assert [(url.rsplit("/", 1)[-1], number) for url, number, _ in rows] == [("one", n1), ("two", n2)]


def test_vsrf_search_rejects_multiple_urls_for_number_and_external_links():
    n = "5-КГ26-1-К2"
    html = '<div>Найдено 1</div>' + _vs_search_row(n, "one") + f'<a href="/lk/practice/claims/two">{n}</a>'
    session = SimpleNamespace(get=lambda *args, **kwargs: html)
    with pytest.raises(SudrfError):
        H.vsrf_find(session, number=n)
    html = '<div>Найдено 1</div>' + _vs_search_row(n, "one").replace('/lk/practice/claims/one', 'https://example.invalid/lk/practice/claims/one')
    with pytest.raises(SudrfError):
        H.vsrf_find(session, number=n)


def test_vsrf_card_cannot_mix_different_proceedings():
    html = _vs_card() + _vs_search_row("5-КГ26-2-К2", "two")
    with pytest.raises(SudrfError):
        H.parse_vsrf_card(html, H.VSRF + "/lk/practice/claims/one")


def test_vsrf_requires_exact_full_applicant_and_lower_court():
    card = H.parse_vsrf_card(_vs_card(), H.VSRF + "/lk/practice/claims/one")
    assert H.vsrf_matches_lower(card, "Иванов Иван Иванович", "Первый районный суд", "2-1/2026")
    assert not H.vsrf_matches_lower(card, "Иванов", "Первый районный суд", "2-1/2026")
    assert not H.vsrf_matches_lower(card, "Иванов Иван Петрович", "Первый районный суд", "2-1/2026")
    assert not H.vsrf_matches_lower(card, "Иванов Иван Иванович", "Первый районный суд другого города", "2-1/2026")
    assert not H.vsrf_matches_lower(card, "Иванов Иван Иванович", "Первый районный суд", "2-2/2026")
    card.parties = [("Ответчик", "Иванов Иван Иванович")]
    assert not H.vsrf_matches_lower(card, "Иванов Иван Иванович", "Первый районный суд", "2-1/2026")


def test_ksrf_fio_search_is_not_a_monitoring_card():
    url = H.ksrf_url(fio="Иванов Иван Иванович")
    session = SimpleNamespace(get=lambda *args, **kwargs: _ks_rows("111/15-01/2026"))
    with pytest.raises(SudrfError):
        H.fetch(session, url)
    rows = H.ksrf_find(session, fio="Иванов Иван Иванович")
    assert len(rows) == 1 and rows[0][0] == H.ksrf_url("111/15-01/2026")
    card = H.parse_ksrf(session.get(url), url)
    assert card.url == H.ksrf_url("111/15-01/2026")


def _base_chain(**kwargs):
    base = dict(id=1, instance="Первая инстанция", uid="", chain_override=None, client="Иванов Иван Иванович",
                parties="Истец: Иванов Иван Иванович; Ответчик: ООО Ромашка Плюс", fi_number="", fi_court="",
                entry_date="01.01.2026", court_region="Москва", category="Гражданское дело (ГПК РФ)",
                court_name="Первый районный суд", number="2-1/2026", site_snapshot="")
    base.update(kwargs)
    return base


def test_chains_do_not_automatically_group_ks_or_unverified_vs():
    from courtmon import chains as CH
    lo = _base_chain()
    vs = _base_chain(id=2, instance=H.INST_VS, number="5-КГ26-1-К2", fi_number=lo["number"],
                     fi_court=lo["court_name"], entry_date="01.05.2026", court_region="Высшие суды")
    ks = dict(vs, id=3, instance=H.INST_KS, number="111/15-01/2026")
    chain, basis = CH.build(None, [lo, vs, ks])
    assert len(set(chain.values())) == 3
    lo.update(chain_override="LINK:1"); ks.update(chain_override="LINK:1")
    chain, basis = CH.build(None, [lo, vs, ks])
    assert chain[1] == chain[3] and basis[3] == "manual"


def test_chains_link_verified_vs_only_to_unique_exact_lower_identity():
    import json
    from courtmon import chains as CH
    lo = _base_chain()
    card = H.parse_vsrf_card(_vs_card(), H.VSRF + "/lk/practice/claims/one")
    snapshot = json.dumps({"info": card.info, "parties": card.parties}, ensure_ascii=False)
    vs = _base_chain(id=3, instance=H.INST_VS, number=card.number, fi_number=lo["number"],
                     fi_court=lo["court_name"], entry_date="01.05.2026", court_region="Высшие суды",
                     site_snapshot=snapshot)
    other = _base_chain(id=2, court_name="Первый районный суд другого города")
    chain, basis = CH.build(None, [lo, vs, other])
    assert chain[1] == chain[3] and chain[2] != chain[3] and basis[3] == "lower"
    other["court_name"] = lo["court_name"]
    chain, basis = CH.build(None, [lo, vs, other])
    assert chain[3] == 3 and 3 not in basis


def test_monitor_rejects_wrong_highcourt_number_before_apply(monkeypatch):
    from courtmon import monitor
    c = dict(url=H.VSRF + "/lk/practice/claims/one", number="5-КГ26-1-К2")
    monkeypatch.setattr(monitor, "court_of", lambda *args: {"platform": "vsrf"})
    monkeypatch.setattr(H, "fetch", lambda *args: SimpleNamespace(number="5-КГ26-2-К2"))
    def no_apply(*args):
        raise AssertionError("incorrect card must never be applied")
    monkeypatch.setattr(monitor, "apply_card", no_apply)
    with pytest.raises(SudrfError):
        monitor.check_case(object(), object(), c)


def test_monitor_pins_old_ksrf_fio_url_to_known_complaint_number(monkeypatch):
    from courtmon import monitor
    expected = "111/15-01/2026"
    c = dict(url=H.ksrf_url(fio="Иванов Иван Иванович"), number=expected)
    seen = []
    monkeypatch.setattr(monitor, "court_of", lambda *args: {"platform": "ksrf"})
    def get_card(_session, url):
        seen.append(url)
        return SimpleNamespace(number=expected)
    monkeypatch.setattr(H, "fetch", get_card)
    monkeypatch.setattr(monitor, "apply_card", lambda *args: ["checked"])
    assert monitor.check_case(object(), object(), c) == ["checked"]
    assert seen == [H.ksrf_url(expected)]


def test_monitor_auto_vsrf_discovery_rejects_ambiguous_or_different_court(monkeypatch):
    from courtmon import monitor, chains
    lo = _base_chain()
    lo["court_level"] = "district"
    cas = _base_chain(id=2, instance="Кассация", court_level="cassation",
                      fi_number=lo["number"], fi_court=lo["court_name"])
    vs = {"id": 77, "name": H.VSRF_NAME, "enabled": True, "platform": "vsrf", "level": "supreme"}
    db = SimpleNamespace(courts=lambda: [vs])
    monkeypatch.setattr(monitor, "load_v4", lambda *args: None)
    monkeypatch.setattr(chains, "members", lambda *args: ([lo, cas], {}))
    monkeypatch.setattr(monitor, "known_keys", lambda *args: (set(), set()))
    monkeypatch.setattr(monitor, "is_known", lambda *args: False)
    lo["url"] = cas["url"] = ""
    url = H.VSRF + "/lk/practice/claims/one"
    number = "5-КГ26-1-К2"
    selection = [(url, number, {})]
    html = _vs_card(court="Первый районный суд другого города")
    monkeypatch.setattr(H, "vsrf_find", lambda *args, **kwargs: selection)
    session = SimpleNamespace(get=lambda *args, **kwargs: html)
    found, notes = monitor.find_all_instances(session, db, lo)
    assert not found and notes
    html = _vs_card()
    selection.append((H.VSRF + "/lk/practice/claims/two", number, {}))
    found, notes = monitor.find_all_instances(session, db, lo)
    assert not found and notes
    selection.pop()
    found, notes = monitor.find_all_instances(session, db, lo)
    assert len(found) == 1 and not notes and found[0][1] == url
