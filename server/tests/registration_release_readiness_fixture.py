"""Synthetic evidence structure checker only; not release authorization.
Never imported by app/startup. No DB, file, credential, network or deployment access.
"""
import hashlib
import json
import re
from admincenter import registration_contract_v2 as V2
from admincenter import public_free_registration as Public
HEX=re.compile(r'[0-9a-f]{64}\Z')
GIT=re.compile(r'[0-9a-f]{40}\Z')
REF=re.compile(r'[A-Za-z0-9._-]{8,128}\Z')
COMMON=frozenset(('terms-approved','privacy-approved','edge-reviewed','workers-accepted','mail-delivery','issuer-verified','backup-created','restore-rehearsed','owner-preserved','paid-staff-mobile-closed'))
FIELDS=frozenset(('gate','scope','subject','at','artifact','status','backup_artifact'))
MAX_AGE=86400 # synthetic test rule, not production policy
SCOPE='SYNTHETIC-EVIDENCE-STRUCTURE-ONLY; NO RELEASE AUTHORIZATION'

def _match(p,v): return type(v) is str and p.fullmatch(v) is not None

def binding(*, phase, commit, tree, artifact, environment, policy, release_refs):
    if type(phase) is not str or phase not in ('invite','public') or not all(_match(GIT,v) for v in (commit,tree)) or not all(_match(HEX,v) for v in (artifact,environment)) or type(policy) is not V2.ContractPolicy:
        raise ValueError('bad binding')
    policy.validate()
    if type(release_refs) is not tuple or len(release_refs)!=3 or not all(_match(REF,v) for v in release_refs) or len(set(release_refs))!=3: raise ValueError('bad refs')
    if phase=='public': Public.Release(True,*release_refs,policy).validate()
    body=[phase,commit,tree,artifact,environment,policy.terms_version,policy.terms_sha256,policy.privacy_notice_version,policy.privacy_notice_sha256,*release_refs]
    return hashlib.sha256(json.dumps(body,separators=(',',':'),ensure_ascii=True).encode('ascii')).hexdigest()

def check_fixture(*, phase, commit, tree, artifact, environment, policy, release_refs, terms_bytes, privacy_notice_bytes, now, receipts):
    errors=set()
    try:
        V2.documents(policy,terms_bytes=terms_bytes,privacy_notice_bytes=privacy_notice_bytes)
        subject=binding(phase=phase,commit=commit,tree=tree,artifact=artifact,environment=environment,policy=policy,release_refs=release_refs)
        if type(now) is not int or now<0 or type(receipts) not in (tuple,list) or len(receipts)>32: raise ValueError('bad input')
    except (ValueError,TypeError):
        return {'scope':SCOPE,'complete':False,'issues':['INVALID_BINDING_OR_DOCUMENTS']}
    required=COMMON | ({'pilot-consumed-verified'} if phase=='public' else set())
    found={}; digests=set()
    for r in receipts:
        if type(r) is not dict or set(r)!=FIELDS or type(r.get('gate')) is not str or r['gate'] not in required:
            errors.add('INVALID_RECEIPT'); continue
        g=r['gate']
        if g in found: errors.add('DUPLICATE:'+g); continue
        found[g]=r
        valid_digest=_match(HEX,r['artifact'])
        if (type(r['scope']) is not str or r['scope']!='synthetic-fixture-only' or type(r['subject']) is not str or r['subject']!=subject or type(r['status']) is not str or r['status']!='CHECKED' or type(r['at']) is not int or not 0<=r['at']<=now or not 0<=now-r['at']<=MAX_AGE or not valid_digest or (g=='restore-rehearsed' and not _match(HEX,r['backup_artifact'])) or (g!='restore-rehearsed' and r['backup_artifact'] is not None)):
            errors.add('INVALID:'+g)
        if valid_digest:
            if r['artifact'] in digests: errors.add('DUPLICATE_ARTIFACT')
            digests.add(r['artifact'])
    errors.update('MISSING:'+g for g in required-found.keys())
    if 'backup-created' in found and 'restore-rehearsed' in found:
        b,r=found['backup-created'],found['restore-rehearsed']
        if r['backup_artifact']!=b['artifact'] or type(r['at']) is not int or type(b['at']) is not int or r['at']<b['at'] or r['artifact']==b['artifact']: errors.add('RESTORE_BACKUP_LINK_MISMATCH')
    return {'scope':SCOPE,'complete':not errors,'issues':sorted(errors)}
