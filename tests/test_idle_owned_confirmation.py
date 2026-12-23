"""Offline regression for idle cleanup ownership confirmation.

Only synthetic page lists and mocked HTTP/DevTools calls. No browser process,
network endpoint, actual profile, or court URL is opened.
"""
import unittest
from unittest.mock import Mock, patch

from courtmon import cdp


class FakeRequestError(Exception):
    pass


def page(tid, url="about:blank"):
    return {"id": tid, "url": url, "webSocketDebuggerUrl": "ws://synthetic/" + tid}


class IdleOwnedConfirmationTests(unittest.TestCase):
    def run_idle(self, pages, *, owns=("owned",), profile=True, running=True,
                 get_side_effect=None, busy_reasons=None, handoff_reasons=None):
        win = Mock()
        win.key = "chrome-synthetic"
        win.base = "http://127.0.0.1:9999"
        win.port = 9999
        win.profile = "/synthetic-profile-never-read"
        win.pages.side_effect = pages
        win.running.return_value = running
        win.shutdown.return_value = True
        requests = Mock()
        requests.RequestException = FakeRequestError
        requests.get.return_value = Mock(status_code=500, ok=False)
        if get_side_effect is not None:
            requests.get.side_effect = get_side_effect
        logs = []
        with patch.object(cdp, "requests", requests), \
             patch.object(cdp, "idle_reason", return_value="", side_effect=busy_reasons), \
             patch.object(cdp, "own_ids", return_value=set(owns)), \
             patch.object(cdp, "own_remove") as removed, \
             patch.object(cdp, "handoffs", return_value=[], side_effect=handoff_reasons), \
             patch.object(cdp, "_verify_profile", return_value=profile), \
             patch.object(cdp, "Tab") as tab:
            tab.return_value.__enter__.return_value.eval.return_value = {"focus": False}
            done = cdp._close_window_idle(win, idle_s=0, busy=False, next_work_s=None, say=logs.append)
        return done, win, requests, removed, logs

    def test_failed_close_retains_marker_then_next_idle_can_retry(self):
        own, foreign = page("owned"), page("foreign")
        initial = [own, foreign]
        done, win, requests, removed, _ = self.run_idle([initial, initial])
        self.assertFalse(done)
        removed.assert_not_called()
        requests.get.assert_called_once_with("http://127.0.0.1:9999/json/close/owned", timeout=5)
        win.shutdown.assert_not_called()
        self.assertEqual(win.pages.call_count, 2)

        # A later ordinary idle pass still sees the marker and confirms that
        # exact target vanished; foreign blank tab remains untouched.
        done, win, requests, removed, _ = self.run_idle([initial, [foreign]])
        self.assertTrue(done)
        removed.assert_called_once_with("chrome-synthetic", "owned")
        requests.get.assert_called_once_with("http://127.0.0.1:9999/json/close/owned", timeout=5)
        win.shutdown.assert_not_called()

    def test_relist_failure_keeps_marker_even_on_http_success(self):
        own, foreign = page("owned"), page("foreign")
        done, win, requests, removed, _ = self.run_idle(
            [[own, foreign], cdp.CdpError("relist unavailable")],
            get_side_effect=[Mock(status_code=200, ok=True)])
        self.assertFalse(done)
        removed.assert_not_called()
        requests.get.assert_called_once()
        win.shutdown.assert_not_called()

    def test_malformed_initial_or_followup_page_list_never_erases_marker(self):
        own, foreign = page("owned"), page("foreign")
        for bad in ([{"url": "about:blank"}], [foreign, foreign], None):
            done, win, requests, removed, _ = self.run_idle([[own, foreign], bad])
            self.assertFalse(done)
            removed.assert_not_called()
            requests.get.assert_called_once()
            win.shutdown.assert_not_called()
        done, win, requests, removed, _ = self.run_idle([[{"url": "about:blank"}]])
        self.assertFalse(done)
        removed.assert_not_called()
        requests.get.assert_not_called()
        win.shutdown.assert_not_called()

    def test_transport_error_but_observed_disappearance_removes_only_exact_id(self):
        own, foreign = page("owned"), page("foreign")
        done, win, requests, removed, _ = self.run_idle(
            [[own, foreign], [foreign]], get_side_effect=[FakeRequestError("response lost")])
        self.assertTrue(done)
        requests.get.assert_called_once()
        removed.assert_called_once_with("chrome-synthetic", "owned")
        win.shutdown.assert_not_called()

    def test_failed_owned_close_never_falls_back_to_whole_browser_shutdown(self):
        own = page("owned")
        done, win, requests, removed, _ = self.run_idle([[own], [own]])
        self.assertFalse(done)
        removed.assert_not_called()
        requests.get.assert_called_once()
        win.shutdown.assert_not_called()

    def test_new_foreign_tab_after_close_prevents_whole_shutdown(self):
        own, foreign = page("owned"), page("new-user-tab")
        done, win, requests, removed, _ = self.run_idle([[own], [foreign]])
        self.assertTrue(done)  # only proven disappearance of previously owned tab
        removed.assert_called_once_with("chrome-synthetic", "owned")
        requests.get.assert_called_once_with("http://127.0.0.1:9999/json/close/owned", timeout=5)
        win.shutdown.assert_not_called()

    def test_final_empty_window_relist_catches_new_foreign_tab(self):
        own, foreign = page("owned"), page("later-user-tab")
        done, win, requests, removed, _ = self.run_idle([[own], [], [foreign]])
        self.assertTrue(done)
        removed.assert_called_once_with("chrome-synthetic", "owned")
        requests.get.assert_called_once()
        self.assertEqual(win.pages.call_count, 3)
        win.shutdown.assert_not_called()

    def test_busy_during_batch_stops_before_next_owned_target(self):
        one, two, foreign = page("one"), page("two"), page("foreign")
        done, win, requests, removed, _ = self.run_idle(
            [[one, two, foreign], [two, foreign]], owns=("one", "two"),
            busy_reasons=["", "", "", "выполняется новая задача"])
        self.assertTrue(done)
        requests.get.assert_called_once_with("http://127.0.0.1:9999/json/close/one", timeout=5)
        removed.assert_called_once_with("chrome-synthetic", "one")
        win.shutdown.assert_not_called()

    def test_handoff_after_list_prevents_empty_window_shutdown(self):
        own = page("owned")
        done, win, requests, removed, _ = self.run_idle(
            [[own], []], handoff_reasons=[[], [], ["форма передана пользователю"]])
        self.assertTrue(done)
        removed.assert_called_once_with("chrome-synthetic", "owned")
        requests.get.assert_called_once()
        win.shutdown.assert_not_called()

    def test_verified_empty_profile_can_still_shutdown(self):
        done, win, requests, removed, _ = self.run_idle([[], []], owns=())
        self.assertTrue(done)
        requests.get.assert_not_called()
        removed.assert_not_called()
        win.shutdown.assert_called_once()

    def test_disconnected_endpoint_does_not_remove_unconfirmed_marker(self):
        own = page("owned")
        done, win, requests, removed, logs = self.run_idle(
            [[own], cdp.CdpError("endpoint closed")], running=False)
        self.assertTrue(done)
        removed.assert_not_called()
        requests.get.assert_called_once()
        win.shutdown.assert_not_called()
        self.assertTrue(any("неподтверждённые отметки сохранены" in log for log in logs))


if __name__ == "__main__":
    unittest.main()
