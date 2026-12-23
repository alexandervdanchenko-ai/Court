"""Portable source-contract tests only; native SwiftUI layout requires Xcode."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "ios/CourtMobile/Sources"


def read(name):
    return (IOS / name).read_text(encoding="utf-8")


def test_brand_palette_is_desktop_burgundy():
    source = read("CourtDesign.swift")
    theme = (ROOT / "courtmon/theme.py").read_text(encoding="utf-8")
    burgundy = theme.split('"burgundy":', 1)[1].split('"graphite":', 1)[0]
    for colour in ("39404B", "910029", "ECF4F7", "FFFFFF", "CBD6DC", "2A3039"):
        assert "#" + colour in burgundy
        assert "0x" + colour in source
    assert "trait" in source and "userInterfaceStyle" in source


def test_reworked_screens_keep_navigation_refresh_and_legacy_actions():
    cases, hearings, details, root = (read(x) for x in
        ("CasesView.swift", "OtherViews.swift", "CaseDetailView.swift", "CourtMobileApp.swift"))
    for source in (cases, hearings):
        assert "CourtBrandHeader(" in source and "LazyVStack" in source
        assert ".navigationDestination(for: String.self)" in source
        assert ".refreshable { await store.reload() }" in source
    assert 'store.command("add_case"' in cases
    assert "CourtCaseHero(c: c)" in details
    assert 'store.command("check"' in details
    assert "store.hardLocked" in root and "store.softLocked" in root
    assert "LockView(info: info)" in root and "LicenseBanner(info: info)" in root
    assert ".tint(CourtDesign.burgundy)" in root


def test_no_fabricated_time_or_healthy_state_in_new_widgets():
    source = read("CourtDesign.swift")
    assert '"Время не указано"' in source and "DateParse.hasKnownTime(raw)" in source
    assert "DateParse.ru(date, time: false)" in source
    assert "store.snapshot == nil" in read("CasesView.swift")
    assert "Это не подтверждение отсутствия заседаний" in read("OtherViews.swift")
    assert "Подтверждённого снимка пока нет" in read("CourtMobileApp.swift")
    models = (ROOT / "ios/CourtCore/Sources/CourtCore/Models.swift").read_text(encoding="utf-8")
    regex = re.search(r'raw.range\(of: #"(.*?)"#', models)
    assert regex
    for value, expected in (("2026-12-23", False), ("23.12.2026", False),
                            ("2026-12-23 09:00", True), ("2026-12-23 00:00", True),
                            ("2026-12-23 25:61", False)):
        assert bool(re.search(regex[1], value)) == expected
