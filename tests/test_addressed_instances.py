"""Offline regression for complete UID/addressed searches and explicit timeout reporting."""
from collections import Counter
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from courtmon import chains, kartoteki as K, monitor, mosgorsud as MG, sudrf
from courtmon.batch import case_key

UID = "77RS9999-02-2026-000001-01"
WRONG_UID = "77RS9999-02-2026-000002-02"
COURT = dict(id=7, name="Synthetic cassation", level="cassation", platform="sudrf",
             url="https://test.sudrf.ru", enabled=1, region="Москва", vnkod="")
KART = dict(fields=["case__judicial_uidss"], delo_id="1")
FI_NUMBER = "2-999/2026"
FI_COURT = "Тестовый районный суд"


def url(n, host="test.sudrf.ru"):
    return f"https://{host}/modules.php?name=sud_delo&name_op=case&case_id={n}"


def case(uid=UID, link=""):
    return dict(id=1, uid=uid, url=link, instance="Апелляционная инстанция",
                category="Гражданское дело", court_name="Тестовый районный суд", court_level="regional",
                court_id=1, number="synthetic", fi_court=FI_COURT, fi_number=FI_NUMBER, client="")


def card(n, uid=UID, lower_number=FI_NUMBER):
    return SimpleNamespace(uid=uid, number=f"synthetic-{n}", court_name=COURT["name"],
                           lower=lambda field: lower_number if field == "Номер дела в первой инстанции" else FI_COURT,
                           links=[])


class DB:
    def __init__(self, base, courts=(COURT,)):
        self.base, self._courts = base, courts

    def cases(self):
        return [self.base]

    def courts(self):
        return self._courts

    def get_setting(self, key, default=""):
        return default

    def mos_court(self, link, name):
        return dict(id=99, name=name, level="district")


class Session:
    browser_port = 123

    def __init__(self, graph):
        self.graph = graph
        self.calls = Counter()

    def get(self, link):
        self.calls[link] += 1
        result = self.graph[link]
        if isinstance(result, Exception):
            raise result
        return result


class AddressedSearchTest(unittest.TestCase):
    def run_search(self, base, session, courts=(COURT,)):
        with patch.object(chains, "members", return_value=([base], None)), patch.object(K, "for_case", return_value=KART):
            found, notes = monitor.find_all_instances(session, DB(base, courts), base)
        return [c.number for _, _, c in found], notes

    def test_uid_v4_all_rows_and_buildings_keep_partial_matches(self):
        first, second, third = [sudrf.v4_uid_url(COURT["url"], UID, str(n)) for n in (1, 2, 3)]
        rows = [SimpleNamespace(url=url(n)) for n in range(10)]
        session = Session({first: rows, second: sudrf.SudrfError("building unavailable"),
                           third: [rows[9], SimpleNamespace(url=url(10)), SimpleNamespace(url=url(11, "evil.invalid")),
                                   SimpleNamespace(url=url(12, "test--sudrf.ru"))]})
        fetched = Counter()

        def fetch(_session, link):
            fetched[link] += 1
            if link == rows[7].url:
                raise sudrf.SudrfError("card unavailable")
            if link == rows[9].url:
                return card(9)
            if link == url(10):
                return card(10)
            return card(-1, WRONG_UID)

        with patch.object(monitor, "v4_servers", return_value=["1", "2", "3"]), patch.object(sudrf, "parse_search", side_effect=lambda html, _url: html), patch.object(sudrf, "fetch_card", side_effect=fetch):
            found, notes = self.run_search(case(), session)
        self.assertEqual(found, ["synthetic-9", "synthetic-10"])
        self.assertEqual(len(notes), 4)
        self.assertEqual(fetched[rows[9].url], 1)
        self.assertEqual(sum(fetched.values()), 11)
        self.assertNotIn(url(11, "evil.invalid"), fetched)
        self.assertNotIn(url(12, "test--sudrf.ru"), fetched)
        self.assertEqual(session.calls[third], 1)

    def test_lower_number_search_does_not_cut_off_eighth_result(self):
        rows = [SimpleNamespace(url=url(n)) for n in range(11)]
        graph = {"form": "fixture", "results": rows, **{r.url: r.url for r in rows}}
        graph[rows[2].url] = sudrf.SudrfError("fixture unavailable")
        session = Session(graph)
        def parse_card(link, _url):
            n = next(i for i, row in enumerate(rows) if row.url == link)
            return card(n, lower_number=FI_NUMBER if n in (8, 10) else "2-101/2026")
        with patch.object(monitor, "v4_servers", return_value=[]), patch.object(sudrf, "search_form_url", return_value="form"), patch.object(sudrf, "extract_captcha", return_value=(None, None)), patch.object(sudrf, "complete_kartoteka", return_value=KART), patch.object(sudrf, "search_url", return_value="results"), patch.object(sudrf, "parse_search", side_effect=lambda html, _url: html), patch.object(sudrf, "parse_card", side_effect=parse_card):
            found, notes = self.run_search(case(uid=""), session)
        self.assertEqual(found, ["synthetic-8", "synthetic-10"])
        self.assertTrue(any("fixture unavailable" in note for note in notes))
        self.assertEqual(session.calls[rows[10].url], 1)

    def test_time_budget_preserves_moscow_result_and_next_court(self):
        first = "https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/synthetic-0"
        child = "https://www.mos-gorsud.ru/rs/test/services/cases/civil/details/synthetic-1"
        not_checked = child + "-later"
        initial = card(0); initial.links = [("lower", child), ("next", not_checked)]
        clock = [0.0]
        calls = []
        def fetch_mos(_session, link, _port):
            calls.append(link)
            if link == first:
                return initial
            if link == child:
                clock[0] = monitor.INSTANCE_SEARCH_TIME_BUDGET + 1
                return card(1)
            raise AssertionError("deadline should prevent starting another request")
        # A distinct subsequent court still receives its full address-check budget.
        with patch.object(monitor.time, "monotonic", side_effect=lambda: clock[0]), patch.object(MG, "fetch_card", side_effect=fetch_mos), patch.object(monitor, "uid_candidates", return_value=[(url(9), card(9))]) as next_court:
            found, notes = self.run_search(case(link=first), Session({}))
        self.assertEqual(found, ["synthetic-1", "synthetic-9"])
        self.assertEqual(calls, [first, child])
        self.assertTrue(any(monitor.INSTANCE_SEARCH_TIMEOUT_NOTE in note for note in notes))
        next_court.assert_called_once()


if __name__ == "__main__":
    unittest.main()

