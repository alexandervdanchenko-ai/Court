"""Source-only validator of normalized disposable Windows installer observations.

No registry, shortcut, filesystem, process, network or installer operations.
A passing record is consistency evidence, NOT proof the OS observations were
collected or the sandbox is disposable. Fixed b65210 synthetic fixture only.
"""
import json
import re
from datetime import datetime, timezone

SCHEMA="courtmonitor-installer-identity-evidence/1"
VID="0.69.3-b65210"
PERSONAL_ROOT=r"%LOCALAPPDATA%\CourtMonitor"
COMMERCIAL_ROOT=r"%LOCALAPPDATA%\CourtMonitor-commercial"
PERSONAL_KEY="{B7E3B2B4-7B4E-4C2E-9E3B-COURTMON54000}_is1"
COMMERCIAL_KEY="{B7E3B2B4-7B4E-4C2E-9E3B-COURTMONCOMM01}_is1"
PERSONAL_NAME="Мониторинг судебных дел"
COMMERCIAL_NAME="CourtMonitor — коммерческая версия"
PERSONAL_AUMID="Danchenko.CourtMonitor"
COMMERCIAL_AUMID="Danchenko.CourtMonitor.Commercial"
HEX=re.compile(r"[0-9a-f]{64}\Z",re.ASCII)
EXPIRES="2026-12-26T21:57:09Z"
ISSUED="2026-12-25T21:57:09Z"
ARTIFACT={
    "source":"3cc1d77f3e7f3ef5cf988cc91d8162be9308be39",
    "tree":"734f75890b64ced940727c7d88f661965e07e7e6",
    "setup_sha256":"5178b73d6ff5793e2a8e3bd593f74f784f41065b742a8018bd5d4f9a60c3068a",
    "setup_bytes":118937356,
    "package_sha256":"0a09134405a81d2c4d89165407257e307a10ead401d9b5a2d1126b7d83b253f6",
    "package_bytes":69410768,
    "manifest_sha256":"c79cac64453ff5d3147d47753eed3e3086cc21f17f85e3f98055db70b6725885",
    "launcher_sha256":"ad2eda5cf3bd510e5ef87c304e9df3ab5f575d132f44a0252a1436ae099cf8c2",
    "channel":"commercial-windows-x64","build":65210,"format":"courtmon-update/2",
    "synthetic_only":True,"authenticode_present":False,
}
REFUSALS=("personal_root_override","commercial_reparse_root","existing_commercial_install")
MAX_RECORD_BYTES=64*1024

class EvidenceError(ValueError):
    """Fixed diagnostic label; never includes submitted values or paths."""


def _check(condition,label):
    if not condition:raise EvidenceError(label)


def _keys(value,fields,label):
    _check(type(value) is dict and set(value)==set(fields),label)


def _strict_equal(a,b):
    # JSON bool == int in Python; require exact types recursively.
    if type(a) is not type(b):return False
    if type(a) is dict:return set(a)==set(b) and all(_strict_equal(a[k],b[k]) for k in a)
    if type(a) is list:return len(a)==len(b) and all(_strict_equal(x,y) for x,y in zip(a,b))
    return a==b


