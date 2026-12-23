"""Portable source checks only. Native XCTest and SwiftUI require Mac/Xcode."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "ios"

def read(name):
    return (IOS / name).read_text(encoding="utf-8")

class CommercialRegistrySourceTests(unittest.TestCase):
    def test_only_confirmed_snapshot_can_reach_registry(self):
        view = read("CourtMobile/Sources/PersonalMobileViews.swift")
        gate = view.index("reader.checked,reader.access != nil,let snapshot=reader.snapshot")
        self.assertGreater(view.index("registry(matching)", gate), gate)
        self.assertEqual(view.count("registry(matching)"), 1)
        self.assertIn("return cases.filter { registryFilter.includes($0,today:today) }", view)
        self.assertIn("let today=PersonalAgenda.calendar.startOfDay(for:Date())", view)
        self.assertNotIn("@AppStorage",view)
        self.assertNotIn("@SceneStorage",view)

    def test_compact_picker_and_empty_distinction(self):
        view = read("CourtMobile/Sources/PersonalMobileViews.swift")
        registry = view.split("private func registry(_ cases:",1)[1].split("var body:some View",1)[0]
        self.assertIn('Picker("Фильтр по дате заседания",selection:$registryFilter)',registry)
        self.assertIn(".pickerStyle(.menu)",registry)
        self.assertIn(".frame(minHeight:44)", registry)
        self.assertIn("Нет дел по этому фильтру",registry)
        self.assertIn("Показать все даты",registry)
        self.assertIn("registryFilter = .all",registry)
        self.assertIn("Реестр не меняется",registry)
        self.assertIn("Прошедшая дата в снимке не подтверждает, что заседание состоялось.",registry)
        self.assertIn("Дата отсутствует или не распознана",registry)
        for label in ("Все дела","Сегодня и позже","Без даты","Прошедшая дата"):
            self.assertIn(label,view)
        self.assertNotIn("NavigationSplitView",view)

    def test_shared_parser_and_moscow_day_boundary(self):
        core = read("CourtCore/Sources/CourtCore/PersonalReader.swift")
        filter_code = core.split("public enum PersonalRegistryFilter",1)[1].split("public enum PersonalAgendaPeriod",1)[0]
        for marker in ("case all, upcoming, withoutDate, pastDate",
                       "PersonalHearingDate.parse(record.next_hearing)",
                       "return self == .withoutDate",
                       "let calendar=PersonalAgenda.calendar",
                       "let boundary=calendar.startOfDay(for:today)",
                       "return day >= boundary","return day < boundary"):
            self.assertIn(marker,filter_code)
        self.assertNotIn("URLSession",filter_code)
        self.assertNotIn("FileManager",filter_code)
        self.assertNotIn("UserDefaults",filter_code)

    def test_native_test_matrix_present_not_executed_here(self):
        tests = read("CourtCore/Tests/CourtCoreTests/PersonalRegistryFilterTests.swift")
        for marker in ("2026-12-22T22:30:00Z","31.02.2026 09:00","2026-12-23T09:00:00Z",
                       "numbers(.all)","numbers(.upcoming)","numbers(.pastDate)",
                       "numbers(.withoutDate)","Set(groups)"):
            self.assertIn(marker,tests)

if __name__ == "__main__":
    unittest.main()
