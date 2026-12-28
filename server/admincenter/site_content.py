"""Dormant structured site drafts. No routes, storage, network or publishing."""
from dataclasses import dataclass
from hashlib import sha256
from datetime import date as Date
import json
import re
import unicodedata

SECTIONS = frozenset({'title','benefits','workflow','native-demo','filing','outcome','ai','remote','local','tools','compare','mobile','questions','contacts'})
SCREEN_SLOTS = frozenset({'registry','calendar-week','changes','clients','calendar-day','client-empty'})
HEX = re.compile(r'[0-9a-f]{64}')
ID = re.compile(r'[a-z0-9][a-z0-9-]{0,62}')
DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
MONEY = re.compile(r'(?i)(?:₽|\$|€|\b(?:руб(?:лей|ля|ль)?|rub|usd|eur|by[nr])\b|\d\s*р\.)')


def _digest(obj):
    return sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def _hex(value):
    if type(value) is not str or HEX.fullmatch(value) is None:
        raise ValueError('invalid digest')
    return value


def _id(value):
    if type(value) is not str or ID.fullmatch(value) is None:
        raise ValueError('invalid identifier')
    return value


def _text(value, maximum):
    if type(value) is not str or not 1 <= len(value) <= maximum or value != value.strip():
        raise ValueError('invalid text length')
    value = unicodedata.normalize('NFC', value)
    if not 1 <= len(value) <= maximum or any(unicodedata.category(c).startswith('C') and c not in '\n\t' for c in value):
        raise ValueError('invalid control character')
    if any(c in value for c in '<>') or MONEY.search(value) or re.search(r'(?i)(?:https?://|javascript:|data:|file:|www\.)', value):
        raise ValueError('markup, link or editable price not permitted')
    return value


@dataclass(frozen=True)
class ApprovedAsset:
    """Trusted admission adapter output only, never populated from a submitted draft."""
    asset_id: str
    kind: str
    digest: str
    size: int


def _catalog(approved):
    catalog = {}
    if type(approved) not in (list, tuple) or len(approved) > 100:
        raise ValueError('invalid approved catalog')
    for a in approved:
        if type(a) is not ApprovedAsset or type(a.kind) is not str or a.kind not in ('image','windows-installer'):
            raise ValueError('invalid asset')
        _id(a.asset_id); _hex(a.digest)
        if type(a.size) is not int or not 1 <= a.size <= 2**31 or a.asset_id in catalog:
            raise ValueError('invalid asset size/id')
        catalog[a.asset_id] = a
    return catalog


def _asset(catalog, ident, kind):
    a = catalog.get(_id(ident))
    if a is None or a.kind != kind:
        raise ValueError('unapproved asset')
    return {'id':a.asset_id,'kind':a.kind,'sha256':a.digest,'bytes':a.size}


def _exact(value, keys):
    if type(value) is not dict or set(value) != set(keys):
        raise ValueError('unexpected fields')


def preview(draft, approved, billing_revision):
    """Pure preview, not renderer or authorization. Billing comes from product service.
    Caller must escape every string, resolve only trusted opaque asset IDs and review
    the copy for misleading claims; text checks are not a semantic billing validator.
    """
    _exact(draft, ('texts','screens','news','windows_download'))
    billing_revision = _hex(billing_revision)
    catalog = _catalog(approved)
    texts, screens, news = draft['texts'], draft['screens'], draft['news']
    if type(texts) is not dict or not set(texts) <= SECTIONS or len(texts) > len(SECTIONS):
        raise ValueError('invalid section')
    if type(screens) is not dict or not set(screens) <= SCREEN_SLOTS or len(screens) > len(SCREEN_SLOTS):
        raise ValueError('invalid screenshot slot')
    if type(news) is not list or len(news) > 20:
        raise ValueError('invalid news count')
    entries, seen = [], set()
    for entry in news:
        _exact(entry, ('id','date','title','body'))
        key = _id(entry['id'])
        if key in seen: raise ValueError('duplicate news')
        seen.add(key)
        date = entry['date']
        if type(date) is not str or DATE.fullmatch(date) is None:
            raise ValueError('invalid news date')
        Date.fromisoformat(date)
        entries.append({'id':key,'date':date,'title':_text(entry['title'],160),'body':_text(entry['body'],2000)})
    content = {'schema':1,'billing_revision':billing_revision,
        'texts':{k:_text(v,3000) for k,v in texts.items()},
        'screens':{k:_asset(catalog,v,'image') for k,v in screens.items()},
        'news':entries,
        'windows_download':None if draft['windows_download'] is None else _asset(catalog,draft['windows_download'],'windows-installer')}
    return {'revision':_digest(content),'content':content}


def change_request(action, draft, approved, billing_revision, *, expected_live, observed_live, previewed_revision, previously_published=()):
    """Pure intent. Trusted authenticated history and atomic CAS still required.
    Nothing is written, uploaded, activated, or restored here.
    """
    if type(action) is not str or action not in ('publish','rollback'):
        raise ValueError('unknown action')
    live = _hex(observed_live)
    if _hex(expected_live) != live: raise ValueError('stale live revision')
    current = preview(draft, approved, billing_revision)
    target = current['revision']
    if _hex(previewed_revision) != target or target == live:
        raise ValueError('stale preview or unchanged')
    if action == 'rollback':
        if type(previously_published) not in (list, tuple) or len(previously_published)>100:
            raise ValueError('invalid history')
        history = tuple(_hex(x) for x in previously_published)
        if len(set(history)) != len(history) or target not in history:
            raise ValueError('not a unique previous published revision')
    return {'kind':'site-change-request','schema':1,'action':action,'expected_live':live,
            'target_revision':target,'billing_revision':current['content']['billing_revision'],
            'execution':'not-executed'}
