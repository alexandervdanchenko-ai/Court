"""Input recognition regressions: no portal fetch, UI or database."""
from courtmon.parsing_input import detect


def test_exact_kad_number_wins_before_vs_prefix():
    for value, expected in (
        ("А50-5568/2008", "А50-5568/2008"),
        ("A50-5568/2008", "А50-5568/2008"),
        ("а50 - 5568 / 2008", "А50-5568/2008"),
        ("a50-5568/08", "А50-5568/08"),
        ("А40-366112/2025", "А40-366112/2025"),
    ):
        result=detect(value)
        assert result["kind"]=="number"
        assert result["platform"]=="kad"
        assert result["number"]==expected
        assert result["url"] is None and result["uid"] is None


def test_incomplete_or_embedded_kad_text_does_not_trigger_high_court():
    for value in (
        "А50-5568",
        "А50-5568/",
        "А50-5568/2",
        "дело № А50-5568/2008",
        "А50-5568/2008 extra",
        "А50-5568/15-01/2026",
        "А00-5568/2026",
        "А50-0/2026",
        "А50-5568/1800",
        "А50-5568/2008\nещё",
        "prefix A50-5568/2008",
    ):
        assert detect(value)["platform"] not in ("kad","vsrf","ksrf"), value


def test_existing_supreme_constitutional_and_general_court_examples():
    # Exact existing regressions from test_core.py and test_services.py.
    assert detect("5-КФ26-3174-К2")["platform"]=="vsrf"
    assert detect("305-ЭС24-1234")["platform"]=="vsrf"
    assert detect("7443/15-01/2026")["platform"]=="ksrf"
    assert detect("8Г-30619/2023")["platform"] is None
    assert detect("50RS0021-01-2026-004051-02")["kind"]=="uid"
    assert detect("дело № 2-1370/2026")["number"]=="2-1370/2026"


def test_existing_url_platform_recognition_unchanged():
    assert detect("https://kad.arbitr.ru/Card/7c689983-b9ae-45ef-9692-553d13396cc4")["platform"]=="kad"
    assert detect("https://www.mos-gorsud.ru/rs/example/services/cases/civil/details/fixture")["platform"]=="mos-gorsud"
    assert detect("https://example.sudrf.ru/modules.php?name=sud_delo")["platform"]=="sudrf"
    assert detect("https://vsrf.ru/lk/practice/claims/123")["platform"]=="vsrf"
    assert detect("https://ksrf.ru/")["platform"]=="ksrf"
