"""Synthetic legacy secret migration and sync checks; no user values or network."""
import base64
import sqlite3
import types
import unittest
from unittest.mock import patch
from courtmon import db as dbm, secretstore as SS, sync

class LegacySecretUnavailableTests(unittest.TestCase):
    def setUp(self):
        self.conn=sqlite3.connect(":memory:")
        self.conn.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT)")
        self.marker="SYNTHETIC_OLD_SECRET_ONLY"
        self.conn.execute("INSERT INTO settings VALUES('tg_token',?)",(self.marker,));self.conn.commit()
        self.addCleanup(self.conn.close)
        self.db=types.SimpleNamespace(conn=self.conn)
    def raw(self):return self.conn.execute("SELECT value FROM settings WHERE key='tg_token'").fetchone()[0]
    def value(self):return dbm.Database.get_setting(self.db,'tg_token', '')
    def entry(self, raw):
        return sync._entry(self.conn,'settings',{'key':'tg_token','value':raw,'gid':'synthetic-gid','_rid':1},['key','value'],'synthetic-time','synthetic-node')['v']
    def test_windows_failed_legacy_migration_preserves_but_never_returns_or_exports(self):
        with patch.object(SS,'available',return_value=True),patch.object(SS,'_call',side_effect=OSError('synthetic failure')):
            self.assertEqual(SS.migrate(self.conn),0)
            self.assertEqual(self.raw(),self.marker)
            self.assertEqual(self.value(),'')
            self.assertNotIn('value',self.entry(self.raw()))
            self.assertNotIn(self.marker,str(self.entry(self.raw())))
            self.assertEqual(self.entry('')['value'],'') # intentional clear still syncs
            self.assertEqual(SS.unprotect(None),None)
    def test_windows_successful_legacy_migration_restores_normal_access(self):
        def fake(name, data):return bytes(b ^ 0x5a for b in data)
        with patch.object(SS,'available',return_value=True),patch.object(SS,'_call',side_effect=fake):
            self.assertEqual(SS.migrate(self.conn),1)
            self.assertTrue(self.raw().startswith(SS.PREFIX))
            self.assertNotIn(self.marker,self.raw())
            self.assertEqual(self.value(),self.marker)
            self.assertEqual(self.entry(self.raw())['value'],self.marker)
    def test_windows_foreign_unavailable_ciphertext_not_exported(self):
        with patch.object(SS,'available',return_value=True),patch.object(SS,'_call',side_effect=OSError('synthetic failure')):
            self.assertNotIn('value',self.entry(SS.PREFIX+base64.b64encode(b'SYNTH').decode()))
            self.assertEqual(SS.unprotect(123),'')
    def test_non_windows_existing_source_test_behavior_unchanged(self):
        with patch.object(SS,'available',return_value=False):
            self.assertEqual(SS.protect(self.marker),self.marker)
            self.assertEqual(SS.unprotect(self.marker),self.marker)

if __name__ == "__main__": unittest.main()
