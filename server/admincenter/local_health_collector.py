from dataclasses import dataclass
from typing import Protocol
from . import infra_health as H
@dataclass(frozen=True, repr=False)
class Reading:
    observed_at:int
    value:object
@dataclass(frozen=True, repr=False)
class BackupEvidence:
    state:str
    completed_at:int|None
    restore_test_at:int|None
@dataclass(frozen=True, repr=False)
class ReleaseEvidence:
    version:str|None
    state:str
@dataclass(frozen=True, repr=False)
class LocalIndicators:
    web:Reading|None=None
    account:Reading|None=None
    database:Reading|None=None
    mail:Reading|None=None
    updates:Reading|None=None
    memory_pct:Reading|None=None
    disk_pct:Reading|None=None
    backup:Reading|None=None
    release:Reading|None=None
class LocalIndicatorSource(Protocol):
    def read_cached(self)->LocalIndicators: ...
def _fresh(reading,now):
    return type(reading) is Reading and type(reading.observed_at) is int and 0<=reading.observed_at<=now and now-reading.observed_at<=H.MAX_AGE
def _value(reading,now):return reading.value if _fresh(reading,now) else None
def _state(reading,now):
    val=_value(reading,now);return val if type(val) is str and val in H.STATES else 'unknown'
def _percent(reading,now):
    val=_value(reading,now);return val if type(val) is int and 0<=val<=100 else None
def _backup(reading,now):
    val=_value(reading,now);unknown=dict(state='unknown',completed_at=None,restore_test_at=None)
    if type(val) is not BackupEvidence or type(val.state) is not str or val.state not in H.BACKUP_STATES:return unknown
    if any(t is not None and (type(t) is not int or not 0<=t<=reading.observed_at) for t in (val.completed_at,val.restore_test_at)):return unknown
    if val.state=='ok' and val.completed_at is None:return unknown
    return dict(state=val.state,completed_at=val.completed_at,restore_test_at=val.restore_test_at)
def _release(reading,now):
    import re
    val=_value(reading,now);unknown=dict(stable_version=None,state='unknown')
    if type(val) is not ReleaseEvidence or type(val.state) is not str or val.state not in H.RELEASE_STATES:return unknown
    v=val.version
    if v is not None and (type(v) is not str or not re.fullmatch(r'(?:b[0-9]{1,9}|[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5})',v)):return unknown
    if val.state=='verified' and v is None:return unknown
    return dict(stable_version=v,state=val.state)
def disk_percent(total,used):
    if type(total) is not int or type(used) is not int or not 0<=used<=total or total<=0:return None
    return 100*used//total
class LocalHealthAdapter:
    def __init__(self,source:LocalIndicatorSource,clock):self._source,self._clock=source,clock
    def snapshot(self):
        now=self._clock()
        if type(now) is not int or not 0<=now<=253402300799:raise ValueError('invalid observation time')
        try:data=self._source.read_cached()
        except Exception:data=None
        if type(data) is not LocalIndicators:data=LocalIndicators()
        return dict(schema=1,observed_at=now,services={name:_state(getattr(data,name),now) for name in H.COMPONENTS},
                    memory_pct=_percent(data.memory_pct,now),disk_pct=_percent(data.disk_pct,now),
                    backup=_backup(data.backup,now),release=_release(data.release,now))
