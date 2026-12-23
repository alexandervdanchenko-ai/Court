"""Portable source checks for iOS authenticated detail navigation."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "ios"

def read(name):
    return (IOS / name).read_text(encoding="utf-8")

class CommercialCaseDetailTests(unittest.TestCase):
    def test_both_list_and_agenda_open_native_detail(self):
        view=read("CourtMobile/Sources/PersonalMobileViews.swift")
        row=view.split("private func row(",1)[1].split("private func agenda(",1)[0]
        self.assertIn("Button {",row)
        self.assertIn("guard phase == .active,reader.checked,reader.access != nil,!reader.loading,",row)
        self.assertIn("PersonalReaderSelection(record:c,snapshot:snapshot)",row)
        self.assertIn("showDetail=true",row)
        self.assertIn("minHeight:44",row)
        self.assertIn("row(c,agenda:true)",view)
        self.assertIn("row(c,agenda:false)",view)
        self.assertIn(".navigationDestination(isPresented:$showDetail)",view)
        self.assertNotIn("NavigationSplitView",view)

    def test_detail_data_only_from_current_authorized_snapshot(self):
        view=read("CourtMobile/Sources/PersonalMobileViews.swift")
        detail=view.split("private struct PersonalCaseDetail:",1)[1].split("struct PersonalReaderStatus:",1)[0]
        self.assertIn("if phase == .active,reader.checked,reader.access != nil,!reader.loading,",detail)
        self.assertIn("let record=selection?.resolve(in:snapshot)",detail)
        self.assertIn('if value != .active { query=""; selection=nil; showDetail=false }',view)
        self.assertIn('if !value { query=""; selection=nil; showDetail=false }',view)
        self.assertIn(".privacySensitive()",detail)
        self.assertIn("Карточка недоступна",detail)
        self.assertNotIn("@State",detail)
        self.assertNotIn("URLSession",detail)

    def test_explicit_unknown_fields_only_actual_v3_values(self):
        view=read("CourtMobile/Sources/PersonalMobileViews.swift")
        detail=view.split("private struct PersonalCaseDetail:",1)[1].split("struct PersonalReaderStatus:",1)[0]
        for marker in ("record.number","record.court_name","record.instance","PersonalHearingDate.parse(record.next_hearing)",
                       'detailField("Вид судебного события","Не передан в снимке")',
                       'detailField("Кабинет / зал","Не передан в снимке")',
                       'detailField("Истец","Не передан в снимке")',
                       'detailField("Ответчик","Не передан в снимке")',
                       'detailField("Официальная ссылка суда","Не передана в снимке")'):
            self.assertIn(marker,detail)
        self.assertNotIn("openURL(",detail)
        self.assertNotIn("Link(destination:",detail)
        self.assertIn("пояс не указан",detail)

    def test_selection_only_index_and_snapshot_identity(self):
        core=read("CourtCore/Sources/CourtCore/PersonalReader.swift")
        selection=core.split("public struct PersonalReaderSelection",1)[1].split("public struct PersonalReaderCursor",1)[0]
        self.assertIn("private let index:Int",selection)
        self.assertIn("private let uploadID:String",selection)
        self.assertIn("private let node:String",selection)
        self.assertNotIn("private let record",selection)
        self.assertIn("snapshot.node==node,snapshot.upload_id==uploadID,snapshot.cases.indices.contains(index)",selection)
        native=read("CourtCore/Tests/CourtCoreTests/PersonalReaderSelectionTests.swift")
        self.assertIn('upload:"synthetic-new"',native)
        self.assertIn('node:"synthetic-other"',native)

if __name__ == "__main__":
    unittest.main()
