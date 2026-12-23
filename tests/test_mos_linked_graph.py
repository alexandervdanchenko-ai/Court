"""Offline regression for cross-instance links; no court/network access."""
from collections import Counter
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from courtmon import chains, monitor, mosgorsud as MG, sudrf
from courtmon.batch import case_key


UID = "77RS9999-02-2026-000001-01"
OTHER_UID = "77RS9999-02-2026-000002-02"


def url(n, host="www.mos-gorsud.ru"):
    return f"https://{host}/mgs/services/cases/appeal-civil/details/synthetic-{n}"


def row(link):
    return dict(id=1, uid=UID, url=link, instance="Апелляционная инстанция",
                category="Гражданское дело", court_name="Мосгорсуд", court_level="regional",
                court_id=1, number="synthetic-0", fi_court="", fi_number="", client="")


def card(n, links=(), uid=UID):
    return SimpleNamespace(uid=uid, number=f"synthetic-{n}", court_name="Мосгорсуд",
                           links=[("Связанное дело", link) for link in links])


class FakeDB:
    def __init__(self, seeds):
        self.seeds = seeds

    def cases(self):
        return self.seeds

    def courts(self):
        return []

    def get_setting(self, key, default=""):
        return default

    def mos_court(self, link, name):
        return dict(id=1, name=name, level="regional")


class RelatedMoscowTest(unittest.TestCase):
    def search(self, seeds, graph):
        calls = Counter()

        def fetch(_session, link, _port):
            key = case_key(link)
            calls[key] += 1
            result = graph[key]
            if isinstance(result, Exception):
                raise result
            return result

        with patch.object(chains, "members", return_value=(seeds, None)), patch.object(MG, "fetch_card", side_effect=fetch):
            found, notes = monitor.find_all_instances(SimpleNamespace(browser_port=123), FakeDB(seeds), seeds[0])
        return [c.number for _, _, c in found], notes, calls

    def test_partial_failure_is_not_empty_and_later_cards_survive(self):
        graph = {
            case_key(url(0)): card(0, [url(1), url(2)]),
            case_key(url(1)): sudrf.SudrfError("fixture unavailable"),
            case_key(url(2)): card(2, [url(3)]),
            case_key(url(3)): card(3),
        }
        found, notes, calls = self.search([row(url(0))], graph)
        self.assertEqual(found, ["synthetic-2", "synthetic-3"])
        self.assertTrue(any("fixture unavailable" in note for note in notes))
        self.assertEqual(sum(calls.values()), 4)
        self.assertTrue(all(n == 1 for n in calls.values()))

    def test_long_chain_cycle_and_duplicate_aliases(self):
        graph = {}
        for n in range(10):
            links = [url(n + 1), url(n + 1, "mos-gorsud.ru") + "?source=alias"] if n < 9 else [url(0)]
            graph[case_key(url(n))] = card(n, links)
        seeds = [row(url(0)), row(url(0, "mos-gorsud.ru") + "?source=seed")]
        found, notes, calls = self.search(seeds, graph)
        self.assertEqual(found, [f"synthetic-{n}" for n in range(1, 10)])
        self.assertEqual(notes, [])
        self.assertEqual(sum(calls.values()), 10)
        self.assertTrue(all(n == 1 for n in calls.values()))

    def test_external_link_and_conflicting_uid_not_followed(self):
        external = url(8, "mos-gorsud.ru.invalid")
        noncard = "https://www.mos-gorsud.ru/lk?return=/services/cases/civil/details/example"
        graph = {case_key(url(0)): card(0, [external, noncard, url(1), url(2)]),
                 case_key(url(1)): card(1, [url(9)], uid=OTHER_UID),
                 case_key(url(2)): card(2, uid="")}
        found, notes, calls = self.search([row(url(0))], graph)
        self.assertEqual(found, ["synthetic-2"])
        self.assertEqual(len(notes), 3)
        self.assertEqual(sum(calls.values()), 3)
        self.assertNotIn(case_key(external), calls)
        self.assertNotIn(case_key(noncard), calls)
        self.assertNotIn(case_key(url(9)), calls)


if __name__ == "__main__":
    unittest.main()

