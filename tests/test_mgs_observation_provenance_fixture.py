"""Synthetic tests of the dormant local MGS observation helper."""
from dataclasses import FrozenInstanceError, asdict
import unittest

from courtmon import mosgorsud as MG
from courtmon.mgs_local_observation import (
    HearingObservation, LocalMgsObservation, ObservationRejected,
    observe_confirmed_card,
)


CARD_PATH = "/rs/butyrskij/services/cases/civil/details/fixture-card-a"
URL = "https://www.mos-gorsud.ru" + CARD_PATH
UID = "77RS0003-02-2026-000001-01"
OTHER_UID = "77RS0003-02-2026-000002-01"
COURT = "Бутырский районный суд"
INSTANCE = "Первая инстанция"
STAGE = "Судебное заседание"


def page(*, uid=UID, clock="14:55", day="28.12.2026", room="502",
         court=COURT, stage=STAGE, duplicate=None, synthetic_parties=False):
    """Fabricated HTML only; no files, case records, documents or network."""
    def row(label, value):
        return f'<div class="row"><span class="left">{label}</span><span class="right">{value}</span></div>'
    uid_rows = row("Уникальный идентификатор дела", uid) if uid is not None else ""
    if duplicate is not None:
        uid_rows += row("Уникальный идентификатор дела", duplicate)
    party = row("Стороны", "<p>Истец</p>СИНТЕТИЧЕСКАЯ СТОРОНА") if synthetic_parties else ""
    return f"""<html><body><ul class="breadcrumb"><li>{court}</li></ul>
    <div class="card-sud">{row("Номер дела","02-999999/2099")}{uid_rows}{party}</div>
    <li class="tablist__tab" data-tab="h">Судебные заседания</li>
    <li class="tablist__panel" data-tab="h"><table><thead><tr>
      <th>Дата</th><th>Время</th><th>Зал</th><th>Стадия</th>
    </tr></thead><tbody><tr><td>{day}</td><td>{clock}</td><td>{room}</td><td>{stage}</td></tr></tbody></table></li>
    </body></html>"""


def one_observation(request_url, response_url, source_html, *, expected_uid=UID,
                    prior_revision=0, revision=1):
    return observe_confirmed_card(request_url, response_url, source_html,
                                  expected_uid=expected_uid,
                                  prior_revision=prior_revision, revision=revision)


