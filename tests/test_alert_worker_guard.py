"""Synthetic no-network urgent Telegram alert admission regression."""
from pathlib import Path
import unittest
from unittest.mock import patch,Mock
from courtmon import service
class DB:
    path=Path("fixture.db")
    def __init__(self): self.conn=self;self.value="fixture";self.closed=False
    def get_setting(self,k,d=""): return self.value if k=="tg_token" else d
    def close(self): self.closed=True
class Fake:
    _alert_owner=service.Service._alert_owner
    def __init__(self):
        self.db=DB();self.queued=[];self._task_report=Mock();self.tg_api=Mock();self._send_notes=Mock()
    def token(self):return self.db.value
    def _submit(self,key,fn,name,kind=None):self.queued.append((key,fn,kind));return True
class Tests(unittest.TestCase):
    def setUp(self):
        self.f=Fake();self.worker=DB()
        self.dbpatch=patch.object(service,"Database",return_value=self.worker);self.dbmock=self.dbpatch.start()
        self.logpatch=patch.object(service.botmod,"log");self.log=self.logpatch.start()
        self.addCleanup(self.dbpatch.stop);self.addCleanup(self.logpatch.stop)
    def test_bad_constructor_not_on_gui_and_no_secret_log(self):
        self.f.tg_api.side_effect=ValueError("PRIVATE_FIXTURE_SECRET")
        self.f._alert_owner("fixture")
        self.f.tg_api.assert_not_called();self.assertEqual(len(self.f.queued),1)
        self.f.queued[0][1]()
        self.f._send_notes.assert_not_called();self.assertTrue(self.worker.closed)
        self.assertNotIn("PRIVATE_FIXTURE_SECRET",str(self.log.call_args_list))
        self.f._task_report.assert_called_once_with("fixture","alert")
    def test_success_only_in_worker(self):
        self.f._alert_owner("fixture");self.f.tg_api.assert_not_called()
        key,fn,kind=self.f.queued[0];self.assertTrue(key.startswith("alert_"));self.assertEqual(kind,"alert")
        fn();self.f.tg_api.assert_called_once_with(self.worker)
        self.f._send_notes.assert_called_once_with(self.f.tg_api.return_value,self.worker,["fixture"])
        self.assertTrue(self.worker.closed);self.dbmock.assert_called_once_with(self.f.db.path)
    def test_blank_token_no_work(self):
        self.f.db.value=" ";self.f._alert_owner("fixture")
        self.assertEqual(self.f.queued,[]);self.f.tg_api.assert_not_called()
        self.f._task_report.assert_called_once()
    def test_removed_token_before_worker_no_send(self):
        self.f._alert_owner("fixture");self.worker.value=""
        self.f.queued[0][1]();self.f.tg_api.assert_not_called();self.f._send_notes.assert_not_called();self.assertTrue(self.worker.closed)
if __name__=="__main__":unittest.main(verbosity=2)