def _time(value):
    _check(type(value) is str and len(value)==20,"utc timestamp")
    try:
        t=datetime.strptime(value,"%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise EvidenceError("utc timestamp") from None
    _check(t.strftime("%Y-%m-%dT%H:%M:%SZ")==value,"utc timestamp")
    return t


def _digest(value):
    _check(type(value) is str and HEX.fullmatch(value) is not None,"sha256")
    return value


def _registration(key,root,name):
    return [{"scope":"HKCU","key":key,"display_name":name,"location":root}]


def _link(root,name,aumid):
    return [{"name":name+".lnk","target":root+r"\CourtMonitor.exe","aumid":aumid}]


def _file_map(records,names,label):
    _check(type(records) is list and len(records)==len(names),label)
    seen={}
    for entry in records:
        _keys(entry,("path","sha256","bytes"),label)
        p=entry["path"]
        _check(type(p) is str and p in names and p not in seen,label)
        _digest(entry["sha256"])
        _check(type(entry["bytes"]) is int and 0<entry["bytes"]<=1024*1024,label)
        seen[p]=(entry["sha256"],entry["bytes"])
    _check(set(seen)==set(names),label)
    return seen


def _personal(snapshot):
    _keys(snapshot,("root","root_present","reparse","registrations","start_links",
                  "desktop_links","run","sentinels","claude_fixture_sha256"),"personal schema")
    _check(snapshot["root"]==PERSONAL_ROOT and snapshot["root_present"] is True
           and snapshot["reparse"] is False,"personal root")
    _check(_strict_equal(snapshot["registrations"],_registration(PERSONAL_KEY,PERSONAL_ROOT,PERSONAL_NAME)),
           "personal registration")
    expected=_link(PERSONAL_ROOT,PERSONAL_NAME,PERSONAL_AUMID)
    _check(_strict_equal(snapshot["start_links"],expected),"personal start link")
    _check(_strict_equal(snapshot["desktop_links"],expected),"personal desktop link")
    _check(_strict_equal(snapshot["run"],{"CourtMonitor":'"'+PERSONAL_ROOT+r'\CourtMonitor.exe" --minimized'}),
           "personal Run")
    _file_map(snapshot["sentinels"],("CourtMonitor.exe","current","fixture-data.sqlite"),"personal sentinel")
    _digest(snapshot["claude_fixture_sha256"])


def _commercial(snapshot,phase):
    _keys(snapshot,("root","root_present","reparse","registrations","start_links","desktop_links","run",
          "launcher_sha256","current","previous","versions","trusted_versions","package_sha256",
          "manifest_sha256","runtime_extra","data_sentinels"),"commercial schema")
    _check(snapshot["root"]==COMMERCIAL_ROOT and snapshot["reparse"] is False,"commercial root")
    installed=phase=="installed"
    _check(snapshot["root_present"] is (phase!="before"),"commercial root presence")
    _check(_strict_equal(snapshot["registrations"],_registration(COMMERCIAL_KEY,COMMERCIAL_ROOT,COMMERCIAL_NAME) if installed else []),
           "commercial registration")
    _check(_strict_equal(snapshot["start_links"],_link(COMMERCIAL_ROOT,COMMERCIAL_NAME,COMMERCIAL_AUMID) if installed else []),
           "commercial start link")
    # Default task desktopicon unchecked and no commercial Run value created
    # by first install. This scenario does not exercise optional autostart.
    _check(_strict_equal(snapshot["desktop_links"],[]) and _strict_equal(snapshot["run"],{}),
           "unexpected commercial desktop/Run")
    expected_pointer="versions\\"+VID+r"\CourtMonitor-"+VID+".exe"
    expected={
        "launcher_sha256":ARTIFACT["launcher_sha256"] if installed else None,
        "current":expected_pointer if installed else None,"previous":None,
        "versions":[VID] if installed else [],"trusted_versions":[VID] if installed else [],
        "package_sha256":ARTIFACT["package_sha256"] if installed else None,
        "manifest_sha256":ARTIFACT["manifest_sha256"] if installed else None,
        "runtime_extra":[],
    }
    for k,v in expected.items():_check(_strict_equal(snapshot[k],v),"commercial runtime "+k)
    return _file_map(snapshot["data_sentinels"],
                     () if phase=="before" else ("fixture-data.sqlite",),"commercial data sentinel")


def validate(record):
    _keys(record,("schema","artifact","environment","phases","refusals"),"record schema")
    _check(record["schema"]==SCHEMA and _strict_equal(record["artifact"],ARTIFACT),"artifact identity")
    e=record["environment"]
    _keys(e,("disposable_windows_x64","external_network_off","no_real_account_or_data",
            "operator_authorized","fresh_commercial_root","started_utc","finished_utc"),"environment schema")
    for k in ("disposable_windows_x64","external_network_off","no_real_account_or_data",
              "operator_authorized","fresh_commercial_root"):
        _check(e[k] is True,"environment not admitted")
    start,end=_time(e["started_utc"]),_time(e["finished_utc"])
    _check(_time(ISSUED)<=start<=end<=_time(EXPIRES),"manifest validity window")
    phases=record["phases"]
    _keys(phases,("before","installed","uninstalled"),"phases schema")
    baseline=None;data=None
    for phase in ("before","installed","uninstalled"):
        snap=phases[phase];_keys(snap,("personal","commercial"),"phase schema")
        _personal(snap["personal"])
        if baseline is None:baseline=snap["personal"]
        else:_check(_strict_equal(snap["personal"],baseline),"personal state changed")
        observed=_commercial(snap["commercial"],phase)
        if phase=="installed":data=observed
        elif phase=="uninstalled":_check(observed==data,"commercial data changed")
    refusals=record["refusals"]
    _check(type(refusals) is list and len(refusals)==len(REFUSALS),"refusal matrix")
    seen=set()
    for r in refusals:
        _keys(r,("scenario","exit_nonzero","before_digest","after_digest"),"refusal schema")
        scenario=r["scenario"]
        _check(type(scenario) is str and scenario in REFUSALS and scenario not in seen,"refusal scenario")
        seen.add(scenario)
        _check(r["exit_nonzero"] is True and _digest(r["before_digest"])==_digest(r["after_digest"]),
               "refusal mutated fixture or did not refuse")
    return "synthetic_evidence_consistent_not_os_proof"


def parse_and_validate(raw):
    """Bounded raw JSON parser; caller supplies bytes, no file access."""
    _check(type(raw) is bytes and 0<len(raw)<=MAX_RECORD_BYTES,"record size")
    def unique(pairs):
        out={}
        for k,v in pairs:
            _check(k not in out,"duplicate JSON key");out[k]=v
        return out
    try:
        value=json.loads(raw.decode("utf-8"),object_pairs_hook=unique,
                         parse_constant=lambda _:(_ for _ in ()).throw(EvidenceError("invalid JSON number")))
    except EvidenceError:
        raise
    except (UnicodeError,ValueError,RecursionError):
        raise EvidenceError("invalid JSON") from None
    return validate(value)
