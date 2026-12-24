"""Synthetic in-memory SQLite tests; no user database, network or file access."""
import sqlite3
import types
import unittest
from unittest.mock import patch
from courtmon import db as dbm, mcp_server as m, case_parties as cp

class SyntheticDB:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(dbm.SCHEMA)
        self.conn.execute("INSERT INTO cases(id,category,number,url) VALUES(1,'civil','SYNTH-ONE',''),(2,'civil','SYNTH-TWO','')")
        self.conn.execute("INSERT INTO case_parties(id,case_id,last_name) VALUES(11,1,'AAA'),(22,2,'BBB')")
        self.conn.execute("INSERT INTO writs(case_id,number) VALUES(1,'SYNTH-WRIT')")
        self.conn.execute("INSERT INTO case_money(case_id,title,amount) VALUES(1,'SYNTH-SUM',1)")
        self.conn.commit()
    def case(self, cid):
        return self.conn.execute('SELECT *, "SYNTH Court" as court_name FROM cases WHERE id=?', (cid,)).fetchone()
    def cases(self):
        return self.conn.execute('SELECT *, "SYNTH Court" as court_name FROM cases').fetchall()
    def get_setting(self, key, default=None):
        return default
    delete_case = dbm.Database.delete_case

class MutationSafetyTests(unittest.TestCase):
    def setUp(self):
        self.db = SyntheticDB()
        self.session = types.SimpleNamespace(undo=[])
        self.log = patch.object(m, "_log"); self.log.start(); self.addCleanup(self.log.stop)
        self.session_patch = patch.object(m, "_session", return_value=self.session); self.session_patch.start(); self.addCleanup(self.session_patch.stop)
        self.addCleanup(self.db.conn.close)
    def call(self, fn, args):
        name = next(k for k,v in m.COURT.handlers.items() if v is fn)
        result = m.handle({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":name,"arguments":args}}, db_factory=lambda:self.db)
        return result["result"]
    def party(self, pid):
        return self.db.conn.execute("SELECT * FROM case_parties WHERE id=?", (pid,)).fetchone()
    def test_cross_case_update_denied(self):
        self.assertTrue(self.call(m.t_set_party, {"case_id":1,"party_id":22,"fields":{"last_name":"WRONG"}})["isError"])
        self.assertEqual(self.party(22)["last_name"],"BBB")
    def test_cross_case_empty_update_denied(self):
        self.assertTrue(self.call(m.t_set_party,{"case_id":1,"party_id":22,"fields":{}})["isError"])
    def test_cross_case_delete_denied(self):
        self.assertTrue(self.call(m.t_set_party,{"case_id":1,"party_id":22,"delete":True})["isError"])
        self.assertIsNotNone(self.party(22))
    def test_same_case_update_delete_allowed(self):
        self.assertFalse(self.call(m.t_set_party,{"case_id":1,"party_id":11,"fields":{"last_name":"OWN"}})["isError"])
        self.assertEqual(self.party(11)["last_name"],"OWN")
        self.assertFalse(self.call(m.t_set_party,{"case_id":1,"party_id":11,"delete":True})["isError"])
        self.assertIsNone(self.party(11)); self.assertIsNotNone(self.party(22))
    def test_delete_case_is_disabled_even_with_confirm(self):
        self.assertTrue(self.call(m.t_delete_case,{"case_id":1,"confirm":True})["isError"])
        self.assertIsNotNone(self.db.case(1)); self.assertIsNotNone(self.party(11))
        for table in ("writs","case_money"):
            self.assertEqual(self.db.conn.execute(f"SELECT COUNT(*) FROM {table} WHERE case_id=1").fetchone()[0],1)
        self.assertEqual(self.session.undo,[])
    def test_direct_sql_boundary_and_manual_compatibility(self):
        with self.assertRaises(ValueError):
            cp.save(self.db,1,{"last_name":"WRONG"},pid=22)
        with self.assertRaises(ValueError):
            cp.delete(self.db,22,case_id=1)
        self.assertEqual(self.party(22)["last_name"],"BBB")
        cp.delete(self.db,11); self.assertIsNone(self.party(11))

if __name__ == "__main__":
    unittest.main()
