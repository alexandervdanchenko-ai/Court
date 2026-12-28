import re
WINDOW=30*24*60*60
LIMIT=10000
PLATFORMS=('windows','macos','linux','android','ios')
ARCHES=('x86','x64','arm64','armv7','universal')
CHANNELS=('development','internal','beta','stable')
OUTCOMES=('success','failed','rolled_back')
VERSION=re.compile(r'(?:b[0-9]{1,9}|[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}(?:-[a-z0-9]{1,12})?)')
IDENT=re.compile(r'[a-z0-9]{16,64}')
def _fields(row,names):
    if type(row) is not dict or set(row)!=set(names): raise ValueError('invalid update projection')
def _enum(value,allowed):
    if type(value) is not str or value not in allowed: raise ValueError('invalid update projection')
    return value
def _id(value):
    if type(value) is not str or not IDENT.fullmatch(value): raise ValueError('invalid update projection')
    return value
def _version(value,optional=False):
    if optional and value is None: return None
    if type(value) is not str or not VERSION.fullmatch(value): raise ValueError('invalid update projection')
    return value
def _time(value,now,optional=False):
    if optional and value is None: return None
    if type(value) is not int or not 0<=value<=now: raise ValueError('invalid update projection')
    return value
def _key(row):
    return (_enum(row['platform'],PLATFORMS),_enum(row['architecture'],ARCHES),_enum(row['channel'],CHANNELS))
def _rows(items):
    if type(items) not in (list,tuple) or len(items)>LIMIT: raise ValueError('invalid update projection')
    return items
def _installations(items,now):
    seen=set(); result=[]
    for r in _rows(items):
        _fields(r,('installation_id','platform','architecture','channel','installed_version','last_check','last_success','last_attempt_at','last_attempt_outcome'))
        ident=_id(r['installation_id']); key=_key(r)
        if ident in seen: raise ValueError('duplicate installation projection')
        seen.add(ident)
        v=_version(r['installed_version'],True)
        check=_time(r['last_check'],now,True); success=_time(r['last_success'],now,True)
        attempt_at=_time(r['last_attempt_at'],now,True); outcome=r['last_attempt_outcome']
        if (attempt_at is None)!=(outcome is None): raise ValueError('invalid update projection')
        if outcome is not None: _enum(outcome,OUTCOMES)
        result.append((key,v,check,success,attempt_at,outcome))
    return result
def purchaser_update_card(authorized_rows,now):
    _time(now,2**63-1)
    rows=_installations(authorized_rows,now)
    return [dict(platform=k[0],architecture=k[1],channel=k[2],installed_version=v,
                 last_check=check,last_success=success,last_attempt_at=attempt_at,
                 last_attempt_outcome=outcome,stale_or_unchecked=(check is None or check<=now-WINDOW))
            for k,v,check,success,attempt_at,outcome in rows]
def summary(targets,installations,attempts,now):
    _time(now,2**63-1)
    groups={}
    for row in _rows(targets):
        _fields(row,('platform','architecture','channel','version'))
        k=_key(row)
        if k in groups: raise ValueError('duplicate target projection')
        groups[k]=dict(platform=k[0],architecture=k[1],channel=k[2],version=_version(row['version']),observed=0,installed=0,unknown_version=0,stale_or_unchecked=0,fresh_observed=0,fresh_installed=0,fresh_installed_basis_points=None,last_observed_installed_basis_points=None,success_attempts=0,failed_attempts=0,rolled_back_attempts=0)
    for key,version,check,success,_,_ in _installations(installations,now):
        if key not in groups: raise ValueError('unmapped installation projection')
        g=groups[key];g['observed']+=1
        if check is None or check <= now-WINDOW: g['stale_or_unchecked']+=1
        else:
            g['fresh_observed']+=1
            if version==g['version']:g['fresh_installed']+=1
        if version is None:g['unknown_version']+=1
        elif version==g['version']:g['installed']+=1
    seen=set()
    for r in _rows(attempts):
        _fields(r,('attempt_id','platform','architecture','channel','target_version','finished_at','outcome'))
        aid=_id(r['attempt_id']);k=_key(r);version=_version(r['target_version']);at=_time(r['finished_at'],now);outcome=_enum(r['outcome'],OUTCOMES)
        if aid in seen: raise ValueError('duplicate attempt projection')
        seen.add(aid)
        if k in groups and groups[k]['version']==version and now-WINDOW<at<=now:
            groups[k][outcome+'_attempts']+=1
    for g in groups.values():
        if g['observed']:g['last_observed_installed_basis_points']=10000*g['installed']//g['observed']
        if g['fresh_observed']:g['fresh_installed_basis_points']=10000*g['fresh_installed']//g['fresh_observed']
    return dict(evaluated_at=now,window_seconds=WINDOW,denominator='observed_installations',groups=[groups[k] for k in sorted(groups)])
