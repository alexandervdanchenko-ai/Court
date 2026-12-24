"""Offline cross-layer regression, commercial source.
Synthetic Flask provider, fake DPAPI, actual signed lease/SQLite admission and
calendar owner guard; browser opening stubbed. No network or real profile.
"""
from unittest.mock import patch
from types import SimpleNamespace
import pytest
from test_desktop_payment_check import env, EMAIL, PASSWORD
from test_commercial_board_directory_ui import ITEM,NOW,case_with
from courtmon import license as lic, maintenance, ui_calendar_tab as TAB
from courtmon.calendar_local import ProfileCalendar
from courtmon.db import Database
from datetime import datetime

def test_actual_board_paid_guard_transfer_and_maintenance(env,tmp_path,monkeypatch):
    (tmp_path/'old').mkdir();(tmp_path/'new').mkdir()
    old=Database(tmp_path/'old'/'fixture.db');new=Database(tmp_path/'new'/'fixture.db')
    store=None
    try:
        assert lic.desktop_login(old,EMAIL,PASSWORD)[0]
        assert not lic.is_blocked(old)
        store=ProfileCalendar.open(old,local_root=tmp_path/'local')
        case=case_with()
        monkeypatch.setattr(old,"case",lambda cid:case if cid==14 else None)
        ctrl=SimpleNamespace(_closed=False,store=store,view=SimpleNamespace(_item=lambda:ITEM),
              _tab_active=lambda:True,db=old,_court_identities={"14":TAB.case_identity(case)})
        def active_count():
            return old.conn.execute("SELECT COUNT(*) FROM personal_active_ops").fetchone()[0]
        opened=[]
        def open_board(url):
            opened.append(url)
            assert url=="https://msk.arbitr.ru/node/15971"
            assert active_count()==1
            with pytest.raises(maintenance.MaintenanceBusy):
                maintenance.acquire(old)
            return True
        monkeypatch.setattr(TAB,"_open_official_board_directory",open_board)
        with patch.object(TAB,"datetime",wraps=datetime) as clock:
            clock.now.return_value=NOW
            assert TAB.CalendarTab._try_open_board_directory(ctrl,ITEM)
            assert active_count()==0 and len(opened)==1
            mark=maintenance.acquire(old)
            try:
                assert not TAB.CalendarTab._try_open_board_directory(ctrl,ITEM)
                assert len(opened)==1
            finally:
                maintenance.release(old,mark)
            ok,msg=lic.desktop_login(new,EMAIL,PASSWORD)
            assert not ok and isinstance(msg,lic.DesktopTransferRequiredMessage)
            assert not lic.is_blocked(old) and lic.is_blocked(new)
            assert not lic._secure_account_token(new)
            def transfer_during_admitted_action(url):
                assert open_board(url)
                ok,msg=lic.desktop_login(new,EMAIL,PASSWORD,transfer=True)
                assert not ok and lic.is_blocked(new)
                assert not lic.desktop_refresh(old)[0] and lic.is_blocked(old)
                assert active_count()==1
                assert not lic.release_after_drain(old)
                assert not lic.desktop_refresh(new)[0] and lic.is_blocked(new)
                return True
            monkeypatch.setattr(TAB,"_open_official_board_directory",transfer_during_admitted_action)
            assert TAB.CalendarTab._try_open_board_directory(ctrl,ITEM)
            assert active_count()==0 and len(opened)==2
            assert lic.release_after_drain(old)
            assert lic.desktop_refresh(new)[0] and not lic.is_blocked(new)
            assert lic.is_blocked(old)
            assert not TAB.CalendarTab._try_open_board_directory(ctrl,ITEM)
            assert len(opened)==2
    finally:
        if store is not None:store.close()
        old.conn.close();new.conn.close()
