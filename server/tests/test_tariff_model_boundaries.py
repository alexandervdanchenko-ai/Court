"""Isolated ordinary tariff model tests (no app initialization or routes)."""
import datetime
import importlib.util
import os
from pathlib import Path
import sqlite3
import sys
import types
import unittest
from unittest.mock import patch

_PACKAGE = "_courtmon_tariff_model_boundary_fixture"
_ROOT = Path(__file__).resolve().parents[1] / "admincenter"
_package = types.ModuleType(_PACKAGE)
_package.__path__ = [str(_ROOT)]
sys.modules[_PACKAGE] = _package


def _load(name):
    key = _PACKAGE + "." + name
    spec = importlib.util.spec_from_file_location(key, _ROOT / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module
    spec.loader.exec_module(module)
    return module


V = _load("versioned_tariff")
C = _load("versioned_checkout_consent")


class TariffModelBoundaries(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.addCleanup(self.c.close)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA foreign_keys=ON")
        self.c.executescript("""CREATE TABLE firms(id INTEGER PRIMARY KEY);
          CREATE TABLE payment_orders(order_id TEXT PRIMARY KEY,firm_id INTEGER,
          provider TEXT,shop_id TEXT,amount TEXT,currency TEXT,period_days INTEGER,
          mode TEXT,save_method INTEGER,method_fingerprint TEXT,created_at TEXT);
          INSERT INTO firms VALUES(1);""")
        self.c.execute("BEGIN")
        V.install_schema(self.c)
        self.c.commit()
        env = patch.dict(os.environ, {"COURTMON_LICENSE_MODE":"development",
            "PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"1"}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def publish(self, version, amount, effective, published="2026-12-25 00:00:00"):
        V.publish_synthetic_version(self.c, version=version, amount_minor=amount,
            policy_id="synthetic-v" + str(version), published_at=published, effective_at=effective)

    def seed(self):
        self.publish(1,200000,"2027-01-01 00:00:00")
        self.publish(2,250037,"2027-01-15 00:00:00","2027-01-02 00:00:00")

    def selection(self,version,amount,digest="a"):
        return V.SyntheticTariffSelection(version,amount,"synthetic-v"+str(version),digest*64)

    def order(self, identifier, amount, when):
        self.c.execute("INSERT INTO payment_orders VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (identifier,1,"yookassa","synthetic-checkout-shop",amount,"RUB",30,"manual",0,"",when))
        return self.c.execute("SELECT * FROM payment_orders WHERE order_id=?",(identifier,)).fetchone()

    def test_exact_minor_units_reject_noninteger_and_out_of_range(self):
        self.assertEqual(V.amount_text(200000),"2000.00")
        self.assertEqual(V.amount_text(250037),"2500.37")
        self.assertEqual(V.amount_text(1),"0.01")
        for invalid in (False,True,0,-1,1.0,200000.0,"200000",float("nan"),10**12+1):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                V.amount_text(invalid)
        with self.assertRaises(ValueError):
            V.SyntheticTariffSelection(1,200000,"synthetic-v1","a"*64,period_days=True)

    def test_clock_conversion_invalid_epoch_errors_normalized(self):
        self.assertEqual(C._utc(1798761600),datetime.datetime(2027,1,1))
        self.assertEqual(C._iso(1798761600),"2027-01-01 00:00:00")
        for invalid in (False,-1,1.0,"0",None,253402300800,10**40):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                C._utc(invalid)
        with patch.object(C,"datetime") as converter:
            converter.fromtimestamp.side_effect=OSError("fixture out of range")
            with self.assertRaises(ValueError):
                C._utc(1798761600)

    def test_malformed_utc_and_nonprospective_publication_rejected(self):
        for invalid in ("2027-02-29 12:00:00","2027-02-31 00:00:00",
                        "2027-01-01 24:00:00","2027-1-01 00:00:00",
                        "2027-01-01T00:00:00Z","2027-01-01 00:00:00+03:00"):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                self.publish(1,200000,invalid)
        with self.assertRaises(ValueError):
            self.publish(1,200000,"2026-12-24 00:00:00")
        self.assertIsNone(V.cabinet_tariff_preview(self.c,"2027-01-01 00:00:00"))

    def test_prospective_utc_boundary_and_no_catalog(self):
        self.assertIsNone(V.cabinet_tariff_preview(self.c,"2027-01-01 00:00:00"))
        self.seed()
        self.assertIsNone(V.cabinet_tariff_preview(self.c,"2026-12-31 23:59:59"))
        for when,version,amount in [("2027-01-01 00:00:00",1,"2000.00"),
                                    ("2027-01-14 23:59:59",1,"2000.00"),
                                    ("2027-01-15 00:00:00",2,"2500.37")]:
            p=V.cabinet_tariff_preview(self.c,when)
            self.assertEqual((p["version"],p["price_rub"],p["period_days"]),(version,amount,30))

    def test_publication_idempotent_exact_and_immutable(self):
        self.seed()
        self.publish(2,250037,"2027-01-15 00:00:00","2027-01-02 00:00:00")
        with self.assertRaises(ValueError):
            self.publish(2,250038,"2027-01-15 00:00:00","2027-01-02 00:00:00")
        with self.assertRaises(sqlite3.IntegrityError):
            self.publish(3,300000,"2027-01-10 00:00:00","2027-01-03 00:00:00")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM tariff_price_versions").fetchone()[0],2)

    def test_prior_order_frozen_after_new_effective_version(self):
        self.seed()
        old=self.order("fixture-old","2000.00","2027-01-14 10:00:00")
        V.bind_new_selection(self.c,old,self.selection(1,200000))
        self.c.commit()
        self.assertEqual(V.snapshot(self.c,"fixture-old")["amount_minor"],200000)
        self.assertEqual(V.cabinet_tariff_preview(self.c,"2027-01-15 00:00:00")["price_rub"],"2500.37")
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.execute("UPDATE payment_orders SET amount='2500.37' WHERE order_id='fixture-old'")
        self.c.rollback()
        self.assertEqual(V.snapshot(self.c,"fixture-old")["amount_minor"],200000)

    def test_stale_selection_cannot_bind_new_order(self):
        self.seed()
        late=self.order("fixture-late","2000.00","2027-01-15 00:00:00")
        with self.assertRaises(ValueError):
            V.bind_new_selection(self.c,late,self.selection(1,200000))
        self.c.rollback()
        self.assertIsNone(V.snapshot(self.c,"fixture-late"))

    def test_nonfixture_catalog_not_displayed_or_publishable(self):
        self.seed()
        with patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"production","PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"1"},clear=True):
            self.assertEqual(V.cabinet_tariff_preview(self.c,"2027-01-15 00:00:00"),
                {"state":"unavailable","price_rub":None,"period_days":None})
            with self.assertRaises(ValueError):
                self.publish(3,300000,"2027-02-01 00:00:00","2027-01-16 00:00:00")


if __name__ == "__main__":
    unittest.main()
