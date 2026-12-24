"""Private, one-shot EGO task space for explicit public KAD searching."""
from pathlib import Path
import tempfile
import uuid
import shutil
import time

from . import kad_search as KS


def _blank(url):
    return url == "about:blank" or (isinstance(url,str) and url.startswith("chrome://new-tab-page"))


def run_owned_search(ticket, *, _factory=None, _tab=None, _handoff=None, _search=KS.search_case_number):
    """Never use the shared default state file; preserve ambiguous/user-controlled tasks.
    The browser profile is shared; no cookies, account endpoints, or private tabs are accessed.
    """
    if ticket.cancel.is_set():
        return KS.CaseSearchResult("cancelled")
    if _factory is None:
        from .ego import Ego, EgoTab
        from .cdp import handed_off_target
        _factory, _tab, _handoff = Ego, EgoTab, handed_off_target
    directory=Path(tempfile.mkdtemp(prefix="courtmon-kad-manual-"))
    space="CourtMonitor-KAD-search-"+uuid.uuid4().hex
    ego=None
    label=None
    ownership=None
    initial={}
    result=KS.CaseSearchResult("unavailable")
    try:
        ego=_factory(space=space,state_file=directory/"bridge.json")
        if not ego.launch("about:blank",wait=20):
            return result
        def owned():
            ping=ego.rpc("ping",timeout=3,_activity=False)
            return (isinstance(ping,dict) and ping.get("name")==space and
                    isinstance(ping.get("space"),str) and bool(ping["space"]) and
                    (ownership is None or ownership==ping["space"]))
        if not owned():
            return result
        ownership=ego.rpc("ping",timeout=3,_activity=False)["space"]
        if not owned():
            return result
        pages=ego.pages()
        if not isinstance(pages,list) or any(
                not p.get("id") or not _blank(p.get("url")) for p in pages):
            return result
        initial={p["id"]:p["url"] for p in pages}
        if len(initial)!=len(pages) or ticket.cancel.is_set():
            return KS.CaseSearchResult("cancelled" if ticket.cancel.is_set() else "unavailable")
        opened=ego.rpc("open",url="about:blank",fresh=True,timeout=10)
        label=opened.get("label") if isinstance(opened,dict) else None
        if not label or label in initial:
            return result
        current=ego.pages()
        if not owned() or {p.get("id") for p in current}!=set(initial)|{label} or not all(
                _blank(p.get("url")) and (p["id"]==label or p["url"]==initial[p["id"]]) for p in current):
            return result
        def cancelled():
            return ticket.cancel.is_set() or _handoff(ego.key,label)
        result=_search(_tab(ego,label),ticket.query.number,_cancel=cancelled)
        if cancelled():
            return KS.CaseSearchResult("cancelled")
        # Preserve on uncertain state, user handoff, failed/cancelled navigation
        # or challenge. The bridge's own focus/captcha-aware idle handling applies.
        if result.status not in ("match","needs_confirmation","ambiguous","empty_unconfirmed","pending_unconfirmed","unconfirmed"):
            return result
        if cancelled() or not owned():
            return result
        pages=ego.pages()
        if len(pages)!=len(initial)+1 or {p.get("id") for p in pages}!=set(initial)|{label}:
            return result
        if any(p["id"]!=label and (p["url"]!=initial[p["id"]] or _handoff(ego.key,p["id"])) for p in pages):
            return result
        # Never close a visibly focused tab or unknown page, even our own.
        state=_tab(ego,label).call("Runtime.evaluate",timeout=3,
            expression="location.origin === 'https://kad.arbitr.ru' && location.pathname === '/' && !document.hasFocus()",
            returnByValue=True)
        if state.get("exceptionDetails") or state.get("result",{}).get("value") is not True:
            return result
        if cancelled() or not owned():
            return result
        ego.rpc("close",label=label,timeout=5)
        pages=ego.pages()
        if (not owned() or any(p.get("id") not in initial or p.get("url")!=initial[p["id"]] or
                              _handoff(ego.key,p["id"]) for p in pages)):
            return result
        # Only the verified unique task's blank pages remain. Don't call shared
        # shutdown/finish. quit affects exactly this task-space bridge.
        ego.rpc("quit",timeout=5,_activity=False)
        # Preserve state if process has not exited, even after acknowledged quit.
        live=directory/"bridge-live.json"
        for _ in range(10):
            if not live.exists():
                shutil.rmtree(directory)
                break
            time.sleep(.2)
        return result
    except Exception:
        # Never log raw browser errors, paths, input, tokens or foreign page data.
        return result
