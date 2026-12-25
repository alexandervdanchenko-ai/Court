"""Portable civil-date/reference and source checks, not Swift execution."""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import unittest

ROOT=Path(__file__).resolve().parents[1]
FIXTURE=ROOT/"ios/CourtCore/Tests/CourtCoreTests/Fixtures/personal_anchored_agenda.json"
CORE=ROOT/"ios/CourtCore/Sources/CourtCore/PersonalReader.swift"
UI=ROOT/"ios/CourtMobile/Sources/PersonalMobileViews.swift"
from test_ios_registry_order_contract import literal_clock


def range_for(period,anchor):
    if period=="today":
        return anchor,anchor+timedelta(days=1)
    if period=="calendarWeek":
        monday=anchor-timedelta(days=anchor.weekday())
        return monday,monday+timedelta(days=7)
    if period=="thisMonth":
        start=anchor.replace(day=1)
        end=date(anchor.year+1,1,1) if anchor.month==12 else date(anchor.year,anchor.month+1,1)
        return start,end
    return None


class AnchoredAgendaContract(unittest.TestCase):
    def setUp(self):
        self.f=json.loads(FIXTURE.read_text())
        self.c=CORE.read_text()
        self.v=UI.read_text()

    def test_selected_civil_day_monday_week_month_leap(self):
        for r in self.f["windows"]:
            with self.subTest(period=r["period"],anchor=r["anchor"]):
                start,end=range_for(r["period"],date.fromisoformat(r["anchor"]))
                previous=range_for(r["period"],start-timedelta(days=1))[0]
                next_start=range_for(r["period"],end)[0]
                self.assertEqual((start.isoformat(),end.isoformat(),previous.isoformat(),next_start.isoformat()),
                                 (r["start"],r["end"],r["previous"],r["next"]))

    def test_selected_week_literal_clock_and_rolling_now(self):
        rows=self.f["rows"]
        self.assertTrue(all(set(r)=={"number","court_name","instance","next_hearing"} for r in rows))
        now=literal_clock(self.f["now"])[0].date()
        start,end=range_for("calendarWeek",date.fromisoformat(self.f["selected_week"]))
        parsed=[(i,r,literal_clock(r["next_hearing"])) for i,r in enumerate(rows)]
        valid=[x for x in parsed if x[2] is not None]
        selected=[x for x in valid if start<=x[2][0].date()<end]
        selected.sort(key=lambda x:(x[2][0].date(),not x[2][1],
                                    x[2][0].time() if x[2][1] else None,x[1]["number"],x[0]))
        self.assertEqual([x[0] for x in selected],self.f["selected_week_rows"])
        self.assertEqual(len(rows)-len(valid),self.f["undated"])
        self.assertEqual(sum(x[2][0].date()<now for x in valid),self.f["past"])
        self.assertEqual([x[0] for x in valid if now<=x[2][0].date()<now+timedelta(days=7)],self.f["rolling_rows"])

    def test_source_controls_and_preserved_authority(self):
        for s in ("case today, calendarWeek, nextSevenDays, thisMonth, upcoming",
                  "(calendar.component(.weekday,from:day)+5)%7",
                  "guard direction == -1 || direction == 1",
                  "return next.start", "day>=start", "end.map({day<$0})",
                  ".sorted(by:withinDayOrder)",
                  "case .nextSevenDays: end=calendar.date(byAdding:.day,value:7,to:today) ?? today",
                  "case .upcoming: end=nil",
                  'Set(["number","court_name","instance","next_hearing"])'):
            self.assertIn(s,self.c)
        for s in ('case .calendarWeek: return "Неделя (пн–вс, МСК)"',
                  'Button("Сегодня") { anchor=nil }',
                  'accessibilityLabel("Предыдущий период")',
                  'accessibilityLabel("Следующий период")',
                  'reader.checked,let snapshot=reader.snapshot',
                  '.onChange(of:period) { _ in anchor=nil }',
                  'PersonalAgenda.build(cases:cases,period:period,now:now,anchor:anchor)',
                  "пояс не указан","Назначения в снимке"):
            self.assertIn(s,self.v)


if __name__=="__main__":
    unittest.main()
