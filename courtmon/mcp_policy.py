"""Commercial external MCP grants. Never trust confirmation inside tool args."""
import hashlib
import hmac
import json
import secrets
from contextlib import contextmanager

from . import license as LIC

SETTING="commercial_mcp_policy"
METADATA=frozenset(("list_cases","get_case","upcoming","list_changes","writs","hearing_plan","get_sums",
                    "find_court","list_gas_appeals","list_mos_lk","list_cases_page","case_records_page"))
DOCUMENTS=frozenset(("read_act","case_files","read_file","read_document","document_outline","read_section","case_parties",
                     "case_documents_page","read_case_document_page","read_case_document_bytes_page"))
CONSULTANT=frozenset(("consultant_search","consultant_open","consultant_article","consultant_contents","consultant_status"))
CATALOG=METADATA|DOCUMENTS|CONSULTANT


def _tag(db):
    try:
        raw=LIC._secure_account_token(db)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest() if raw else ""
    except Exception:
        return ""


def _current_record(db):
    try:
        data=json.loads(db.get_setting(SETTING,"") or "{}")
        tag=_tag(db)
        if (tag and isinstance(data,dict) and isinstance(data.get("session"),str)
                and hmac.compare_digest(tag,data["session"])
                and data.get("scope") in ("off","metadata","documents")
                and type(data.get("consultant")) is bool):
            return data
    except Exception:
        pass
    return None


def current(db):
    data = _current_record(db)
    return (data["scope"], data["consultant"]) if data else ("off",False)


def grant_generation(db):
    """Read trusted persisted permission generation without changing settings.

    Previous releases had no generation. A legacy grant is usable unchanged,
    but every successful explicit application rotates to a new generation.
    """
    data = _current_record(db)
    if not data:
        return None
    epoch = data.get("generation")
    if epoch is None:
        return "legacy:" + hashlib.sha256(json.dumps(data,sort_keys=True,separators=(",",":")).encode("utf-8")).hexdigest()
    if isinstance(epoch,str) and len(epoch)==32 and all(c in "0123456789abcdef" for c in epoch):
        return epoch
    return None


def set_policy(db,scope,consultant):
    if scope not in ("off","metadata","documents") or type(consultant) is not bool:
        raise ValueError("Некорректное разрешение MCP.")
    if scope=="off" and not consultant:
        db.set_setting(SETTING,"")
        return
    tag=_tag(db)
    if not tag:
        raise ValueError("Сначала войдите в личный кабинет программы.")
    db.set_setting(SETTING,json.dumps({"scope":scope,"consultant":consultant,"session":tag,"generation":secrets.token_hex(16)},separators=(",",":")))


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
