"""Synthetic recovery acceptance: database snapshots are not document archives.

This test exercises existing backup and path rewrite functions, not a new
restore feature. It creates only temporary fixture files and SQLite databases.
"""
import hashlib
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from courtmon import backup
from courtmon import datamove as move

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def act_paths(db):
    with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True)) as c:
        return [Path(r[0]) for r in c.execute('SELECT saved_path FROM acts ORDER BY id')]
def check_copy(paths, allowed, expected, originals=()):
    if len(paths) != len(expected):
        raise ValueError('incomplete manifest');
    for p,want in zip(paths,expected,strict=True):
        resolved=p.resolve(strict=True)
        if not any(resolved.is_relative_to(r.resolve(strict=True)) for r in allowed):
            raise ValueError('outside declared recovery roots')
        if any(resolved.samefile(original) for original in originals):
            raise ValueError('aliases original file')
        if not resolved.is_file() or digest(resolved)!=want:
            raise ValueError('missing or changed act bytes')
class RecoveryProof(unittest.TestCase):
    def setUp(self):
        for name in ('app_dir', 'db_path'):
            patcher=mock.patch.object(backup, name, side_effect=AssertionError('no live profile'))
            patcher.start(); self.addCleanup(patcher.stop)
        self.temp=tempfile.TemporaryDirectory(prefix='cm-proof-fixture-')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.home=self.root/'profile'; self.ext=self.root/'external'; self.restore=self.root/'recovery'
        for p in (self.home,self.ext,self.restore):p.mkdir()
        self.inside=self.home/'a.pdf';self.outside=self.ext/'b.pdf'
        self.inside.write_bytes(b'%PDF-fixture-a');self.outside.write_bytes(b'%PDF-fixture-b')
        self.expected=[digest(self.inside),digest(self.outside)]
        source=self.home/'court_monitor.db'
        with closing(sqlite3.connect(source)) as c:
            c.executescript('CREATE TABLE courts(id INTEGER,name TEXT); CREATE TABLE cases(id INTEGER,court_id INTEGER,number TEXT,folder TEXT); CREATE TABLE settings(key TEXT,value TEXT);CREATE TABLE acts(id INTEGER,saved_path TEXT);CREATE TABLE case_folders(id INTEGER,path TEXT);')
            c.execute('INSERT INTO cases VALUES(1,1,?,?)',('fixture',str(self.ext)))
            c.execute('INSERT INTO settings VALUES(?,?)',('cases_dir',str(self.ext)))
            c.executemany('INSERT INTO acts VALUES(?,?)',[(1,str(self.inside)),(2,str(self.outside))])
            c.commit()
        self.snapshot=backup.make_backup(self.restore,source)
    def test_db_snapshot_is_not_document_archive(self):
        self.assertEqual(len(list(self.restore.iterdir())),1)
        self.assertEqual(act_paths(self.snapshot),[self.inside,self.outside])
        # Both PDF-like fixtures read successfully, but they are originals, not restored bytes.
        self.assertEqual([digest(p) for p in act_paths(self.snapshot)],self.expected)
        with self.assertRaisesRegex(ValueError,'outside'):
            check_copy(act_paths(self.snapshot),[self.restore],self.expected)
    def test_internal_rewrite_leaves_external_root(self):
        restored_doc=self.restore/self.inside.name
        shutil.copy2(self.inside,restored_doc)
        move.rewrite_paths(self.snapshot,self.home,self.restore)
        self.assertEqual(act_paths(self.snapshot),[restored_doc,self.outside])
        with self.assertRaisesRegex(ValueError,'outside'):
            check_copy(act_paths(self.snapshot),[self.restore],self.expected)
    def test_explicit_external_root_mapping_and_hashes(self):
        copy_ext=self.restore/'external';copy_ext.mkdir()
        shutil.copy2(self.inside,self.restore/self.inside.name)
        shutil.copy2(self.outside,copy_ext/self.outside.name)
        move.rewrite_paths(self.snapshot,self.home,self.restore)
        move.rewrite_paths(self.snapshot,self.ext,copy_ext)
        paths=act_paths(self.snapshot)
        check_copy(paths,[self.restore],self.expected,[self.inside,self.outside])
        with closing(sqlite3.connect(self.snapshot)) as c:
            self.assertEqual(c.execute("SELECT value FROM settings WHERE key='cases_dir'").fetchone()[0],str(copy_ext))
        paths[1].write_bytes(b'changed-copy')
        with self.assertRaisesRegex(ValueError,'changed'):
            check_copy(paths,[self.restore],self.expected)
    def test_link_escape_is_not_isolation(self):
        link=self.restore/'link.pdf'
        try:link.symlink_to(self.outside)
        except OSError:self.skipTest('symlink not available')
        with self.assertRaisesRegex(ValueError,'outside'):
            check_copy([link],[self.restore],[self.expected[1]])
    def test_hardlink_alias_is_not_independent_recovery(self):
        link=self.restore/'alias.pdf'
        try:link.hardlink_to(self.outside)
        except OSError:self.skipTest('hardlink not available')
        with self.assertRaisesRegex(ValueError,'aliases original'):
            check_copy([link],[self.restore],[self.expected[1]],[self.outside])
if __name__=='__main__':unittest.main(verbosity=2)

