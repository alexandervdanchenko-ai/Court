"""Synthetic, local-only MGS source-observation contract.

This is deliberately kept in tests, not in the monitor or any remote
projection. The fixture accepts one successful, explicitly pinned HTML read
from a single known card layout. It cannot grant a caseRef or remote consent.
"""
from datetime import datetime
import hashlib
import json
import re
import unittest

from courtmon import mosgorsud as MG, hearing_slots as HS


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
    """Proof fixture for a single source layout; not a production validator.

    The caller simulates an already completed exact, successful local read.
    The revision is a local fixture sequence, not a server token or consent.
    """
    canonical = MG.canonical_card_url(request_url)
    if not canonical or response_url != canonical:
        raise ValueError("unconfirmed response route")
    if MG.court_path(canonical) != "/rs/butyrskij" or MG.section_of(canonical) != "civil":
        raise ValueError("fixture does not admit this source layout")
    if type(revision) is not int or type(prior_revision) is not int or not 0 <= prior_revision < revision:
        raise ValueError("observation revision must increase")

    # The existing parse_card stores info in a dict and overwrites duplicate
    # labels. Inspect the same raw synthetic response before trusting card.uid.
    soup = MG.BeautifulSoup(source_html, "lxml")
    boxes = soup.select(".card-sud")
    if len(boxes) != 1:
        raise ValueError("ambiguous card")
    values, number_values = [], []
    for row in boxes[0].select(".row"):
        left = row.select_one(".left")
        right = row.select_one(".right")
        label = MG._t(left)
        if label == "Уникальный идентификатор дела":
            values.append(MG._t(right))
        elif label == "Номер дела":
            number_values.append(MG._t(right))
    if (len(values) != 1 or not MG.UID_RE.fullmatch(values[0])
            or values[0] != expected_uid):
        raise ValueError("published UID is absent, ambiguous or mismatched")
    if len(number_values) != 1 or not number_values[0]:
        raise ValueError("fixture number is absent or ambiguous")

    # Only the explicit hearing table in this one fixture layout is admitted.
    # A generic merged Event stream cannot itself prove the source table.
    tab_ids = [li.get("data-tab") for li in soup.select("li.tablist__tab")
               if MG._t(li).upper() == "СУДЕБНЫЕ ЗАСЕДАНИЯ"]
    panels = [p for p in soup.select("li.tablist__panel")
              if len(tab_ids) == 1 and p.get("data-tab") == tab_ids[0]]
    tables = panels[0].find_all("table") if len(panels) == 1 else []
    if len(tables) != 1:
        raise ValueError("no unambiguous hearing table")
    headers, rows = MG._rows(tables[0])
    if headers != ["дата", "время", "зал", "стадия"] or len(rows) != 1:
        raise ValueError("fixture hearing shape changed")
    cells, _tr = rows[0]
    if len(cells) != 4 or cells[3] != STAGE:
        raise ValueError("no explicit single hearing")
    day, clock, hall, _ = cells
    try:
        if not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", day, flags=re.ASCII):
            raise ValueError()
        datetime.strptime(day, "%d.%m.%Y")
        if clock:
            if not re.fullmatch(r"\d{2}:\d{2}", clock, flags=re.ASCII):
                raise ValueError()
            datetime.strptime(clock, "%H:%M")
    except ValueError:
        raise ValueError("invalid hearing date or nonblank time") from None

    # Execute the existing unmodified parser on precisely the same HTML.
    card = MG.parse_card(source_html, canonical)
    place = f"зал {hall}" if hall else ""
    if (card.url != canonical or card.uid != values[0] or card.number != number_values[0]
            or card.court_name != COURT
            or card.instance != INSTANCE or card.empty_tabs or len(card.events) != 1
            or (card.events[0].name, card.events[0].date, card.events[0].time,
                card.events[0].place) != (STAGE, day, clock, place)):
        raise ValueError("source facts not corroborated by the parser")
    slot = HS.event_slot(day, clock)
    if not slot:
        raise ValueError("invalid hearing slot")

    hearing = {"date": slot[:10], "time": clock or None}
    # A conservative presentation subset: do not copy arbitrary free text.
    if re.fullmatch(r"[0-9]{1,6}", hall):
        hearing["room"] = hall
    facts = {"canonical_url": canonical, "uid": card.uid, "number": card.number,
             "court": card.court_name, "instance": card.instance, "hearing": hearing}
    # Fresh sequence and a digest over admitted facts, not private/raw HTML.
    digest = hashlib.sha256(json.dumps(facts, ensure_ascii=False, sort_keys=True,
                                      separators=(",", ":")).encode("utf-8")).hexdigest()
    return {**facts, "revision": revision, "facts_digest": digest}


