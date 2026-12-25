"""Offline fixture for Service daily backup success admission, no real profile."""
import unittest
import threading
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from courtmon import backup,service
class FakeDB:
    def __init__(self, path=Path("fixture.db"),settings=None):
        self.path=path; self.settings={} if settings is None else settings
        self.conn=self; self.closed=False
    def get_setting(self,k,d=""): return self.settings.get(k,d)
    def set_setting(self,k,v): self.settings[k]=v
    def close(self): self.closed=True
class Signal:
    def __init__(self): self.values=[]
    def emit(self,s): self.values.append(s)
class FakeService:
    _schedule_daily_backup=service.Service._schedule_daily_backup
    backup_now=service.Service.backup_now
    def __init__(self):
        self.db=FakeDB();self.status=Signal();self.pending=None;self.calls=0;self.reject=False
        self._service_exit_lock=threading.RLock();self._service_exit_paused=False;self._service_exit_active=0
    def _submit(self,key,fn,name):
        assert key=="backup"
        self.calls+=1
        if self.reject or self.pending is not None:return False
        self.pending=fn;return True
    def drain(self):
        f=self.pending;self.pending=None;f()
class Tests(unittest.TestCase):
    def setUp(self):
        self.f=FakeService();self.day=datetime.now().strftime("%Y-%m-%d")
        self.db=FakeDB(self.f.db.path,self.f.db.settings)
        self.patches=[patch.object(service,"Database",return_value=self.db),patch.object(backup,"backup_dir",return_value=Path("fixture")),patch.object(backup,"make_backup",return_value=Path("fixture-success.db")),patch.object(service.botmod,"log")]
        self.mocks=[p.start() for p in self.patches]
        for p in self.patches:self.addCleanup(p.stop)
    def test_queue_rejection_and_backoff(self):
        self.f.reject=True
        self.assertFalse(self.f._schedule_daily_backup(self.day,0))
        self.assertFalse(self.f._schedule_daily_backup(self.day,30))
        self.assertEqual(self.f.calls,1);self.assertEqual(self.f.db.get_setting("last_backup_day"),"")
        self.f.reject=False
        self.assertTrue(self.f._schedule_daily_backup(self.day,300))
        self.f.drain()
        self.assertEqual(self.f.db.get_setting("last_backup_day"),self.day)
        self.assertTrue(self.db.closed);self.assertFalse(self.f._schedule_daily_backup(self.day,600))
    def test_disk_failure_retries_without_marker(self):
        self.mocks[2].side_effect=OSError("fixture disk full")
        self.assertTrue(self.f._schedule_daily_backup(self.day,10));self.f.drain()
        self.assertEqual(self.f.db.get_setting("last_backup_day"),"")
        self.assertFalse(self.f._schedule_daily_backup(self.day,309))
        self.mocks[2].side_effect=None
        self.assertTrue(self.f._schedule_daily_backup(self.day,310));self.f.drain()
        self.assertEqual(self.f.db.get_setting("last_backup_day"),self.day)
    def test_manual_active_not_duplicated(self):
        self.f.backup_now("manual")
        self.assertFalse(self.f._schedule_daily_backup(self.day,0))
        self.f.drain()
        self.assertEqual(self.f.db.get_setting("last_backup_day"),"")
        self.assertTrue(self.f._schedule_daily_backup(self.day,300));self.f.drain()
        self.assertEqual(self.f.db.get_setting("last_backup_day"),self.day)
    def test_actual_tick_does_not_mark_on_queue_refusal(self):
        f=self.f
        f._shutdown_started=f._quit_preflight=f._maintenance_paused=False
        f._next_captcha_tick=f._next_license_mono=float("inf")
        f._watch=f.begin_license_drain=f.wifi_stop=f.web_stop=lambda:None
        f.bot=None;f._bot_wanted=False;f.reject=True
        with patch.object(service.lic,"is_blocked",return_value=True),patch.object(service.lic,"enabled",return_value=False):
            service.Service.tick(f);service.Service.tick(f)
        self.assertEqual(f.calls,1);self.assertEqual(f.db.get_setting("last_backup_day"),"")
    def test_existing_marker_no_schedule(self):
        self.f.db.set_setting("last_backup_day",self.day)
        self.assertFalse(self.f._schedule_daily_backup(self.day,0));self.assertEqual(self.f.calls,0)
    def test_path_bound_and_shared_task_key(self):
        self.assertTrue(self.f._schedule_daily_backup(self.day,0));self.assertFalse(self.f._schedule_daily_backup(self.day,300))
        self.assertEqual(self.f.calls,2);self.f.drain();self.mocks[0].assert_called_once_with(self.f.db.path)
        self.mocks[2].assert_called_once_with(Path("fixture"),self.db.path)
if __name__=="__main__":unittest.main(verbosity=2)
