"""Commercial external MCP grants. Never trust confirmation inside tool args."""
import hashlib
import hmac
import json
from contextlib import contextmanager

from . import license as LIC
from .pilot_integrations import active as pilot_active, notice as pilot_notice

SETTING="commercial_mcp_policy"
METADATA=frozenset(("list_cases","get_case","upcoming","list_changes","writs","hearing_plan","get_sums",
                    "find_court","list_gas_appeals","list_mos_lk"))
DOCUMENTS=frozenset(("read_act","case_files","read_file","read_document","document_outline","read_section","case_parties"))
CONSULTANT=frozenset(("consultant_search","consultant_open","consultant_article","consultant_contents","consultant_status"))
CATALOG=METADATA|DOCUMENTS|CONSULTANT


def _tag(db):
    try:
        raw=LIC._secure_account_token(db)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest() if raw else ""
    except Exception:
        return ""


def current(db):
    if pilot_active():
        return "off",False
    try:
        data=json.loads(db.get_setting(SETTING,"") or "{}")
        tag=_tag(db)
        if (tag and isinstance(data,dict) and isinstance(data.get("session"),str)
                and hmac.compare_digest(tag,data["session"])
                and data.get("scope") in ("off","metadata","documents")
                and type(data.get("consultant")) is bool):
            return data["scope"],data["consultant"]
    except Exception:
        pass
    return "off",False


def set_policy(db,scope,consultant):
    if pilot_active():
        raise ValueError(pilot_notice("Разрешения MCP"))
    if scope not in ("off","metadata","documents") or type(consultant) is not bool:
        raise ValueError("Некорректное разрешение MCP.")
    if scope=="off" and not consultant:
        db.set_setting(SETTING,"")
        return
    tag=_tag(db)
    if not tag:
        raise ValueError("Сначала войдите в личный кабинет программы.")
    db.set_setting(SETTING,json.dumps({"scope":scope,"consultant":consultant,"session":tag},separators=(",",":")))


def allowed(db,name,args):
    if not isinstance(name,str) or name not in CATALOG or not isinstance(args,dict):
        return False
    scope,consultant=current(db)
    if name in CONSULTANT:
        return consultant
    if name=="case_parties" and args.get("import_from_site") not in (None,False):
        return False
    if name=="list_changes" and args.get("technical") not in (None,False):
        return False
    if name in DOCUMENTS:
        return scope=="documents"
    return scope in ("metadata","documents")


@contextmanager
def readonly(db):
    """Defense in depth for the handler's SQLite connection; restore on exit."""
    con=db.conn
    prior=con.execute("PRAGMA query_only").fetchone()[0]
    con.execute("PRAGMA query_only=ON")
    try:
        yield
    finally:
        con.execute("PRAGMA query_only="+("ON" if prior else "OFF"))
