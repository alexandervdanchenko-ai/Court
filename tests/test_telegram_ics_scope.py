"""Synthetic signed local consent, grant lifecycle and scoped hearing export."""
from datetime import datetime,timedelta
from types import SimpleNamespace
from unittest.mock import Mock
import json
from test_license import commercial,db,_personal_payload
from courtmon import bot,license as LIC,telegram_ics_scope as S,sync,calendar_sync as CAL
import pytest

NOW=datetime(2030,1,1,12)
PUBLIC='https://1kas.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=12345'


@pytest.fixture
def signed(commercial):
    database,sign=commercial
    assert LIC.apply_license(database,sign(_personal_payload(database)))[0]
    database.set_setting(LIC.SETTING_PROFILE_OWNER,LIC._profile_owner(database.get_setting(LIC.SETTING_ACCOUNT_EMAIL)))
    S.install(database.conn);database.conn.commit()
    assert LIC.background_allowed(database)
    return database


def test_scope_default_persistent_exact_grant_revoke_and_no_sync(signed):
    d=signed;d.tg_add_group(-100,'fixture group');d.tg_add_group(-200,'other');d.tg_add_user(1,'fixture user','member')
    a=S.grant(d,'g',-100);b=S.grant(d,'g',-200);u=S.grant(d,'u',1)
    assert a.scope==b.scope==u.scope==S.MINIMAL and a.nonce!=b.nonce
    assert S.set_scope(d,a,S.DETAILS)
    rich=S.grant(d,'g',-100);assert rich.scope==S.DETAILS and rich.nonce==a.nonce
    assert S.grant(d,'g',-200)==b and S.grant(d,'u',1)==u
    assert not S.set_scope(d,a,S.MINIMAL) # stale UI choice
    S.install(d.conn);d.conn.commit();assert S.grant(d,'g',-100)==rich
    assert S.TABLE not in sync.TABLES
    d.tg_remove_group(-100);assert S.grant(d,'g',-100) is None
    d.tg_add_group(-100,'fixture group');fresh=S.grant(d,'g',-100)
    assert fresh.scope==S.MINIMAL and fresh.nonce!=rich.nonce
    assert not S.set_scope(d,rich,S.DETAILS)
    d.tg_add_user(1,'fixture user','client');assert S.grant(d,'u',1) is None
    d.tg_add_user(1,'fixture user','member');assert S.grant(d,'u',1).nonce!=u.nonce


def test_account_change_invalidates_prior_scope_and_grant(signed):
    d=signed;d.tg_add_group(-100,'fixture');a=S.grant(d,'g',-100);assert S.set_scope(d,a,S.DETAILS)
    owner=d.get_setting(LIC.SETTING_PROFILE_OWNER);d.set_setting(LIC.SETTING_PROFILE_OWNER,'f'*64)
    assert S.grant(d,'g',-100) is None
    d.set_setting(LIC.SETTING_PROFILE_OWNER,owner);fresh=S.grant(d,'g',-100)
    assert fresh.scope==S.MINIMAL and fresh.nonce!=a.nonce
    assert not S.set_scope(d,a,S.DETAILS)


def test_message_scope_requires_current_private_sender_or_allowed_group(signed):
    d=signed;d.tg_add_user(11,'fixture','member');d.tg_add_user(22,'fixture client','client');d.tg_add_group(-100,'fixture')
    assert S.message_grant(d,{'id':11,'type':'private'},{'id':11})
    assert S.message_grant(d,{'id':11,'type':'private'},{'id':22}) is None
    assert S.message_grant(d,{'id':22,'type':'private'},{'id':22}) is None
    assert S.message_grant(d,{'id':-100,'type':'supergroup'},{'id':99})
    assert S.message_grant(d,{'id':-200,'type':'group'},{'id':99}) is None


def seed_case(d):
    from courtmon.courts_seed import seed
    title=next(name for name,_,_,url in seed() if url=='https://1kas.sudrf.ru')
    court=d.conn.execute('SELECT id FROM courts WHERE name=?',(title,)).fetchone()[0]
    number='2-12345/2030';stamp='2029-12-31 10:00:00'
    row=d.conn.execute('INSERT INTO cases(category,court_id,number,url,client,notes,check_status,last_ok,site_snapshot,monitored) VALUES (?,?,?,?,?,?,?,?,?,?)',
        ('fixture',court,number,PUBLIC,'PRIVATE-CLIENT','PRIVATE-NOTE','ok',stamp,json.dumps({'number':number,'parties':[['A','PRIVATE-PARTY']]}),1))
    cid=row.lastrowid
    event='\u0421\u0443\u0434\u0435\u0431\u043d\u043e\u0435 \u0437\u0430\u0441\u0435\u0434\u0430\u043d\u0438\u0435'
    d.conn.execute('INSERT INTO events(case_id,event_date,event_time,name,result,fingerprint,detected_at,ekey,removed,place) VALUES (?,?,?,?,?,?,?,?,0,?)',
        (cid,'02.01.2030','12:00',event,'PRIVATE-RESULT','fixture',stamp,'fixture','PRIVATE-ROOM'))
    d.conn.commit()
    return cid,number,title


