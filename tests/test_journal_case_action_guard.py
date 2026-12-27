"""Synthetic exact-selection guard for journal/deadline routes; no actual app startup."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from courtmon.ui_main import MainWindow


class JournalSelectionGuard(TestCase):
    def setUp(self):
        self.ct = SimpleNamespace(
            select_case=Mock(return_value=True), current_id=Mock(return_value=4),
            edit_case=Mock(), show_events=Mock(), show_chain=Mock(),
            open_url=Mock(), open_folder=Mock())
        self.db = SimpleNamespace(case=Mock(return_value={"id": 4}))
        self.status = Mock()
        self.w = SimpleNamespace(
            cases_tab=self.ct, db=self.db,
            tabs=SimpleNamespace(setCurrentWidget=Mock()),
            changes_tab=SimpleNamespace(refresh=Mock()),
            statusBar=Mock(return_value=self.status),
            enforce_license_lock=Mock())
        ctx=patch("courtmon.license.ui_allowed", return_value=True)
        self.allowed=ctx.start()
        self.addCleanup(ctx.stop)

    def invoke(self, what="card"):
        MainWindow.open_case_from_journal(self.w, 4, what)

    def assert_no_action(self):
        for name in ("edit_case", "show_events", "show_chain", "open_url", "open_folder"):
            getattr(self.ct,name).assert_not_called()
        self.w.changes_tab.refresh.assert_not_called()

    def test_select_failure_does_not_open_previous_case(self):
        self.ct.select_case.return_value=False
        self.ct.current_id.return_value=9
        self.invoke()
        self.assert_no_action()

    def test_wrong_current_id_does_not_open(self):
        self.ct.current_id.return_value=9
        self.invoke("site")
        self.assert_no_action()

    def test_stale_case_does_not_change_tab_or_open(self):
        self.db.case.return_value=None
        self.invoke()
        self.w.tabs.setCurrentWidget.assert_not_called()
        self.ct.select_case.assert_not_called()
        self.assert_no_action()

    def test_deleted_after_selection_does_not_open(self):
        self.db.case.side_effect=[{"id":4},None]
        self.invoke("folder")
        self.assert_no_action()

    def test_locked_before_or_during_selection_does_not_open(self):
        for replies in ([False], [True,False]):
            self.allowed.side_effect=replies
            self.invoke()
            self.assert_no_action()
        self.assertEqual(self.w.enforce_license_lock.call_count,2)

    def test_exact_case_normal_routes(self):
        for key, name in (("card","edit_case"),("events","show_events"),
                          ("chain","show_chain"),("site","open_url"),
                          ("folder","open_folder")):
            self.invoke(key)
            getattr(self.ct,name).assert_called_once_with()
        self.assertEqual(self.w.changes_tab.refresh.call_count,5)
        self.invoke("list")
        self.assertEqual(self.w.changes_tab.refresh.call_count,5)
        self.assertEqual(self.ct.select_case.call_count,6)
