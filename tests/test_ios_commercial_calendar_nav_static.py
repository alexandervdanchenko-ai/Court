"""Portable commercial navigation contract; no native SwiftUI layout claim."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
s = (ROOT / "ios/CourtMobile/Sources/PersonalMobileViews.swift").read_text(encoding="utf-8")

def test_commercial_tab_names():
    tabs = re.findall(r'\.tabItem\s*\{\s*Label\("([^"]+)"', s)
    assert tabs == ["Дела", "Календарь", "Аккаунт"]
    assert 'CourtBrandHeader(title:hearingsOnly ? "Календарь" : "Реестр дел"' in s
    assert '.navigationTitle(hearingsOnly ? "Календарь" : "Дела")' in s

def test_calendar_still_has_period_navigation_and_search():
    for value in (".today", ".calendarWeek", ".nextSevenDays", ".thisMonth", ".upcoming",
                  "Предыдущий период", "Следующий период", 'Button("Сегодня")',
                  'needle.isEmpty || [c.number,c.court_name,c.instance]',
                  "PersonalAgenda.build", "PersonalAgenda.registryOrder"):
        assert value in s

def test_account_and_scene_privacy_remain():
    for value in ("PersonalAccountView(reader:reader)", "PersonalReaderStatus(reader:reader)",
                  "phase != .active", ".privacySensitive()", "reader.deactivate()",
                  "Подписка подтверждена", "Статус подписки не подтверждён",
                  ".tint(CourtDesign.burgundy)"):
        assert value in s
