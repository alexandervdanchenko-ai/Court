import re
import unittest
from itertools import product

from console_preview import (BINDING, NOW, SAMPLE, InfraReadPrincipal, ReadGrant,
                             create_fixture, demo)
from update_capacity import estimate

PATH = "/fixture/capacity"
DEFAULT = "users=10000&hours=24&reserve=30"


class CapacityUI(unittest.TestCase):
    def test_default_read_only(self):
        c = demo().test_client()
        page = c.get(PATH)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.text, c.get(PATH + "?" + DEFAULT).text)
        self.assertEqual(page.headers["Cache-Control"], "no-store")
        self.assertNotIn("Set-Cookie", page.headers)
        for hidden in ("<script", "csrf", SAMPLE["title"], "Платежи", "Процессор"):
            self.assertNotIn(hidden, page.text)
        for marker in ("Расчёт, реальных метрик нет", "100 Мбит/с", "70 Мбит/с",
                       "Превышение бюджета", "В пределах бюджета"):
            self.assertIn(marker, page.text)

    def test_build_provenance(self):
        page = demo().test_client().get(PATH)
        self.assertIn("разные сборки", page.text)
        cards = re.findall("<article>(.*?)</article>", page.text, re.S)
        self.assertEqual(len(cards), 2)
        for card, expected, other in ((cards[0], "ZIP · 71 201 571 Б", "b65217"),
                                      (cards[1], "EXE · 120 086 875 Б", "b65218")):
            self.assertIn(expected, card)
            self.assertNotIn(other, card)
        self.assertIn("Синтетическая сборка b65218", cards[0])
        self.assertIn("Публичная сборка b65217", cards[1])

    def test_all_choices(self):
        c = demo().test_client()
        for users, hours, reserve in product((5, 10, 100, 1000, 10000), (24, 168), (20, 30, 40)):
            with self.subTest(users=users, hours=hours, reserve=reserve):
                response = c.get(PATH, query_string=dict(users=users, hours=hours, reserve=reserve))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(re.findall(r'value="(\d+)" selected', response.text),
                                 list(map(str, (users, hours, reserve))))
                cards = re.findall("<article>(.*?)</article>", response.text, re.S)
                self.assertEqual(len(cards), 2)
                for card, package, size in zip(cards, ("ZIP", "EXE"), (71201571, 120086875)):
                    model = estimate(package=package, size_bytes=size, users=users,
                                     reserve_pct=reserve, releases_per_month=1)
                    window = model.day if hours == 24 else model.week
                    for marker in (package, f"{model.release_bytes:,}".replace(",", " ") + " Б",
                                   f"{window.required_bps_ceil / 1_000_000:.4f}".replace(".", ","),
                                   "В пределах бюджета" if window.fits_average else "Превышение бюджета"):
                        self.assertIn(marker, card)

    def test_strict_get(self):
        c = demo().test_client()
        for query in ("hours=24", DEFAULT + "&users=10000", DEFAULT + "&action=save",
                      DEFAULT.replace("10000", "05"), DEFAULT.replace("24", "48"),
                      DEFAULT.replace("30", "30.0"), DEFAULT + "0" * 200):
            self.assertEqual(c.get(PATH + "?" + query).status_code, 400)
        self.assertEqual(c.get("/fixture/?" + DEFAULT).status_code, 404)
        self.assertEqual(c.post(PATH).status_code, 405)

    def test_infra_only_and_expiry(self):
        principal = InfraReadPrincipal("infrastructure", "read", True)
        for domain, infra in (("website", principal), ("product", principal),
                              ("infrastructure", None),
                              ("infrastructure", InfraReadPrincipal("infrastructure", "read", False))):
            c = create_fixture(owner=True, infra=infra,
                               grants=(ReadGrant(domain, BINDING, True, NOW + 1),)).test_client()
            self.assertNotIn(PATH, c.get("/fixture/").text)
            self.assertEqual(c.get(PATH).status_code, 404)
        now = NOW
        c = create_fixture(infra=principal, clock=lambda: now,
                           grants=(ReadGrant("infrastructure", BINDING, True, NOW + 1),)).test_client()
        self.assertIn(PATH, c.get("/fixture/").text)
        self.assertEqual(c.get(PATH).status_code, 200)
        now += 1
        self.assertEqual(c.get(PATH).status_code, 404)

    def assert_capacity_hidden(self, client):
        page = client.get("/fixture/")
        self.assertEqual(page.status_code, 200)
        self.assertIn('id="product"', page.text)
        self.assertIn('id="website"', page.text)
        self.assertNotIn('id="infrastructure"', page.text)
        self.assertNotIn(PATH, page.text)
        for url in (PATH, PATH + "?" + DEFAULT):
            self.assertEqual(client.get(url).status_code, 404)

    def test_mixed_infra_expiry_preserves_editor(self):
        now = NOW
        grants = (ReadGrant("product", BINDING, True, NOW + 100),
                  ReadGrant("website", BINDING, True, NOW + 100),
                  ReadGrant("infrastructure", BINDING, True, NOW + 1))
        c = create_fixture(owner=True, grants=grants, clock=lambda: now,
                           infra=InfraReadPrincipal("infrastructure", "read", True)).test_client()
        page = c.get("/fixture/")
        self.assertEqual(page.status_code, 200)
        self.assertIn('href="' + PATH + '"', page.text)
        token = re.search(r'name="csrf" value="([a-f0-9]{64})"', page.text)[1]
        for url in (PATH, PATH + "?" + DEFAULT):
            self.assertEqual(c.get(url).status_code, 200)
        now = NOW + 1
        self.assert_capacity_hidden(c)
        preview = c.post("/fixture/", data=dict(SAMPLE, csrf=token, action="preview"))
        self.assertEqual(preview.status_code, 200)
        self.assertIn("<code>", preview.text)
        self.assertIn(SAMPLE["title"], preview.text)
        self.assertNotIn(PATH, preview.text)

    def test_mixed_invalid_infra_preserves_other_domains(self):
        valid = InfraReadPrincipal("infrastructure", "read", True)
        for principal, binding, mfa in (
            (InfraReadPrincipal("product", "read", True), BINDING, True),
            (InfraReadPrincipal("infrastructure", "write", True), BINDING, True),
            (InfraReadPrincipal("infrastructure", "read", False), BINDING, True),
            (valid, "other", True),
            (valid, BINDING, False),
        ):
            with self.subTest(principal=principal, binding=binding, mfa=mfa):
                grants = (ReadGrant("product", BINDING, True, NOW + 100),
                          ReadGrant("website", BINDING, True, NOW + 100),
                          ReadGrant("infrastructure", binding, mfa, NOW + 1))
                c = create_fixture(owner=True, grants=grants, infra=principal).test_client()
                self.assert_capacity_hidden(c)

    def test_draft_preview_unchanged(self):
        c = demo().test_client()
        page = c.get("/fixture/")
        token = re.search(r'name="csrf" value="([a-f0-9]{64})"', page.text)[1]
        self.assertEqual(c.get(PATH).status_code, 200)
        preview = c.post("/fixture/", data=dict(SAMPLE, csrf=token, action="preview"))
        self.assertEqual(preview.status_code, 200)
        self.assertIn("<code>", preview.text)
