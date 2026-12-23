"""Windows/Qt end-to-end search gate using real parser and in-memory case register."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
from unittest.mock import patch
import unittest

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from courtmon import chains, monitor, mosgorsud as MG, sudrf
from courtmon.batch import case_key
from courtmon.db import Database
from courtmon.ui_main import CasesTab

UID = "77RS9999-02-2026-000001-01"
ROOT = "https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/synthetic-root"
BAD = "https://www.mos-gorsud.ru/rs/unavailable/services/cases/civil/details/synthetic-bad"
LOWER = "https://www.mos-gorsud.ru/rs/fixture/services/cases/civil/details/synthetic-lower"
EXTERNAL = "https://mos-gorsud.ru.invalid/rs/fixture/services/cases/civil/details/synthetic-external"

def html_card(number, court, links):
    def row(label, value):
        return f'<div class="row"><div class="left">{label}</div><div class="right">{value}</div></div>'
    body = row("Номер дела", number) + row("Уникальный идентификатор дела", UID)
    body += "".join(row("Номер дела в суде нижестоящей инстанции", f'<a href="{link}">Связанное дело</a>') for link in links)
    return (f'<ul class="breadcrumb"><li>{court}</li><li>Информация по гражданским делам</li></ul>'
            f'<div class="card-sud">{body}</div>')

PAGES = {
    case_key(ROOT): html_card("33-99999/2026", "Московский городской суд", [BAD, LOWER, EXTERNAL]),
    case_key(BAD): "<html>Доступ ограничен</html>",
    case_key(LOWER): html_card("2-99999/2026", "Тестовый районный суд", [ROOT]),
}


class OfflineSession:
    browser_port = 123

    def get(self, *args, **kwargs):
        raise AssertionError("Unexpected network request")


class TabFixture(QWidget):
    def __init__(self, db, cid):
        super().__init__()
        self.db = db
        self.cid = cid
        self.check_calls = []
        self.refresh_calls = 0

    def current_id(self):
        return self.cid

    def refresh(self):
        self.refresh_calls += 1

    def _check(self, ids):
        self.check_calls.append(ids)


class InstanceEndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.db = Database(Path(":memory:"))
        # This is explicitly an isolated, memory-only registry with no unrelated courts.
        self.db.conn.execute("DELETE FROM courts")
        root_court = self.db.mos_court(ROOT, "Московский городской суд")
        self.db.mos_court(LOWER, "Тестовый районный суд")
        self.cid = self.db.save_case(dict(category="Гражданское дело (ГПК РФ)", court_id=root_court["id"],
                                          uid=UID, number="33-99999/2026", url=ROOT, instance="Апелляция",
                                          client="Тестовый доверитель", status="Тестовый статус",
                                          monitored=1, state="В производстве", parties=""))
        self.tab = TabFixture(self.db, self.cid)

    def tearDown(self):
        self.tab.close()
        self.tab.deleteLater()
        self.app.processEvents()
        while QApplication.overrideCursor() is not None:
            QApplication.restoreOverrideCursor()
        self.db.conn.close()

    def search(self, choice):
        calls, state = [], {}
        def fetch(_session, link, _port):
            calls.append(case_key(link))
            return MG.parse_card(PAGES[case_key(link)], link)

        def inspect():
            dialog = self.app.activeModalWidget()
            if not isinstance(dialog, QMessageBox):
                state["error"] = "Message box missing"
                if dialog:
                    dialog.reject()
                return
            state.update(text=dialog.text(), detail=dialog.detailedText(), icon=dialog.icon())
            button = dialog.button(choice)
            if button:
                button.click()
            else:
                state["error"] = "Expected button missing"
                dialog.reject()

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(inspect)
        with patch.object(sudrf, "Session", return_value=OfflineSession()), patch.object(MG, "fetch_card", side_effect=fetch):
            try:
                timer.start(0)
                CasesTab.find_appeal(self.tab)
            finally:
                timer.stop()
        self.assertNotIn("error", state)
        self.assertIsNone(QApplication.overrideCursor())
        self.assertNotIn(case_key(EXTERNAL), calls)
        self.assertIn(case_key(BAD), calls)
        return state, calls

    def test_partial_graph_adds_actual_lower_case_and_repeat_does_not_duplicate(self):
        first, calls = self.search(QMessageBox.Yes)
        self.assertEqual(first["icon"], QMessageBox.Warning)
        self.assertIn("не полностью", first["text"])
        self.assertIn("2-99999/2026", first["detail"])
        self.assertEqual(len(calls), 3)
        rows = self.db.cases()
        self.assertEqual(len(rows), 2)
        lower = next(row for row in rows if row["url"] == LOWER)
        self.assertEqual(lower["number"], "2-99999/2026")
        self.assertEqual(lower["uid"], UID)
        self.assertEqual(lower["monitored"], 1)
        self.assertEqual(lower["client"], "Тестовый доверитель")
        members, _ = chains.members(self.db, self.cid)
        self.assertEqual({row["id"] for row in members}, {self.cid, lower["id"]})
        self.assertEqual(self.tab.check_calls, [[lower["id"]]])
        self.assertEqual(self.tab.refresh_calls, 1)
        again, _ = self.search(QMessageBox.Ok)
        self.assertIn("не полностью", again["text"])
        self.assertEqual(len(self.db.cases()), 2)
        self.assertEqual(self.tab.check_calls, [[lower["id"]]])

    def test_decline_does_not_add_to_actual_case_register(self):
        result, calls = self.search(QMessageBox.No)
        self.assertEqual(result["icon"], QMessageBox.Warning)
        self.assertIn("2-99999/2026", result["detail"])
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(self.db.cases()), 1)
        self.assertEqual(self.tab.refresh_calls, 0)
        self.assertEqual(self.tab.check_calls, [])


if __name__ == "__main__":
    unittest.main()