class MgsObservationFixtureTests(unittest.TestCase):
    def observation(self, **kw):
        return one_observation(URL, URL, page(**kw))

    def test_uid_is_published_body_value_not_route_or_query(self):
        alias = "https://m.mos-gorsud.ru" + CARD_PATH + "?uid=" + OTHER_UID
        out = one_observation(alias, URL, page())
        self.assertIsInstance(out, LocalMgsObservation)
        self.assertEqual((out.canonical_url, out.uid, out.court, out.instance),
                         (URL, UID, COURT, INSTANCE))
        self.assertEqual(out.hearing, HearingObservation("2026-12-28", "14:55", "502"))
        self.assertNotIn("caseRef", asdict(out))

    def test_number_missing_or_ambiguous_refused(self):
        original = page()
        for html in (original.replace("Номер дела", "Иной реквизит"),
                     original.replace("02-999999/2099", ""),
                     original.replace('<div class="card-sud">',
                         '<div class="card-sud"><div class="row"><span class="left">Номер дела</span>'
                         '<span class="right">02-888888/2099</span></div>')):
            with self.subTest(html=html), self.assertRaises(ObservationRejected):
                one_observation(URL, URL, html)

    def test_existing_fetch_card_entry_point_not_changed(self):
        class FixtureSession:
            def get(self, *args, **kwargs):
                raise AssertionError("unverified get prohibited")
            def get_exact(self, url, encoding):
                if url != URL or encoding != "utf-8":
                    raise AssertionError("request was not normalized to the exact route")
                return page(clock="00:00")
        alias = "https://m.mos-gorsud.ru" + CARD_PATH + "?uid=" + OTHER_UID
        card = MG.fetch_card(FixtureSession(), alias)
        self.assertEqual((card.url, card.uid, card.events[0].time),
                         (URL, UID, "00:00"))

    def test_uid_absent_even_with_query(self):
        with self.assertRaises(ObservationRejected):
            one_observation(URL + "?uid=" + UID, URL, page(uid=None))

    def test_duplicate_uid_rows_refused(self):
        for duplicate in (UID, OTHER_UID):
            with self.subTest(duplicate=duplicate), self.assertRaises(ObservationRejected):
                self.observation(duplicate=duplicate)
        # Existing parser alone demonstrably retains only the last label.
        self.assertEqual(MG.parse_card(page(duplicate=OTHER_UID), URL).uid, OTHER_UID)

    def test_bad_uid_or_expected_mismatch(self):
        for uid in ("", "fixture-card-a", OTHER_UID):
            with self.subTest(uid=uid), self.assertRaises(ObservationRejected):
                self.observation(uid=uid)

    def test_wrong_response_route_refused(self):
        for response in (URL + "x", URL + "?fixture=1",
                         "https://m.mos-gorsud.ru" + CARD_PATH,
                         "https://evil.invalid" + CARD_PATH):
            with self.subTest(response=response), self.assertRaises(ObservationRejected):
                one_observation(URL, response, page())

    def test_unknown_clock_not_midnight(self):
        unknown = self.observation(clock="")
        midnight = self.observation(clock="00:00")
        self.assertIsNone(unknown.hearing.time)
        self.assertEqual(midnight.hearing.time, "00:00")
        self.assertNotEqual(unknown.facts_digest, midnight.facts_digest)

    def test_invalid_nonblank_clock_or_day_not_inferred(self):
        for args in ({"clock":"25:00"}, {"clock":"9:5"},
                     {"day":"31.02.2026"}, {"day":"2026-12-28"}):
            with self.subTest(args=args), self.assertRaises(ObservationRejected):
                self.observation(**args)

    def test_optional_room_only_from_same_explicit_row(self):
        self.assertEqual(self.observation(room="17").hearing.room, "17")
        for room in ("", "Произвольный текст"):
            with self.subTest(room=room):
                self.assertIsNone(self.observation(room=room).hearing.room)

    def test_parties_and_unrelated_fields_not_exported(self):
        html = page(synthetic_parties=True)
        self.assertTrue(MG.parse_card(html, URL).parties)
        out = one_observation(URL, URL, html)
        self.assertNotIn("parties", asdict(out))
        self.assertNotIn("info", asdict(out))
        self.assertNotIn("СИНТЕТИЧЕСКАЯ СТОРОНА", str(out))

    def test_revision_and_identity_change_affect_observation(self):
        first = self.observation()
        second_url = URL + "x"
        second = one_observation(second_url, second_url, page(uid=OTHER_UID),
                                 expected_uid=OTHER_UID, prior_revision=1, revision=2)
        self.assertEqual(second.revision, 2)
        self.assertNotEqual(first.facts_digest, second.facts_digest)
        for rev in (0, 1, True):
            with self.subTest(rev=rev), self.assertRaises(ObservationRejected):
                one_observation(URL, URL, page(), prior_revision=1, revision=rev)

    def test_unsupported_layout_or_missing_expected_uid(self):
        for url in (URL.replace("/rs/butyrskij/", "/rs/tverskoj/"),
                    URL.replace("/civil/", "/criminal/"),
                    URL.replace("/rs/butyrskij/", "/mgs/").replace("/civil/", "/appeal-civil/")):
            with self.subTest(url=url), self.assertRaises(ObservationRejected):
                one_observation(url, url, page())
        for uid in (None, "", "fixture-card-a"):
            with self.subTest(uid=uid), self.assertRaises(ObservationRejected):
                one_observation(URL, URL, page(), expected_uid=uid)

    def test_ambiguous_source_tab_or_multiple_hearing_rows_refused(self):
        template = page()
        row = "<tr><td>28.12.2026</td><td>00:00</td><td>501</td><td>Судебное заседание</td></tr>"
        variants = (
            template.replace('<li class="tablist__tab" data-tab="h">', 
                             '<li class="tablist__tab" data-tab="h">Иная вкладка</li><li class="tablist__tab" data-tab="h">'),
            template.replace('data-tab="h"', 'data-tab=""'),
            template.replace("</tbody>", row + "</tbody>"),
            template.replace("</table>", "</table><table></table>"),
        )
        for html in variants:
            with self.subTest(html=html), self.assertRaises(ObservationRejected):
                one_observation(URL, URL, html)

    def test_result_immutable_and_raw_html_excluded(self):
        out = self.observation()
        with self.assertRaises(FrozenInstanceError):
            out.uid = OTHER_UID
        with self.assertRaises(FrozenInstanceError):
            out.hearing.time = "00:00"
        for field in ("caseRef", "raw_html", "notes", "parties"):
            self.assertNotIn(field, asdict(out))
        for html in ("", None, "x" * 2_000_001):
            with self.subTest(length=len(html) if html else None), self.assertRaises(ObservationRejected):
                one_observation(URL, URL, html)

    def test_court_and_hearing_source_mismatch_refused(self):
        for args in ({"court":"Другой суд"}, {"stage":"Материалы дела"}):
            with self.subTest(args=args), self.assertRaises(ObservationRejected):
                self.observation(**args)


if __name__ == "__main__":
    unittest.main()