class MgsObservationFixtureTests(unittest.TestCase):
    def observation(self, **kw):
        return one_observation(URL, URL, page(**kw))

    def test_uid_is_published_body_value_not_route_or_query(self):
        alias = "https://m.mos-gorsud.ru" + CARD_PATH + "?uid=" + OTHER_UID
        out = one_observation(alias, URL, page())
        self.assertEqual((out["canonical_url"], out["uid"], out["court"], out["instance"]),
                         (URL, UID, COURT, INSTANCE))
        self.assertEqual(out["hearing"], {"date":"2026-12-28","time":"14:55","room":"502"})
        self.assertNotIn("caseRef", out)

    def test_number_missing_or_ambiguous_refused(self):
        original = page()
        for html in (original.replace("Номер дела", "Иной реквизит"),
                     original.replace("02-999999/2099", ""),
                     original.replace('<div class="card-sud">',
                         '<div class="card-sud"><div class="row"><span class="left">Номер дела</span>'
                         '<span class="right">02-888888/2099</span></div>')):
            with self.subTest(html=html), self.assertRaises(ValueError):
                one_observation(URL, URL, html)

    def test_uid_absent_even_with_query(self):
        with self.assertRaises(ValueError):
            one_observation(URL + "?uid=" + UID, URL, page(uid=None))

    def test_duplicate_uid_rows_refused(self):
        for duplicate in (UID, OTHER_UID):
            with self.subTest(duplicate=duplicate), self.assertRaises(ValueError):
                self.observation(duplicate=duplicate)
        # Existing parser alone demonstrably retains only the last label.
        self.assertEqual(MG.parse_card(page(duplicate=OTHER_UID), URL).uid, OTHER_UID)

    def test_bad_uid_or_expected_mismatch(self):
        for uid in ("", "fixture-card-a", OTHER_UID):
            with self.subTest(uid=uid), self.assertRaises(ValueError):
                self.observation(uid=uid)

    def test_wrong_response_route_refused(self):
        for response in (URL + "x", URL + "?fixture=1",
                         "https://m.mos-gorsud.ru" + CARD_PATH,
                         "https://evil.invalid" + CARD_PATH):
            with self.subTest(response=response), self.assertRaises(ValueError):
                one_observation(URL, response, page())

    def test_unknown_clock_not_midnight(self):
        unknown = self.observation(clock="")
        midnight = self.observation(clock="00:00")
        self.assertIsNone(unknown["hearing"]["time"])
        self.assertEqual(midnight["hearing"]["time"], "00:00")
        self.assertNotEqual(unknown["facts_digest"], midnight["facts_digest"])

    def test_invalid_nonblank_clock_or_day_not_inferred(self):
        for args in ({"clock":"25:00"}, {"clock":"9:5"},
                     {"day":"31.02.2026"}, {"day":"2026-12-28"}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.observation(**args)

    def test_optional_room_only_from_same_explicit_row(self):
        self.assertEqual(self.observation(room="17")["hearing"]["room"], "17")
        for room in ("", "Произвольный текст"):
            with self.subTest(room=room):
                self.assertNotIn("room", self.observation(room=room)["hearing"])

    def test_parties_and_unrelated_fields_not_exported(self):
        html = page(synthetic_parties=True)
        self.assertTrue(MG.parse_card(html, URL).parties)
        out = one_observation(URL, URL, html)
        self.assertNotIn("parties", out)
        self.assertNotIn("info", out)
        self.assertNotIn("СИНТЕТИЧЕСКАЯ СТОРОНА", str(out))

    def test_revision_and_identity_change_affect_observation(self):
        first = self.observation()
        second_url = URL + "x"
        second = one_observation(second_url, second_url, page(uid=OTHER_UID),
                                 expected_uid=OTHER_UID, prior_revision=1, revision=2)
        self.assertEqual(second["revision"], 2)
        self.assertNotEqual(first["facts_digest"], second["facts_digest"])
        for rev in (0, 1, True):
            with self.subTest(rev=rev), self.assertRaises(ValueError):
                one_observation(URL, URL, page(), prior_revision=1, revision=rev)

    def test_court_and_hearing_source_mismatch_refused(self):
        for args in ({"court":"Другой суд"}, {"stage":"Материалы дела"}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.observation(**args)


if __name__ == "__main__":
    unittest.main()
