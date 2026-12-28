"""Offline read-model and template checks. No payment processing or live adapters."""
from collections import Counter
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from admincenter import owner_complimentary
import test_admin_observation_views as fixture

NOW = 1768478400  # 2026-01-15 12:00 UTC
AT = "2026-01-14 12:00:00"
END = "2026-02-13 12:00:00"
OWNER = {"role": "owner"}
LABEL = "Зачисления без возвратов"
# Only the already-admitted read projection. No provider schema in this fixture.
CREDIT = """SELECT 'demo-2' AS order_id, 2 AS ledger_id, 12345 AS amount_minor,
                   '2026-01-14 12:00:00' AS received_at"""


class StaffOverviewTests(unittest.TestCase):
    setUp = fixture.AdminObservationTests.setUp
    app = fixture.AdminObservationTests.app
    _login = fixture.AdminObservationTests._login

    def start(self):
        self.web = self.app(staff=True)
        self.staff = self.web.config["STAFF"]
        self.staff.accounts.clock = lambda: NOW
        self.owner = self._login(self.web, "owner")
        self.db = self.staff.db

    def get(self, path, client=None, status=200):
        r = (client or self.owner).get(path, base_url=fixture.ORIGIN)
        self.assertEqual(r.status_code, status)
        return r

    def account(self, n, age=1, blocked=False):
        start = NOW - age * 86400
        self.db.execute("INSERT INTO firms(id,name,status,created_at,paid_until) VALUES (?,?,?,?,?)",
                        (n, "Demo", "blocked" if blocked else "active", AT, END))
        self.db.execute("""INSERT INTO personal_accounts
            (id,email,password_hash,firm_id,created_at,trial_until) VALUES (?,?,?,?,?,?)""",
            (n, f"test{n}@example.invalid", "unused", n, start, start + 7*86400))
        return start

    def order(self, n, provider="yookassa", amount="2000.00", refund="0.00"):
        self.db.execute("""INSERT INTO payment_orders
            (order_id,firm_id,provider,shop_id,amount,currency,period_days,mode,
             provider_payment_id,credited_until,provider_status,refunded_amount,created_at)
            VALUES (?,?,?,'demo',?,'RUB',30,'manual',?,?,'succeeded',?,?)""",
            (f"demo-{n}", n, provider, amount, f"event-{n}", END, refund, AT))
        self.db.execute("""INSERT INTO payments
            (id,firm_id,provider,ext_id,amount,period_days,received_at,new_paid_until)
            VALUES (?,?,?,?,?,30,?,?)""", (n,n,provider,f"event-{n}",amount,AT,END))

    def financial_rows(self):
        self.start()
        for n in (1, 2, 3):
            self.account(n)
        self.order(1)
        self.order(2, "tochka", "123.45")
        self.order(3, refund="1.00")
        self.db.commit()

    def test_actual_r5_fallback_and_month(self):
        self.financial_rows()
        s = self.staff.dashboard_summary(OWNER)
        self.assertEqual((s["confirmed_unrefunded_payments"], s["confirmed_unrefunded_rub"]), (1, 2000))
        self.assertIn("2 000 ₽", self.get("/staff").text)
        self.assertEqual(self.staff.dashboard_summary(OWNER,"2025-12")["confirmed_unrefunded_payments"],0)
        self.assertIn("0 ₽",self.get("/staff?month=2025-12").text)

    def test_scope_notice_for_both_empty_and_nonempty_months(self):
        self.financial_rows()
        for month, amount in (("2025-12","0 ₽"), ("2026-01","2 000 ₽")):
            with self.subTest(month=month):
                page = self.get("/staff?month="+month).text
                tile = re.search(r'data-tone="accent">(.*?)</div>', page, re.S)[1]
                self.assertIn(amount, tile)
                self.assertIn("По доступному проверенному журналу", tile)
                self.assertIn("Платежи с любым возвратом исключены полностью", tile)
                self.assertIn("нулевую выручку", tile)

    def mixed_page(self):
        self.financial_rows()
        with patch.object(self.staff, "_tochka_credited_sql", return_value=CREDIT):
            summary = self.staff.dashboard_summary(OWNER)
            self.assertEqual(summary["confirmed_unrefunded_payments"], 2)
            self.assertEqual(summary["confirmed_unrefunded_rub"], "2123.45")
            self.assertNotIn("confirmed_unrefunded_minor", summary)
            self.assertEqual(self.staff.dashboard_summary(OWNER, "2025-12")["confirmed_unrefunded_rub"], 0)
            self.assertCountEqual([p["provider"] for p in self.get("/api/staff/payments").json["payments"]
                                   if p["payment_state"] == "credited"], ["yookassa", "tochka"])
            page = self.get("/staff").text
            tile = re.search(r'data-tone="accent">(.*?)</div>', page, re.S)[1]
            print("ledger=2123.45 tile=", re.sub(r"<[^>]+>", " ", tile).split())
            return page

    def test_provider_neutral_labels(self):
        page = self.mixed_page()
        overview = page.split('id="staff-overview"')[1].split("</section>")[0]
        self.assertTrue(LABEL in overview and "ЮKassa" not in overview and "Данные Точки" not in overview)

    def test_exact_decimal_amount(self):
        self.assertTrue("2 123,45 ₽" in self.mixed_page())

    def test_neutral_feed(self):
        page = self.mixed_page()
        self.assertTrue('id="payments-title">История платежей</h2>' in page)
        js = (Path(__file__).parents[1]/"admincenter/static/staff.js").read_text()
        self.assertNotIn("исторической ленте ЮKassa", js)

    def test_minor_units_and_decimal_text(self):
        self.start()
        for value, expected in (({"confirmed_unrefunded_minor": 5}, "0,05 ₽"),
                                ({"confirmed_unrefunded_rub": "0.05"}, "0,05 ₽"),
                                ({"confirmed_unrefunded_rub": "1234.50"}, "1 234,50 ₽")):
            with self.subTest(value=value), patch.object(self.staff, "dashboard_summary", return_value=value):
                tile = re.search(r'data-tone="accent">(.*?)</div>', self.get("/staff").text, re.S)[1]
                self.assertIn(expected, tile)

    def test_no_summary_or_invalid_amount_is_not_zero(self):
        self.start()
        for value in (None, {}, {"confirmed_unrefunded_rub": "10.0"},
                      {"confirmed_unrefunded_rub": "10.01<script>"}):
            with patch.object(self.staff, "dashboard_summary", return_value=value):
                page = self.get("/staff").text
                tile = re.search(r'data-tone="accent">(.*?)</div>', page, re.S)[1]
                self.assertIn("Нет сводки", tile)
                self.assertNotIn("₽", tile)

    def test_access_buckets_agree_across_pages_and_all_cards(self):
        self.start()
        self.db.execute("BEGIN IMMEDIATE")
        owner_complimentary.install_schema(self.db)
        for n in range(1,52):
            start = self.account(n, age=9 if n==4 else 1, blocked=n==5)
            if n==2:
                owner_complimentary.authorize_locked(self.db,email_fingerprint="a"*64,
                                                     authorization_ref="demo",now=start)
                self.assertTrue(owner_complimentary.bind_verified_registration_locked(
                    self.db,email_fingerprint="a"*64,account_id=n,firm_id=n,
                    created_at=start,now=start))
            if n in (1,5,6):
                self.order(n)
            if n in (5,6):
                self.db.execute("""INSERT INTO payment_review_holds
                    (order_id,firm_id,refunded_amount,created_at,updated_at) VALUES (?,?,?,?,?)""",
                    (f"demo-{n}",n,"1.00",AT,AT))
            if n==7:
                self.db.execute("UPDATE personal_accounts SET trial_until=0 WHERE id=7")
        self.db.commit()
        s = self.staff.dashboard_summary(OWNER)
        first = self.get("/api/staff/accounts").json["accounts"]
        more = self.get(f"/api/staff/accounts?after={first[-1]['id']}").json["accounts"]
        self.assertEqual((len(first),len(more),s["total_accounts"]), (50,1,51))
        expected = ["active_subscription","owner_complimentary","trial","expired",
                    "blocked","review","unavailable"] + ["trial"]*44
        self.assertEqual([r["id"] for r in first+more], list(range(1,52)))
        self.assertEqual([r["access_state"] for r in first+more],expected)
        for n, state in enumerate(expected,1):
            detail = self.get(f"/api/staff/accounts/{n}").json
            self.assertEqual(detail["access_state"], state)
            self.assertEqual(detail["entitlement"]["active"], state in expected[:3])
        counts = Counter(expected)
        self.assertEqual({key:s[key] for key in counts}, dict(counts))
        self.assertEqual(sum(s[key] for key in counts), s["total_accounts"])
        page = self.get("/staff").text
        for label, count in (("Пользователи",51),("Платный доступ",1),("Истекли",1)):
            self.assertRegex(page, rf'{label}</span>\s*<strong class="metric-value">{count}</strong>')
        print("accounts",dict(counts),"pages=50+1 cards=51")

    def test_summary_is_owner_only(self):
        self.start()
        for c in (self._login(self.web,"support"), self.web.test_client()):
            page = self.get("/staff", c).text
            self.assertNotIn('class="staff-metrics"', page)
            self.assertNotIn('id="payments-title"', page)
        self.get("/api/staff/accounts",self.web.test_client(),401)
