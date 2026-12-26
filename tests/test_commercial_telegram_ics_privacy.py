"""Synthetic regression for authorized commercial Telegram hearing export."""
from datetime import datetime, timedelta
from unittest.mock import Mock
import pytest
from courtmon import bot, calendar_sync as CAL, license as LIC, telegram_ics_scope as S

NOW=datetime(2030,1,1,12)
START=NOW+timedelta(days=1)
PUBLIC='https://test.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=98765'


def make_bot(role, chat_type, allowed=True):
    instance=bot.Bot.__new__(bot.Bot)
    instance.api=Mock(); instance.db=Mock(); instance.state={}; instance.username='fixture_bot'
    instance.db.tg_user.return_value={'role':role} if role and allowed else None
    instance.db.tg_group.return_value={'fixture':True} if chat_type!='private' and allowed else None
    return instance


def rows():
    base=dict(kind='hearing',status='open',source_identity='local_row',procedural_type='hearing',
              check_status='ok',last_checked='2029-12-31 10:00:00',start=START,
              uid='PRIVATE-UID',url=PUBLIC,summary='PRIVATE-CLIENT',description='PRIVATE-DEADLINE',
              location='PRIVATE-COURT',source_room='PRIVATE-ROOM',case_ref='PRIVATE-CASE')
    return [base,dict(base),dict(base,uid='PRIVATE-KAD',source_identity='kad_appointment',
             url='https://kad.arbitr.ru/Card/11111111-2222-4333-8444-555555555555'),
            dict(base,uid='PRIVATE-SCALAR',source_identity='case_next_slot'),
            dict(base,uid='PRIVATE-BAD',status='unconfirmed'),dict(base,uid='PRIVATE-SNAP',source_identity='snapshot_only'),
            dict(base,uid='PRIVATE-DUE',kind='deadline'),dict(base,uid='PRIVATE-ERROR',check_status='error'),
            dict(base,uid='PRIVATE-URL',url='https://example.invalid/internal-notes'),
            dict(base,uid='PRIVATE-PAST',start=NOW-timedelta(days=1)),
            dict(base,uid='PRIVATE-UNKNOWN',start=None),dict(base,uid='PRIVATE-CHECKED',last_checked=None),
            dict(base,uid='PRIVATE-CONVERSATION',procedural_type='conversation')]


def trap_legacy(monkeypatch):
    mocks=[]
    for name in ('feed_enabled','feed_url','ics_bytes','feed_events','publish_feed','collect'):
        m=Mock(side_effect=AssertionError('legacy or network path must not run'))
        monkeypatch.setattr(CAL,name,m); mocks.append(m)
    return mocks


@pytest.mark.parametrize('chat_type,role',[('private','owner'),('private','colleague'),('group',None),('supergroup','owner')])
def test_authorized_command_minimizes_and_preserves_chat_feature(monkeypatch,chat_type,role):
    monkeypatch.setattr(LIC,'COMMERCIAL_BUILD',True)
    traps=trap_legacy(monkeypatch)
    collect=Mock(return_value=rows()); monkeypatch.setattr(CAL,'collect_internal',collect)
    original=bot._commercial_hearing_ics
    monkeypatch.setattr(bot,'_commercial_hearing_ics',lambda db,cid,**kw:original(db,cid,today=NOW,**kw))
    monkeypatch.setattr(S,'message_grant',lambda db,chat,frm:S.Grant('u' if chat['type']=='private' else 'g',chat['id'],'a'*32,'fixture',S.MINIMAL))
    instance=make_bot(role,chat_type); cid=99 if chat_type=='private' else -99
    instance.handle({'message':{'chat':{'id':cid,'type':chat_type},'from':{'id':99},'text':'/ics@fixture_bot'}})
    instance.api.document.assert_called_once(); args=instance.api.document.call_args.args
    assert args[0]==cid and args[2]=='court-hearings.ics'
    data=args[1].decode(); assert data.count('BEGIN:VEVENT')==2
    assert 'LOCATION:test.sudrf.ru' in data and 'LOCATION:kad.arbitr.ru' in data
    assert 'DTSTART:20300102T090000Z' in data
    assert all(term not in data for term in ('PRIVATE-',PUBLIC,'98765','example.invalid','DESCRIPTION:','URL:'))
    assert instance.api.document.call_args.kwargs['caption']==bot._COMMERCIAL_ICS_CAPTION
    instance.api.send.assert_not_called(); instance.db.get_setting.assert_not_called()
    collect.assert_called_once_with(instance.db,today=NOW,past_days=0)
    for m in traps:m.assert_not_called()


@pytest.mark.parametrize('chat_type',['private','group','supergroup'])
def test_unauthorized_destination_cannot_read_or_export(monkeypatch,chat_type):
    monkeypatch.setattr(LIC,'COMMERCIAL_BUILD',True)
    collect=Mock(side_effect=AssertionError('unauthorized read')); monkeypatch.setattr(CAL,'collect_internal',collect)
    instance=make_bot(None,chat_type,allowed=False)
    instance.handle({'message':{'chat':{'id':99 if chat_type=='private' else -99,'type':chat_type},'from':{'id':99},'text':'/ics'}})
    collect.assert_not_called();instance.api.document.assert_not_called()