def test_verified_detail_only_for_explicit_recipient_and_snapshot_match(signed,monkeypatch):
    d=signed;cid,number,title=seed_case(d);d.tg_add_group(-100,'fixture rich');d.tg_add_group(-200,'fixture minimal')
    assert S.set_scope(d,S.grant(d,'g',-100),S.DETAILS)
    original=bot._commercial_hearing_ics
    monkeypatch.setattr(bot,'_commercial_hearing_ics',lambda db,cid,**kw:original(db,cid,today=NOW,**kw))
    instance=bot.Bot.__new__(bot.Bot);instance.db=d;instance.api=Mock();instance.state={};instance.username='fixture'
    def request(chat):
        instance.api.reset_mock()
        instance.handle({'message':{'chat':{'id':chat,'type':'group'},'from':{'id':99},'text':'/ics'}})
        instance.api.document.assert_called_once()
        return instance.api.document.call_args.args[1].decode().replace('\r\n ','')
    rich=request(-100);minimal=request(-200)
    assert number in rich and title in rich and number not in minimal and title not in minimal
    assert all(x not in rich+minimal for x in ('PRIVATE-',PUBLIC,'URL:','DESCRIPTION:'))
    d.conn.execute('UPDATE cases SET number=? WHERE id=?',('2-99999/2030',cid));d.conn.commit()
    mismatch=request(-100);assert number not in mismatch and '2-99999/2030' not in mismatch


def test_revocation_during_export_prevents_stale_delivery(signed,monkeypatch):
    d=signed;d.tg_add_group(-100,'fixture');assert S.set_scope(d,S.grant(d,'g',-100),S.DETAILS)
    instance=bot.Bot.__new__(bot.Bot);instance.db=d;instance.api=Mock();instance.state={};instance.username='fixture'
    def revoke(*args,**kwargs):
        assert S.set_scope(d,S.grant(d,'g',-100),S.MINIMAL)
        return b'old detailed fixture'
    monkeypatch.setattr(bot,'_commercial_hearing_ics',revoke)
    instance.handle({'message':{'chat':{'id':-100,'type':'group'},'from':{'id':99},'text':'/ics'}})
    instance.api.document.assert_not_called();instance.api.send.assert_not_called()


def test_settings_explicit_confirm_cancel_and_stale_grant(signed,monkeypatch):
    from courtmon import ui_settings as UI
    d=signed;d.tg_add_group(-100,'fixture destination');a=S.grant(d,'g',-100)
    widget=SimpleNamespace(db=d,users=SimpleNamespace(currentRow=lambda:0),_ics_scope_keys=[('fixture destination',a)],refresh_users=Mock())
    monkeypatch.setattr(UI.QInputDialog,'getItem',lambda self,title,label,labels,*args:(labels[1],True))
    monkeypatch.setattr(UI.QMessageBox,'question',lambda *args:UI.QMessageBox.No)
    UI.SettingsTab.choose_ics_scope(widget);assert S.grant(d,'g',-100)==a
    monkeypatch.setattr(UI.QMessageBox,'question',lambda *args:UI.QMessageBox.Yes)
    UI.SettingsTab.choose_ics_scope(widget);assert S.grant(d,'g',-100).scope==S.DETAILS
    d.tg_remove_group(-100);d.tg_add_group(-100,'fixture destination')
    warn=Mock();monkeypatch.setattr(UI.QMessageBox,'warning',warn)
    UI.SettingsTab.choose_ics_scope(widget);warn.assert_called_once();assert S.grant(d,'g',-100).scope==S.MINIMAL


def test_kad_verified_number_bound_to_exact_structured_appointment():
    from test_commercial_kad_calendar_projection import card,event,record,save,COURT,NUM,TODAY
    from courtmon import kad_calendar as K
    current=save(record(),card(event('fixture')))
    rows=K.rows_for_case(current)
    item=K.project(current,rows,'',TODAY.date(),internal=True)[0]
    database=SimpleNamespace(case=lambda cid:current)
    assert S.verified_detail(database,item,'kad.arbitr.ru')==(NUM,COURT)
    mismatch=dict(item,source_proceeding_id='other')
    assert S.verified_detail(database,mismatch,'kad.arbitr.ru')==('','')
    assert S.verified_detail(database,item,'example.invalid')==('','')

def test_legacy_rows_migrate_without_inferred_scope():
    import sqlite3
    c=sqlite3.connect(':memory:')
    try:
        c.executescript("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT);CREATE TABLE tg_users(user_id INTEGER PRIMARY KEY,role TEXT,added_at TEXT);CREATE TABLE tg_groups(chat_id INTEGER PRIMARY KEY,added_at TEXT);INSERT INTO tg_users VALUES(11,'member','old');INSERT INTO tg_groups VALUES(-22,'old');")
        S.install(c); c.commit()
        first=c.execute("SELECT kind,recipient,grant_nonce,owner,scope FROM telegram_ics_scope_local ORDER BY kind").fetchall()
        assert len(first)==2 and all(r[3:]==('',S.MINIMAL) for r in first)
        S.install(c);c.commit();assert c.execute("SELECT kind,recipient,grant_nonce,owner,scope FROM telegram_ics_scope_local ORDER BY kind").fetchall()==first
    finally:
        c.close()
