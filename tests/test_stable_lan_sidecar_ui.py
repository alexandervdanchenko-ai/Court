"""Actual Qt sidecar smoke, entirely synthetic, no LAN listener."""
from contextlib import closing
from pathlib import Path
import hashlib
import sqlite3
import unittest
from unittest.mock import Mock, patch

from tools import personal_lan_sidecar as ui


class StableLanSidecarQtTest(unittest.TestCase):
    def test_explicit_scope_backup_timestamp_and_local_revocation(self):
        import tempfile
        from PySide6.QtWidgets import QApplication, QMessageBox, QFileDialog
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"synthetic.sqlite"
            with closing(sqlite3.connect(p)) as c,c:
                c.executescript("""CREATE TABLE courts(id INTEGER PRIMARY KEY,name TEXT);
                    INSERT INTO courts VALUES(1,'Synthetic Court');
                    CREATE TABLE cases(id INTEGER PRIMARY KEY,created_at TEXT,number TEXT,court_id INTEGER,instance TEXT,next_hearing TEXT,notes TEXT);
                    INSERT INTO cases VALUES(1,'2026-01-01','A-1',1,'first','2026-12-24','never-export');
                    INSERT INTO cases VALUES(2,'2026-01-02','A-2',1,'appeal','2026-12-25','never-export');""")
            before=hashlib.sha256(p.read_bytes()).digest()
            server=Mock()
            server.status.return_value={"running":True,"devices":0}
            server.issue_qr.return_value=object()
            with patch.object(ui,"private_ipv4_addresses",return_value=["192.168.10.2"]), \
                 patch.object(ui,"PersonalLanServer",return_value=server) as factory, \
                 patch.object(QFileDialog,"getOpenFileName",return_value=(str(p),"SQLite")), \
                 patch.object(QMessageBox,"information"), \
                 patch.object(QMessageBox,"warning") as warn, \
                 patch.object(QMessageBox,"question",return_value=QMessageBox.Yes):
                w=ui.Sidecar()
                try:
                    self.assertFalse(w.pair.isEnabled())
                    self.assertFalse(w.revoke.isEnabled())
                    self.assertFalse(w.all_cases.isChecked())
                    self.assertIsNone(w.source)
                    w.backup.setChecked(True)
                    w.pick.click()
                    self.assertEqual(w.table.rowCount(),2)
                    self.assertIn("изменения после её создания не видны",w.source_label.text())
                    self.assertTrue(w.pair.isEnabled())
                    w.pair.click()
                    factory.assert_not_called()
                    w.table.selectRow(1)
                    app.processEvents()
                    with patch.object(w,"show_qr") as shown:
                        w.pair.click()
                    factory.assert_called_once()
                    server.start.assert_called_once()
                    shown.assert_called_once()
                    kwargs=factory.call_args.kwargs
                    snapshot=kwargs["snapshot_provider"]("synthetic-node","synthetic-upload")
                    self.assertEqual(snapshot["generated"],int(p.stat().st_mtime))
                    self.assertEqual(snapshot["cases"],[{"number":"A-2","court_name":"Synthetic Court","instance":"appeal","next_hearing":"2026-12-25"}])
                    self.assertFalse(w.pick.isEnabled())
                    self.assertTrue(w.revoke.isEnabled())
                    with w.guard() as lease:
                        self.assertTrue(lease[0])
                    w.revoke.click()
                    server.stop.assert_called_once()
                    self.assertFalse(w.allowed)
                    self.assertIsNone(w.server)
                    with self.assertRaises(ui.SnapshotError):
                        with w.guard():pass
                    warn.assert_not_called()
                    self.assertEqual(hashlib.sha256(p.read_bytes()).digest(),before)
                    self.assertEqual(set(p.parent.iterdir()),{p})
                finally:
                    w.close()
                    app.processEvents()