def test_empty_safe_projection_reports_no_file(monkeypatch):
    monkeypatch.setattr(LIC,'COMMERCIAL_BUILD',True);trap_legacy(monkeypatch)
    monkeypatch.setattr(CAL,'collect_internal',lambda *a,**kw:[])
    monkeypatch.setattr(S,'message_grant',lambda db,chat,frm:S.Grant('g',-99,'a'*32,'fixture',S.MINIMAL))
    instance=make_bot(None,'group');instance.cmd_ics(-99,{'id':-99,'type':'group'},{'id':99})
    instance.api.send.assert_called_once_with(-99,bot._COMMERCIAL_ICS_EMPTY)
    instance.api.document.assert_not_called()


@pytest.mark.parametrize('sharing_enabled',[False,True])
def test_personal_legacy_command_preserves_file_and_optional_link(monkeypatch,sharing_enabled):
    monkeypatch.setattr(LIC,'COMMERCIAL_BUILD',False)
    instance=make_bot(None,'group');url='https://example.invalid/fixture-calendar';body=b'BEGIN:VCALENDAR\nEND:VCALENDAR'
    enabled=Mock(return_value=sharing_enabled);link=Mock(return_value=url);local=Mock(return_value=body)
    monkeypatch.setattr(CAL,'feed_enabled',enabled);monkeypatch.setattr(CAL,'feed_url',link);monkeypatch.setattr(CAL,'ics_bytes',local)
    instance.cmd_ics(-99);enabled.assert_called_once_with(instance.db);local.assert_called_once_with(instance.db)
    assert instance.api.document.call_args.args[:2]==(-99,body) and instance.api.document.call_count==1
    if sharing_enabled:
        link.assert_called_once_with(instance.db);assert url in instance.api.send.call_args.args[1]
    else:
        link.assert_not_called();instance.api.send.assert_not_called()


def test_menu_help_only_calendar_changes(monkeypatch):
    monkeypatch.setattr(LIC,'COMMERCIAL_BUILD',True)
    legacy=dict(bot.COMMANDS);current=dict(bot._bot_commands())
    assert current.keys()==legacy.keys() and [key for key in current if current[key]!=legacy[key]]==['ics']
    before,after=bot.HELP.splitlines(),bot._help_text().splitlines()
    assert len(before)==len(after) and [(a,b) for a,b in zip(before,after) if a!=b]==[(next(line for line in before if line.startswith('/ics ')),bot._COMMERCIAL_ICS_HELP)]
    instance=make_bot('owner','private');instance.handle({'message':{'chat':{'id':99,'type':'private'},'from':{'id':99},'text':'/help'}})
    instance.api.send.assert_called_once_with(99,bot._help_text())
    monkeypatch.setattr(LIC,'COMMERCIAL_BUILD',False)
    assert bot._bot_commands()==bot.COMMANDS and bot._help_text()==bot.HELP


def test_actual_synthetic_sqlite_projection_no_private_fields(tmp_path,monkeypatch):
    from courtmon.db import Database
    monkeypatch.setenv('COURTMON_HOME',str(tmp_path))
    db=Database(tmp_path/'fixture.db')
    try:
        court=db.conn.execute('SELECT id FROM courts ORDER BY id LIMIT 1').fetchone()[0]
        cur=db.conn.execute('INSERT INTO cases(category,court_id,number,url,client,notes,check_status,last_ok,next_hearing,monitored) VALUES (?,?,?,?,?,?,?,?,?,?)',
            ('fixture',court,'PRIVATE-CASE',PUBLIC,'PRIVATE-CLIENT','PRIVATE-NOTE','ok','2029-12-31 10:00:00','2030-01-03 15:00',1))
        cid=cur.lastrowid
        hearing_name='\u0421\u0443\u0434\u0435\u0431\u043d\u043e\u0435 \u0437\u0430\u0441\u0435\u0434\u0430\u043d\u0438\u0435'
        db.conn.execute('INSERT INTO events(case_id,event_date,event_time,name,result,fingerprint,detected_at,ekey,removed,place) VALUES (?,?,?,?,?,?,?,?,0,?)',
                         (cid,'02.01.2030','12:00',hearing_name,'PRIVATE-RESULT','fixture','2029-12-31 10:00:00','fixture','PRIVATE-ROOM'))
        db.conn.commit()
        body=bot._commercial_hearing_ics(db,-99,today=NOW)
        assert body is not None
        data=body.decode();assert data.count('BEGIN:VEVENT')==1
        assert 'DTSTART:20300102T090000Z' in data and 'LOCATION:test.sudrf.ru' in data
        assert '20300103' not in data and 'PRIVATE-' not in data and '98765' not in data and 'URL:' not in data
        assert db.conn.execute('SELECT COUNT(*) FROM cases').fetchone()[0]==1
        assert db.conn.execute('SELECT COUNT(*) FROM events').fetchone()[0]==1
    finally:
        db.conn.close()
