"""Memory-only SQLite scope regressions: no actual database, sockets or routes."""
import json
import sqlite3
import unittest
from admincenter import staff_projection_mapping as M
from admincenter import staff_read_projection as P

NOW=1_800_000_000
REF="1"*48
PEER=(10001,10010)

class MainOnly(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:",timeout=.2)
        self.addCleanup(self.db.close)
        # Exact projection-relevant fields; intentionally synthetic.
        self.db.executescript("""
          CREATE TABLE personal_accounts (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at INTEGER NOT NULL,
              firm_id INTEGER UNIQUE NOT NULL, trial_until INTEGER NOT NULL);
          CREATE TABLE firms (id INTEGER PRIMARY KEY, paid_until TEXT, status TEXT, tariff TEXT);
          CREATE TABLE payment_review_holds(firm_id INTEGER,resolved_at INTEGER);
        """)
        self.db.execute(M.DDL)
        self.db.execute("INSERT INTO personal_accounts VALUES(1,1,1,1)")
        self.db.execute("INSERT INTO firms VALUES(1,'2027-01-16 00:00:00','active','{\"price\":\"2000.00\",\"period_days\":30}')")
        self.db.execute("INSERT INTO staff_projection_refs VALUES(?,1,1,1,NULL)",(REF,))
        self.db.commit()
        self.db.execute("PRAGMA query_only=ON")
        self.proj=P.LicensingReadProjection(self.db,peers={PEER:"support"},clock=lambda:NOW)
    def read(self,n=1):
        return json.loads(self.proj._project(PEER,json.dumps({
            "v":1,"op":"lookup","nonce":f"{n:032x}","account_ref":REF}).encode()))
    def test_main_only_repeated_reads(self):
        before=self.db.total_changes
        for n in (1,2):
            row=self.read(n)["rows"][0]
            self.assertEqual(row["price_minor"],200000)
            self.assertEqual(row["account_ref"],REF)
        self.assertEqual(M.require_main_only(self.db)[1],"main")
        self.assertEqual(self.db.total_changes,before)
        self.assertFalse(self.db.in_transaction)
    def test_existing_temp_shadow_can_change_readonly_select_but_is_denied(self):
        self.db.execute("PRAGMA query_only=OFF")
        self.db.execute("CREATE TEMP TABLE firms(id INTEGER PRIMARY KEY,paid_until TEXT,status TEXT,tariff TEXT)")
        self.db.execute("INSERT INTO temp.firms VALUES(1,'2027-01-16 00:00:00','active','{\"price\":\"1.00\",\"period_days\":30}')")
        self.db.commit()
        self.db.execute("PRAGMA query_only=ON")
        self.assertNotEqual(self.db.execute("SELECT tariff FROM firms").fetchone(),
                            self.db.execute("SELECT tariff FROM main.firms").fetchone())
        with self.assertRaises(M.MappingUnavailable):M.require_main_only(self.db)
        # Scope of licensing writer is checked by the same helper.
        with self.assertRaises(M.MappingUnavailable):M._db_path(self.db)
        before=self.db.total_changes
        with self.assertRaises(P.ProjectionUnavailable):self.read()
        self.assertFalse(self.db.in_transaction)
        self.assertEqual(self.db.total_changes,before)
    def test_attached_memory_schema_denied(self):
        self.db.execute("PRAGMA query_only=OFF")
        self.db.execute("ATTACH DATABASE ':memory:' AS other")
        self.db.execute("PRAGMA query_only=ON")
        before=self.db.total_changes
        with self.assertRaises(M.MappingUnavailable):M.require_main_only(self.db)
        with self.assertRaises(P.ProjectionUnavailable):self.read()
        self.assertEqual(self.db.total_changes,before)
        self.assertFalse(self.db.in_transaction)
    def test_scope_rechecked_each_request(self):
        self.read(1)
        self.db.execute("ATTACH DATABASE ':memory:' AS other")
        with self.assertRaises(P.ProjectionUnavailable):self.read(2)
        self.db.execute("DETACH DATABASE other")
        self.read(3)
    def test_empty_temp_schema_conservatively_denied(self):
        self.db.execute("PRAGMA query_only=OFF")
        self.db.execute("CREATE TEMP TABLE discarded(x)")
        self.db.execute("DROP TABLE temp.discarded")
        self.db.execute("PRAGMA query_only=ON")
        self.assertEqual(self.db.execute("SELECT count(*) FROM temp.sqlite_master").fetchone(),(0,))
        with self.assertRaises(P.ProjectionUnavailable):self.read()

if __name__=="__main__":
    unittest.main()
