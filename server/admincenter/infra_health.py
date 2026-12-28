from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape
from typing import Protocol
import re

COMPONENTS = ('web', 'account', 'database', 'mail', 'updates')
STATES = ('ok', 'degraded', 'unavailable', 'unknown')
BACKUP_STATES = ('ok', 'failed', 'unknown')
RELEASE_STATES = ('verified', 'pending', 'unknown')
MAX_AGE = 300

@dataclass(frozen=True)
class BackupPolicy:
    backup_max_age: int
    restore_test_max_age: int

class HealthAdapter(Protocol):
    def snapshot(self) -> dict: ...

@dataclass(frozen=True)
class Snapshot:
    observed_at: int
    services: tuple
    memory_pct: int | None
    disk_pct: int | None
    backup_state: str
    backup_at: int | None
    restore_test_at: int | None
    stable_version: str | None
    release_state: str
    freshness: str
    backup_freshness: str
    overall: str

def _fields(value, names):
    if type(value) is not dict or set(value) != set(names):
        raise ValueError('invalid health snapshot')

def _integer(value, lo, hi, optional=False):
    if optional and value is None:
        return None
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError('invalid health snapshot')
    return value

def _enum(value, allowed):
    if type(value) is not str or value not in allowed:
        raise ValueError('invalid health snapshot')
    return value

def validate_snapshot(raw, now, policy=None):
    _integer(now, 0, 253402300799)
    _fields(raw, ('schema', 'observed_at', 'services', 'memory_pct', 'disk_pct', 'backup', 'release'))
    _integer(raw['schema'], 1, 1)
    at = _integer(raw['observed_at'], 0, now)
    _fields(raw['services'], COMPONENTS)
    services = tuple((name, _enum(raw['services'][name], STATES)) for name in COMPONENTS)
    memory = _integer(raw['memory_pct'], 0, 100, True)
    disk = _integer(raw['disk_pct'], 0, 100, True)
    backup = raw['backup']
    _fields(backup, ('state', 'completed_at', 'restore_test_at'))
    bs = _enum(backup['state'], BACKUP_STATES)
    done = _integer(backup['completed_at'], 0, at, True)
    restore = _integer(backup['restore_test_at'], 0, at, True)
    if bs == 'ok' and done is None:
        raise ValueError('invalid health snapshot')
    rel = raw['release']
    _fields(rel, ('stable_version', 'state'))
    version = rel['stable_version']
    rs = _enum(rel['state'], RELEASE_STATES)
    if version is not None and (type(version) is not str or not re.fullmatch(r'(?:b[0-9]{1,9}|[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5})', version)):
        raise ValueError('invalid health snapshot')
    if rs == 'verified' and version is None:
        raise ValueError('invalid health snapshot')
    fresh = 'fresh' if now-at <= MAX_AGE else 'stale'
    backup_freshness = 'unknown'
    if policy is not None:
        if type(policy) is not BackupPolicy:
            raise ValueError('invalid backup policy')
        _integer(policy.backup_max_age, 1, 2**31-1)
        _integer(policy.restore_test_max_age, 1, 2**31-1)
        if done is not None and restore is not None:
            backup_freshness = 'fresh' if (now-done<=policy.backup_max_age and now-restore<=policy.restore_test_max_age) else 'stale'
    values = tuple(state for _, state in services)
    if fresh == 'stale': overall = 'unknown'
    elif 'unavailable' in values: overall = 'unavailable'
    elif 'degraded' in values or bs == 'failed' or backup_freshness=='stale' or any(n is not None and n >= 90 for n in (memory,disk)): overall = 'degraded'
    elif 'unknown' in values or None in (memory,disk,restore) or bs != 'ok' or rs != 'verified' or backup_freshness!='fresh': overall = 'unknown'
    else: overall = 'ok'
    return Snapshot(at,services,memory,disk,bs,done,restore,version,rs,fresh,backup_freshness,overall)

def collect(adapter: HealthAdapter, now, policy=None):
    try:
        return validate_snapshot(adapter.snapshot(), now, policy)
    except Exception:
        return None

def render(raw, now, policy=None):
    try:
        s = validate_snapshot(raw, now, policy)
    except (ValueError, TypeError):
        s = None
    return _render_validated(s)

def render_adapter(adapter, now, policy=None):
    return _render_validated(collect(adapter, now, policy))

def _render_validated(s):
    if s is None:
        return '<section><h2>Состояние инфраструктуры</h2><p>Данные недоступны</p></section>'
    if s.freshness != 'fresh':
        return '<section><h2>Состояние инфраструктуры</h2><p>Устаревшие данные. Текущий статус не подтверждён.</p></section>'
    titles = dict(web='Сайт', account='Кабинет', database='База данных', mail='Почта', updates='Обновления')
    states = dict(ok='Работает', degraded='Требуется внимание', unavailable='Недоступно', unknown='Нет подтверждения', failed='Ошибка', verified='Проверена', pending='Ожидает проверки')
    def row(label, value):
        return '<dt>'+escape(label)+'</dt><dd>'+escape(str(value) if value is not None else 'Нет данных')+'</dd>'
    def fmt_time(value):
        return datetime.fromtimestamp(value, tz=timezone.utc).isoformat(timespec='minutes') if value is not None else None
    rows = row('Общее состояние', states[s.overall])+row('Актуальность',fmt_time(s.observed_at))
    rows += ''.join(row(titles[n],states[v]) for n,v in s.services)
    rows += row('Память, %',s.memory_pct)+row('Диск, %',s.disk_pct)
    rows += row('Срок актуальности резервной копии и проверки восстановления', {'fresh':'В пределах политики','stale':'Просрочено','unknown':'Не подтверждён'}[s.backup_freshness])
    rows += row('Резервная копия',states[s.backup_state])+row('Последняя копия',fmt_time(s.backup_at))+row('Проверка восстановления',fmt_time(s.restore_test_at))
    rows += row('Стабильная версия',s.stable_version)+row('Проверка релиза',states[s.release_state])
    return '<section><h2>Состояние инфраструктуры</h2><dl>'+rows+'</dl></section>'
