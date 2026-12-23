"""Offline regression for bounded browser protocol event queues.

Synthetic websocket and bridge responses only: no ports, browser processes or
real court requests. The backlog limit is shared by the Chrome and Ego paths.
"""
import json
import unittest
from unittest.mock import Mock, patch

from courtmon import cdp, ego


LIMIT = 2000


def event(n, method="Network.dataReceived"):
    return {"method": method, "params": {"n": n}}


def numbers(tab):
    return [ev["params"]["n"] for ev in tab.events]


class FakeWebsocket:
    def __init__(self, messages):
        self.messages = iter(messages)
        self.sent = []

    def settimeout(self, _timeout):
        pass

    def send(self, message):
        self.sent.append(json.loads(message))

    def recv(self):
        return json.dumps(next(self.messages))


def fake_chrome(messages):
    tab = cdp.Tab.__new__(cdp.Tab)
    tab.ws = FakeWebsocket(messages)
    tab._id = 0
    tab._key = None
    tab.events = []
    return tab


class BrowserEventBacklogTests(unittest.TestCase):
    def test_chrome_call_long_event_backlog_bounded_and_ordered(self):
        messages = [event(i) for i in range(6000)] + [{"id": 1, "result": {"ready": True}}]
        messages += [event(i) for i in range(6000, 9000)] + [{"id": 2, "result": {"next": True}}]
        tab = fake_chrome(messages)
        self.assertEqual(tab.call("Runtime.evaluate"), {"ready": True})
        self.assertEqual(numbers(tab), list(range(4000, 6000)))
        self.assertEqual(tab.call("Runtime.evaluate"), {"next": True})
        self.assertEqual(numbers(tab), list(range(7000, 9000)))
        self.assertEqual([msg["id"] for msg in tab.ws.sent], [1, 2])

    def test_chrome_waiter_sees_match_and_queues_only_recent_nonmatches(self):
        target = event(7000, "Page.fileChooserOpened")
        tab = fake_chrome([event(i) for i in range(6000)] + [target])
        self.assertEqual(tab.wait_event("Page.fileChooserOpened", timeout=5), target)
        self.assertEqual(numbers(tab), list(range(4000, 6000)))
        self.assertEqual(tab.wait_for(lambda ev: ev["params"]["n"] == 4500), event(4500))
        self.assertEqual(len(tab.events), LIMIT - 1)
        tab.events.clear()  # gas.py clears the ordinary list before network wait
        self.assertEqual(tab.events, [])

    def test_ego_huge_batch_never_retained_beyond_limit(self):
        bridge = Mock()
        tab = ego.EgoTab(bridge, "synthetic-owned-tab")
        tab.events = [event(-1)]
        bridge.rpc.return_value = [event(i) for i in range(70_000)]
        tab._drain()
        self.assertEqual(len(tab.events), LIMIT)
        self.assertEqual(numbers(tab), list(range(68_000, 70_000)))
        bridge.rpc.assert_called_once_with("events", timeout=20, label="synthetic-owned-tab")

    def test_ego_waiter_consumes_early_match_before_tail_eviction(self):
        bridge = Mock()
        target = event(-1, "Network.requestWillBeSent")
        bridge.rpc.return_value = [target] + [event(i) for i in range(12_000)]
        tab = ego.EgoTab(bridge, "synthetic-owned-tab")
        self.assertEqual(tab.wait_event("Network.requestWillBeSent", timeout=0), target)
        self.assertEqual(numbers(tab), list(range(10_000, 12_000)))

    def test_ego_waiter_consumes_late_match_and_keeps_exact_nonmatch_tail(self):
        bridge = Mock()
        target = event(6000, "Network.loadingFinished")
        bridge.rpc.return_value = [event(i) for i in range(6000)] + [target]
        tab = ego.EgoTab(bridge, "synthetic-owned-tab")
        self.assertEqual(tab.wait_event("Network.loadingFinished", timeout=0), target)
        self.assertEqual(numbers(tab), list(range(4000, 6000)))

    def test_ego_existing_match_precedes_incoming_rpc(self):
        bridge = Mock()
        target = event(1, "Page.fileChooserOpened")
        bridge.rpc.side_effect = AssertionError("existing queued match must not drain")
        tab = ego.EgoTab(bridge, "synthetic-owned-tab")
        tab.events = [event(0), target, event(2)]
        self.assertEqual(tab.wait_event("Page.fileChooserOpened", timeout=0), target)
        self.assertEqual(numbers(tab), [0, 2])
        bridge.rpc.assert_not_called()

    def test_ego_malformed_payload_or_non_event_not_queued(self):
        bridge = Mock()
        tab = ego.EgoTab(bridge, "synthetic-owned-tab")
        bridge.rpc.return_value = {"id": 1}
        tab._drain()
        self.assertEqual(tab.events, [])
        bridge.rpc.return_value = [None, {"id": 1}, "garbage", event(3)]
        tab._drain()
        self.assertEqual(tab.events, [event(3)])

    def test_no_real_connection_or_process(self):
        trap = Mock()
        trap.get.side_effect = AssertionError("network")
        with patch.object(cdp, "requests", trap), patch.object(ego, "requests", trap), \
             patch.object(ego.subprocess, "Popen", side_effect=AssertionError("browser process")):
            tab = fake_chrome([event(1), {"id": 1, "result": {"ok": 1}}])
            self.assertEqual(tab.call("Runtime.evaluate"), {"ok": 1})
            bridge = Mock()
            bridge.rpc.return_value = [event(2)]
            bt = ego.EgoTab(bridge, "synthetic-owned-tab")
            bt._drain()
            self.assertEqual(numbers(bt), [2])


if __name__ == "__main__":
    unittest.main()
