"""Portable fixture/structure checks, do not claim Swift execution."""
from datetime import datetime
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "ios/CourtCore/Sources/CourtCore/PersonalReader.swift"
UI = ROOT / "ios/CourtMobile/Sources/PersonalMobileViews.swift"
FIXTURE = ROOT / "ios/CourtCore/Tests/CourtCoreTests/Fixtures/personal_registry_order.json"


def literal_clock(value):
    # Independent reference for this synthetic fixture's literal courts' dates.
    # No conversion to a known court timezone or calendar event.
    value = value.strip()
    for pattern, iso in [(r"(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?", True),
                         (r"(\d{1,2})\.(\d{1,2})\.(\d{4})(?: (\d{1,2}):(\d{2})(?::(\d{2}))?)?",False)]:
        m = re.fullmatch(pattern,value,flags=re.ASCII)
        if m:
            a,b,c,h,minute,s = m.groups()
            try:
                dt=datetime(int(a if iso else c),int(b),int(c if iso else a),int(h or 0),int(minute or 0),int(s or 0))
            except ValueError:
                return None
            return dt,h is not None
    return None


class PersonalRegistryOrderContract(unittest.TestCase):
    def setUp(self):
        self.f=json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.core=CORE.read_text(encoding="utf-8")
        self.ui=UI.read_text(encoding="utf-8")

    def test_exact_four_field_fixture_and_stable_order(self):
        rows=self.f["rows"]
        self.assertTrue(all(set(r)=={"number","court_name","instance","next_hearing"} for r in rows))
        def key(index):
            row=rows[index]
            hearing=literal_clock(row["next_hearing"])
            if hearing is None:
                return (1,row["number"],index)
            dt,known=hearing
            return (0,dt.date(),not known,dt.time() if known else None,row["number"],index)
        order=sorted(range(len(rows)),key=key)
        self.assertEqual(order,self.f["registry_order"])
        self.assertEqual(len(order),len(set(order)))
        today=literal_clock(self.f["now"])[0].date()
        self.assertEqual([i for i in order if literal_clock(rows[i]["next_hearing"]) is not None
                          and literal_clock(rows[i]["next_hearing"])[0].date()==today], self.f["today_order"])

    def test_no_sentinel_and_same_order_helper(self):
        self.assertIn("public static func registryOrder(cases:[PersonalReaderCase])", self.core)
        self.assertIn("if lhs.knownTime != rhs.knownTime { return lhs.knownTime }",self.core)
        self.assertIn("left<right",self.core)
        self.assertIn("return withinDayOrder(lhs,rhs)",self.core)
        self.assertIn(".sorted(by:withinDayOrder)",self.core)
        self.assertIn("return lhs.index<rhs.index",self.core)
        self.assertIn("return dated.map { $0.record } + undated.map { $0.record }",self.core)
        self.assertIn("PersonalAgenda.registryOrder(cases:matching)",self.ui)
        self.assertNotIn(".distantFuture", self.ui)

    def test_date_only_not_midnight_and_invalid_not_fabricated(self):
        rows=self.f["rows"]
        self.assertTrue(literal_clock(rows[2]["next_hearing"])[1])
        self.assertFalse(literal_clock(rows[0]["next_hearing"])[1])
        for i in [3,8,9]:
            self.assertIsNone(literal_clock(rows[i]["next_hearing"]))
        self.assertIn('Set(["number","court_name","instance","next_hearing"])',self.core)
        self.assertIn("reader.checked,let snapshot=reader.snapshot",self.ui)
        self.assertIn("пояс не указан",self.ui)
        self.assertIn("Дата заседания в снимке не распознана",self.ui)


if __name__=="__main__":
    unittest.main()
