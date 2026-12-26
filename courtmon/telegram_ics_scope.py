"""Local-only per-recipient consent for commercial one-time hearing exports."""
from dataclasses import dataclass
import json
import re
from urllib.parse import urlsplit

MINIMAL = 'minimal'
DETAILS = 'verified_details'
SCOPES = (MINIMAL, DETAILS)
TABLE = 'telegram_ics_scope_local'


def install(conn):
    """Never add columns to synced legacy Telegram tables or infer consent."""
    conn.execute('''CREATE TABLE IF NOT EXISTS telegram_ics_scope_local (
        kind TEXT NOT NULL CHECK(kind IN ('u','g')), recipient INTEGER NOT NULL,
        grant_nonce TEXT NOT NULL, owner TEXT NOT NULL DEFAULT '',
        scope TEXT NOT NULL DEFAULT 'minimal' CHECK(scope IN ('minimal','verified_details')),
        PRIMARY KEY(kind,recipient))''')
    for kind,table,key,identity_columns in (
        ('u','tg_users','user_id','user_id,added_at,role'),
        ('g','tg_groups','chat_id','chat_id,added_at')):
        delete_old = f"DELETE FROM {TABLE} WHERE kind='{kind}' AND recipient=OLD.{key};"
        fresh = (f"INSERT OR REPLACE INTO {TABLE}(kind,recipient,grant_nonce) "
                 f"VALUES('{kind}',NEW.{key},lower(hex(randomblob(16))));")
        # REPLACE always invokes INSERT, even with recursive_triggers off.
        for suffix,action,sql in (
            ('add','INSERT',fresh),('remove','DELETE',delete_old),
            ('identity',f'UPDATE OF {identity_columns}',delete_old+fresh)):
            conn.execute(f'CREATE TRIGGER IF NOT EXISTS cm_ics_{kind}_{suffix} AFTER {action} ON {table} BEGIN {sql} END')
        conn.execute(f"INSERT OR IGNORE INTO {TABLE}(kind,recipient,grant_nonce) "
                     f"SELECT '{kind}',{key},lower(hex(randomblob(16))) FROM {table}")

    # Profile-owner replacement invalidates prior recipient choices, even if a
    # later supported restore returns to an old account identity.
    for suffix,action,when in (
        ('insert','INSERT',"NEW.key='commercial_profile_owner_v1'"),
        ('update','UPDATE OF value',"NEW.key='commercial_profile_owner_v1' AND OLD.value IS NOT NEW.value"),
        ('delete','DELETE',"OLD.key='commercial_profile_owner_v1'")):
        mismatch = "owner<>NEW.value" if suffix=='insert' else "1=1"
        conn.execute(f"CREATE TRIGGER IF NOT EXISTS cm_ics_owner_{suffix} AFTER {action} ON settings WHEN {when} BEGIN "
                     f"UPDATE {TABLE} SET owner='',scope='minimal',grant_nonce=lower(hex(randomblob(16))) WHERE {mismatch}; END")


def _owner(db):
    from . import license as LIC
    if not LIC.COMMERCIAL_BUILD or not LIC.background_allowed(db):
        return ''
    marker=db.get_setting(LIC.SETTING_PROFILE_OWNER,'')
    email=db.get_setting(LIC.SETTING_ACCOUNT_EMAIL,'')
    return marker if marker and LIC._profile_owner(email)==marker and LIC._profile_matches(db,email) else ''


@dataclass(frozen=True)
class Grant:
    kind: str
    recipient: int
    nonce: str
    account: str
    scope: str


def grant(db,kind,recipient):
    if kind not in ('u','g') or type(recipient) is not int:
        return None
    owner=_owner(db)
    if not owner:
        return None
    # Client role is deliberately not equivalent to an ordinary allowed user.
    if kind=='u':
        user=db.tg_user(recipient)
        if not user or user['role'] not in ('owner','member'):
            return None
    elif not db.tg_group(recipient):
        return None
    row=db.conn.execute(f'SELECT grant_nonce,owner,scope FROM {TABLE} WHERE kind=? AND recipient=?',(kind,recipient)).fetchone()
    if not row or not re.fullmatch(r'[0-9a-f]{32}',row[0] or ''):
        return None
    return Grant(kind,recipient,row[0],owner,row[2] if row[1]==owner and row[2] in SCOPES else MINIMAL)


def set_scope(db,expected,scope):
    """A confirmed desktop choice can update only the same current local grant."""
    if not isinstance(expected,Grant) or scope not in SCOPES:
        return False
    db.conn.execute('BEGIN IMMEDIATE')
    try:
        current=grant(db,expected.kind,expected.recipient)
        if current!=expected:
            db.conn.rollback();return False
        result=db.conn.execute(f'UPDATE {TABLE} SET owner=?,scope=? WHERE kind=? AND recipient=? AND grant_nonce=?',
                               (expected.account,scope,expected.kind,expected.recipient,expected.nonce))
        if result.rowcount!=1:
            db.conn.rollback();return False
        db.conn.commit();return True
    except BaseException:
        db.conn.rollback();raise


def message_grant(db,chat,frm):
    cid=chat.get('id');kind=chat.get('type')
    if kind=='private':
        if type(cid) is not int or type(frm.get('id')) is not int or frm.get('id')!=cid:
            return None
        return grant(db,'u',cid)
    if kind in ('group','supergroup','channel'):
        return grant(db,'g',cid)
    return None


# Structured numbers only, never arbitrary editable names or free text.
_NUMBER=re.compile(r'(?:[\u0410-\u042fA-Z]{1,3})?[0-9]{1,6}(?:-[0-9]{1,9}){0,3}/[0-9]{4}',re.I)


def verified_detail(db,item,host):
    """Returns a verified court-card number + curated court label, if available."""
    ref=item.get('case_ref')
    if not isinstance(ref,str) or not re.fullmatch(r'[1-9][0-9]{0,18}',ref):
        return '', ''
    case=db.case(int(ref))
    if not case or case['url']!=item.get('url') or case['last_ok']!=item.get('last_checked') or case['check_status']!='ok':
        return '', ''
    number=case['number']
    if not isinstance(number,str) or not _NUMBER.fullmatch(number):
        return '', ''
    raw=case['site_snapshot']
    if not isinstance(raw,str) or not raw or len(raw)>2_000_000:
        return '', ''
    try:
        snapshot=json.loads(raw)
    except (ValueError,TypeError,RecursionError):
        return '', ''
    if not isinstance(snapshot,dict):
        return '', ''
    from .courts_seed import seed,KAD_COURTS
    if item.get('source_identity')=='kad_appointment':
        from . import kad_calendar,kad
        if host!='kad.arbitr.ru':
            return '', ''
        rows=kad_calendar.rows_for_case(case)
        if not rows:
            return '', ''
        start=item['start']; matches=[r for r in rows if r['status']=='open' and r['date']==start.strftime('%Y-%m-%d') and r['time']==start.strftime('%H:%M') and r['instance_id']==item.get('source_proceeding_id') and r['court']==item.get('source_court')]
        if len(matches)!=1 or snapshot.get('arb_hearings',{}).get('number')!=kad.normalize_number(number):
            return '', ''
        title=matches[0]['court']
        return number,title if title in {name for name,_ in KAD_COURTS} else ''
    if item.get('source_identity')!='local_row' or snapshot.get('number')!=number:
        return '', ''
    # Only an exact fixed directory URL mapped to this official host; no custom names.
    name=case['court_name']
    known={n for n,_,_,url in seed() if url and urlsplit(url).hostname==host}
    return number,name if name in known else ''
