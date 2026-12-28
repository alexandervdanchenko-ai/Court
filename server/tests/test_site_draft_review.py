"""Synthetic SQLite and in-memory assets only. Run with unittest."""
from dataclasses import replace
import hashlib
import json
import sqlite3
import unittest
from unittest.mock import patch

from admincenter import site_content as site
import site_draft_registry as reg
from site_draft_review import export_review

READ = reg.WebsiteGrant("a"*64, "website", "read", True, 90, 200)
WRITE = replace(READ, scope="write")
IMAGE = site.ApprovedAsset("image", "image", "1"*64, 200)
EXE = site.ApprovedAsset("installer", "windows-installer", "2"*64, 300)
OTHER = site.ApprovedAsset("other", "image", "3"*64, 400)
CAT = reg.Catalog((IMAGE, EXE, OTHER), "4"*64)


class Fixture:
    current = CAT

    def catalog(self):
        return self.current

    def live_snapshot(self):
        raise AssertionError("unexpected live read")


def draft(title="Календарь"):
    return dict(texts=dict(title=title, workflow="Отметьте заседание"),
                screens=dict(registry="image"), windows_download="installer",
                news=[dict(id=k, title=k, date="2026-01-01", body="Текст") for k in ("one","two")])


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        reg.initialize(self.db)
        self.source = Fixture()
        self.store = reg.Registry(self.db, clock=lambda: 100, adapter=self.source)

    def save(self, obj):
        cat = self.source.catalog()
        rev = site.preview(obj, cat.approved, cat.billing_revision)["revision"]
        n = len(self.store.history(READ, limit=32))
        return self.store.save(WRITE, request_id=f"{n:032x}", expected_generation=n,
                               draft=obj, previewed_revision=rev)

    def test_first_exact_immutable_export(self):
        receipt = self.save(draft("И\u0306од"))
        writes = self.db.total_changes
        with patch.object(site, "change_request", side_effect=AssertionError):
            raw = export_review(self.store, READ, receipt)
            self.assertEqual(raw, export_review(self.store, READ, receipt))
        self.assertEqual(writes, self.db.total_changes)
        doc = json.loads(raw)
        self.assertIsNone(doc["previous"])
        self.assertEqual(doc["content"]["texts"]["title"], "Йод")
        self.assertEqual(doc["selected"]["generation"], 1)
        self.assertEqual(doc["selected"]["revision"], receipt.revision)
        self.assertEqual(hashlib.sha256(reg._encode(doc["content"])).hexdigest(), receipt.revision)
        self.assertEqual(doc["content"]["screens"]["registry"]["sha256"], IMAGE.digest)
        self.assertEqual(doc["content"]["windows_download"]["bytes"], EXE.size)
        self.assertNotIn(b"other", raw)
        self.assertNotIn(READ.operator_binding.encode(), raw)
        self.assertNotIn(receipt.receipt_id.encode(), raw)

    def test_complete_diff(self):
        old = self.save(draft())
        new = draft("Заседания")
        del new["texts"]["workflow"]
        new["texts"]["tools"] = "Реестр"
        new["screens"]["registry"] = "other"
        new["windows_download"] = None
        new["news"].reverse()
        new["news"][0]["body"] = "Новость"
        self.source.current = replace(CAT, billing_revision="5"*64, approved=(OTHER,))
        current = self.save(new)
        doc = json.loads(export_review(self.store, READ, current))
        self.assertEqual(doc["previous"], dict(generation=1, revision=old.revision))
        changes = {tuple(row["path"]):row for row in doc["changes"]}
        self.assertEqual(set(changes), {("texts","title"),("texts","workflow"),("texts","tools"),
            ("screens","registry"),("windows_download",),("news","two"),("news_order",),
            ("billing_revision",)})
        self.assertEqual(changes["screens","registry"]["before"]["id"], "image")
        self.assertEqual(changes["screens","registry"]["after"]["id"], "other")
        self.assertIsNone(changes["windows_download",]["after"])
        self.assertEqual(changes["news_order",]["after"],["two","one"])

    def test_equal_content_still_pins_generation(self):
        first = self.save(draft())
        second = self.save(draft())
        self.assertEqual(first.revision, second.revision)
        for wrong in (first,replace(second, generation=True),replace(second, revision="0"*64),
                      replace(second, receipt_id="1"*64)):
            with self.assertRaises(ValueError):
                export_review(self.store, READ, wrong)
        self.assertEqual(json.loads(export_review(self.store, READ, second))["changes"], [])

    def test_required_descriptors_must_match(self):
        r = self.save(draft())
        for assets in ((IMAGE,), (EXE,), (replace(IMAGE, digest="8"*64), EXE),
                       (IMAGE, replace(EXE, size=9)), (IMAGE, replace(EXE, kind="image"))):
            self.source.current = reg.Catalog(assets, CAT.billing_revision)
            with self.assertRaises(ValueError):
                export_review(self.store, READ, r)
        self.source.current = replace(CAT, billing_revision="9"*64)
        with self.assertRaises(ValueError):
            export_review(self.store, READ, r)

    def test_optional_assets_not_invented(self):
        r = self.save(dict(texts={}, news=[], screens={}, windows_download=None))
        self.source.current = replace(CAT, approved=())
        self.assertIsNone(json.loads(export_review(self.store, READ, r))["content"]["windows_download"])

    def test_scope_and_operator(self):
        r = self.save(draft())
        for bad in (WRITE, replace(READ, scope="request"), replace(READ, domain="product"),
                    replace(READ, expires_at=100), replace(READ, mfa_verified=False)):
            with self.assertRaises(PermissionError):
                export_review(self.store, bad, r)
        other = replace(READ, operator_binding="b"*64)
        with self.assertRaises(ValueError):
            export_review(self.store, other, r)

    def test_damage_and_unsafe_copy(self):
        for title in ("<script>", "javascript:void", "../file"):
            with self.assertRaises(ValueError):
                self.save(draft(title))
        r = self.save(draft())
        self.db.execute("UPDATE draft_versions SET content=x'7b7d'")
        self.db.commit()
        with self.assertRaises(RuntimeError):
            export_review(self.store, READ, r)
