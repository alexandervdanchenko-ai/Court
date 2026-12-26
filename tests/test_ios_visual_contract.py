"""Portable source-contract tests only; native SwiftUI layout requires Xcode."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "ios/CourtMobile/Sources"


def read(name):
    return (IOS / name).read_text(encoding="utf-8")


def test_light_palette_matches_approved_concept_02():
    source = read("CourtDesign.swift")
    palette = dict(re.findall(r"static let (\w+) = adaptive\(0x([0-9A-F]{6}),", source))
    assert palette == {
        "burgundy": "5B3980", "brandRule": "5B3980",
        "canvas": "F5F5F7", "surface": "FFFFFF", "header": "FFFFFF",
        "raised": "F4F4F6", "line": "E4E4E8",
        "text": "1E1E20", "muted": "606169", "selected": "EEE9F4",
    }
    assert "trait" in source and "userInterfaceStyle" in source
    assert "0x910029" not in source and "0xECF4F7" not in source
    header = source.split("struct CourtBrandHeader:", 1)[1].split("struct CourtSectionHeading:", 1)[0]
    assert ".background(CourtDesign.header)" in header
    assert ".foregroundStyle(CourtDesign.text)" in header
    assert ".foregroundStyle(CourtDesign.muted)" in header
    assert ".font(.title2.weight(.bold))" in header and ".font(.custom" not in source


def test_light_palette_text_contrast():
    source = read("CourtDesign.swift")
    palette = dict(re.findall(r"static let (\w+) = adaptive\(0x([0-9A-F]{6}),", source))

    def luminance(rgb):
        srgb = [int(rgb[i:i+2], 16) / 255 for i in (0, 2, 4)]
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in srgb]
        return sum(v * w for v, w in zip(linear, (.2126, .7152, .0722)))

    for foreground in ("text", "muted", "burgundy"):
        for background in ("canvas", "surface", "header", "raised", "selected"):
            lo, hi = sorted((luminance(palette[foreground]), luminance(palette[background])))
            assert (hi + .05) / (lo + .05) >= 4.5, (foreground, background)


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
