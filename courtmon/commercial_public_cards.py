"""Dormant reference commercial public-card schema 6. No DB/network/activation.
The future caller MUST authenticate new scoped grants and obtain a fresh parser
observation bound to the exact selected case and URL in the same transaction.
This module is a fixture contract, not authority to disclose anything.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
import hashlib
import hmac
import json
import re
from urllib.parse import parse_qsl,urlsplit,urlunsplit
from .public_case_details import project_details

SCHEMA=6
SCOPE="mobile_public_cards_read"
AAD_NAMESPACE="courtmon-commercial-public/6"
# Public URL allowlist extracted unchanged from personal 9121bf7 stable_lan_snapshot.py.
_UID=re.compile(r"[0-9]{2}[A-Z]{2}[0-9]{4}-[0-9]{2}-[0-9]{4}-[0-9]{6}-[0-9]{2}\Z")
_UUID=r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_DNS=r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_SUDRF_HOST=re.compile(r"(?:"+_DNS+r"\.)+sudrf\.ru\Z")
_SUDRF_private_hosts={"ej","ej2","lk","login","auth","esia","ejustice","cabinet"}
_MOS_PATH=re.compile(r"/(?:mgs|(?:rs|ms)/[a-z0-9-]{1,64})/services/cases/[a-z0-9-]{1,64}/details/"+_UUID+r"\Z")
_KAD_PATH=re.compile(r"/Card/"+_UUID+r"\Z")
_VS_PATH=re.compile(r"/lk/practice/claims/(?:"+_UUID+r"|[0-9]{1,20}(?:-[0-9]{1,20}){0,3})\Z")
def validate_public_uid(value):
    """Only a canonical public judicial UID; never infer or disclose other IDs."""
    return value if isinstance(value,str) and _UID.fullmatch(value) else None

def validate_public_case_url(value):
    """Pure syntactic allowlist based on stable 211 case-card parsers. No lookup.
    Returns canonical HTTPS URL or None; unknown/public-looking links do not
    qualify by host alone. The Android downloader must enforce same checks and
    reject all redirects. KS lookup has applicant FIO, intentionally omitted.
    """
    if (not isinstance(value,str) or not 1<=len(value)<=512
            or any(not 33<=ord(ch)<=126 for ch in value)
            or any(ch in value for ch in ("\\","%","#","@"))):
        return None
    try:
        p=urlsplit(value)
        host=p.hostname
        if p.scheme!="https" or not host or p.netloc.lower()!=host or p.username is not None or p.password is not None or p.port is not None:
            return None
    except (ValueError,TypeError):
        return None
    if host=="kad.arbitr.ru":
        allowed=not p.query and bool(_KAD_PATH.fullmatch(p.path))
    elif host in ("mos-gorsud.ru","www.mos-gorsud.ru"):
        allowed=not p.query and bool(_MOS_PATH.fullmatch(p.path))
    elif host in ("vsrf.ru","www.vsrf.ru"):
        allowed=not p.query and bool(_VS_PATH.fullmatch(p.path))
    elif (_SUDRF_HOST.fullmatch(host) and not (_SUDRF_private_hosts & set(host.removesuffix(".sudrf.ru").split(".")))
          and p.path=="/modules.php"):
        try:
            pairs=parse_qsl(p.query,keep_blank_values=True,strict_parsing=True,max_num_fields=12)
        except ValueError:
            return None
        q=dict(pairs)
        if len(q)!=len(pairs) or q.get("name")!="sud_delo" or q.get("name_op")!="case":
            return None
        refs=set(q)&{"case_id","case_uid","_uid"}
        if len(refs)!=1 or ("delo_id" in q and "_deloId" in q) or ("new" in q and "_new" in q):
            return None
        for key,val in q.items():
            if key in ("name","name_op"):
                continue
            if key=="case_id":
                valid=bool(re.fullmatch(r"[0-9]{1,20}",val)) and int(val)>0
            elif key in ("case_uid","_uid"):
                valid=bool(re.fullmatch(_UUID,val) or validate_public_uid(val))
            elif key in ("delo_id","_deloId","srv_num"):
                valid=bool(re.fullmatch(r"[0-9]{1,10}",val)) and int(val)>0
            elif key in ("new","_new"):
                valid=bool(re.fullmatch(r"[0-9]{1,10}",val))
            elif key=="_hideJudge":
                valid=val in ("0","1")
            else:
                valid=False
            if not valid:
                return None
        allowed=True
    else:
        allowed=False
    return urlunsplit(("https",host,p.path,p.query,"")) if allowed else None


class ProjectionError(ValueError): pass
@dataclass(frozen=True)
class Review:
    # Must be bound to a separate authenticated server grant in a future implementation.
    schema:int
    scope:str
    details_opt_in:bool
    selected:tuple[tuple[int,str],...]
    ref_key:bytes

@dataclass(frozen=True)
class PublicObservation:
    # Construct ONLY from a verified parser result, not legacy user-entered DB fields.
    source_url:str
    source_number:str
    snapshot_raw:str
    check_status:str
    last_checked:str
    last_ok:str
    events:tuple[dict,...]

def _check(rule, message):
    if not rule: raise ProjectionError(message)

def _clock(value):
    if not isinstance(value,str): return ""
    for pattern,fmt in ((r"\d{4}-\d{2}-\d{2}","%Y-%m-%d"),(r"\d{4}-\d{2}-\d{2} [0-2]\d:[0-5]\d","%Y-%m-%d %H:%M")):
        if re.fullmatch(pattern,value):
            try: return datetime.strptime(value,fmt).strftime(fmt)
            except ValueError: return ""
    return ""

def _field(value):
    if not isinstance(value,str) or len(value)>512 or any(ord(c)<32 or ord(c)==127 for c in value):
        raise ProjectionError("invalid base field")
    return value

def _number(value):
    return value.strip().casefold() if isinstance(value,str) else ""

def project(review, rows, observations):
    """Pure v6 case list fixture. Rows must be a bounded allowlisted projection.
    No conversion from v3, no account/transport; observation is explicit evidence.
    If no corroborating observation exists, return base fields only.
    """
    _check(isinstance(review,Review) and type(review.schema) is int and review.schema==SCHEMA
           and review.scope==SCOPE and review.details_opt_in is True,"separate details grant required")
    _check(isinstance(review.ref_key,bytes) and len(review.ref_key)==32,"grant-local ref key required")
    _check(bool(review.selected) and all(type(i) is int and i>0 and isinstance(stamp,str) and stamp for i,stamp in review.selected)
           and len(set(review.selected))==len(review.selected) and len({i for i,_ in review.selected})==len(review.selected),"unique explicit case selection required")
    by={}
    for row in rows:
        key=(row["id"],row["created_at"])
        _check(key not in by,"ambiguous row identity")
        by[key]=row
    _check(set(review.selected)<=set(by),"selected case deleted or replaced")
    out=[]
    for key in review.selected:
        row=by[key]
        case={k:_field(row[k]) for k in ("number","court_name","instance")}
        case["next_hearing"]=_clock(row["next_hearing"])
        # Stable pseudonym is scoped to the new grant; no row ID or raw timestamps leave desktop.
        message=json.dumps(key,separators=(",",":"),ensure_ascii=False).encode()
        case["case_ref"]=hmac.new(review.ref_key,b"courtmon-public-card/6:"+message,hashlib.sha256).hexdigest()
        obs=observations.get(key)
        link=validate_public_case_url(row.get("url"))
        if isinstance(obs,PublicObservation) and link and link==validate_public_case_url(obs.source_url) and _number(case["number"])==_number(obs.source_number):
            details=project_details(source_url=link,case_number=case["number"],next_hearing=case["next_hearing"],
                snapshot_raw=obs.snapshot_raw,check_status=obs.check_status,last_checked=obs.last_checked,last_ok=obs.last_ok,events=obs.events)
            # Known verified parser family only; no stale, ambiguous source or unknown provenance URL leakage.
            if details is not None:
                case["public_url"]=link
                case["details"]=details
                if case["next_hearing"].endswith(" 00:00") and details["hearing_time"] is None:
                    # No public event corroborates exact midnight: preserve date only.
                    case["next_hearing"]=case["next_hearing"][:10]
        out.append(case)
    return out
