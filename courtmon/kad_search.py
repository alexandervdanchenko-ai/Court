"""Explicit public KAD case-number search, based on the observed desktop DOM.

This module is not wired to monitor scheduling, respondent watch, personal
accounts, document filing or a browser profile. Caller supplies a NEW temporary
tab. No CAPTCHA solving, retries of the submit action or arbitrary search.
Zero rows without a verified empty-state marker never means a case is absent.
"""
from dataclasses import dataclass
import json
import re
import time
from urllib.parse import urlsplit

ORIGIN = "https://kad.arbitr.ru"
HOME = ORIGIN + "/"
MAX_ROWS = 100
_NUMBER = re.compile(r"[АAаa] *([0-9]{2,3}) *- *([0-9]{1,10}) */ *([0-9]{2}|[0-9]{4})\Z")
_CARD_PATH = re.compile(
    r"/Card/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\Z"
)


@dataclass(frozen=True)
class CaseSearchQuery:
    number: str
    full_year: bool


@dataclass(frozen=True)
class CaseSearchMatch:
    number: str
    url: str


@dataclass(frozen=True)
class CaseSearchResult:
    status: str
    matches: tuple[CaseSearchMatch, ...] = ()
    observed_rows: int = 0


def parse_query(value):
    """Only a case number; a two-digit year is a search hint, not proof of identity."""
    if not isinstance(value, str) or not 1 <= len(value) <= 64 or any(ord(ch) < 32 for ch in value):
        return None
    m = _NUMBER.fullmatch(value.strip())
    if not m:
        return None
    code, serial, year = m.groups()
    if int(code) == 0 or int(serial) == 0 or (len(year) == 4 and not 1900 <= int(year) <= 2099):
        return None
    return CaseSearchQuery(f"А{code}-{serial}/{year}", len(year) == 4)


def official_card_url(raw):
    """No loose substring check, userinfo, query, redirect or arbitrary destination."""
    if not isinstance(raw, str) or len(raw) > 256 or any(ord(ch) < 33 for ch in raw):
        return None
    try:
        p = urlsplit(raw)
        match = _CARD_PATH.fullmatch(p.path)
        if (p.scheme != "https" or p.netloc != "kad.arbitr.ru" or p.username is not None or
                p.password is not None or p.port is not None or p.query or p.fragment or not match):
            return None
        return ORIGIN + "/Card/" + match.group(1).lower()
    except (ValueError, TypeError):
        return None


def _matches_number(expected, candidate):
    if not candidate or not candidate.full_year:
        return False
    if expected.full_year:
        return candidate.number == expected.number
    a, y = expected.number.rsplit("/", 1)
    b, yy = candidate.number.rsplit("/", 1)
    return a == b and yy[-2:] == y


# The live search page was inspected on 23 December 2026 in an independent
# EGO task space. These selectors are distinct from the existing Card READY_JS.
# Only booleans about field values leave the browser; no party/INN/name values,
# cookie, localStorage, hidden tokens, or raw result-page HTML are returned.
_COMMON = r"""
const visible = e => !!e && e.getClientRects().length > 0 &&
  getComputedStyle(e).visibility !== "hidden" && getComputedStyle(e).display !== "none";
const home = () => location.origin === "https://kad.arbitr.ru" && location.pathname === "/";
const challenge = () => Array.from(document.querySelectorAll(
  '.b-pravocaptcha-modal_wrapper,#captcha,.b-checking')).some(visible);
const fieldSelector = '#sug-cases input.g-ph';
const otherSelectors = ['#sug-participants textarea.g-ph','#sug-judges input.g-ph',
  'span[class*="b-combobox"] input.js-input.g-ph','#sug-dates label.from input','#sug-dates label.to input'];
const uniqueVisible = selector => {
  const found = Array.from(document.querySelectorAll(selector)).filter(visible);
  return found.length === 1 ? found[0] : null;
};
const blank = e => {
  const value = (e.value || '').trim();
  const placeholder = (e.getAttribute('placeholder') || e.getAttribute('data-placeholder') || '').trim();
  return !value || value === placeholder;
};
const form = () => {
  const field = uniqueVisible(fieldSelector);
  const others = otherSelectors.map(uniqueVisible);
  if (!field || others.some(e => !e)) return {state:'pending'};
  if (field.disabled || field.readOnly || !others.every(blank)) return {state:'not_ready'};
  return {state:'ready',field};
};
"""

FRESH_JS = "['about:blank','chrome://new-tab-page/','chrome://newtab/'].includes(location.href)"

PREPARE_JS = "(function(){" + _COMMON + r"""
if (!home()) return {state:location.href === 'about:blank' ? 'pending' : 'wrong_origin'};
if (challenge()) return {state:'manual_required'};
if (document.readyState !== 'complete') return {state:'pending'};
const controls = form();
if (controls.state !== 'ready') return {state:controls.state};
const field = controls.field;
if (!blank(field)) return {state:'not_ready'};
field.focus();
field.select();
return {state:'ready'};
})()"""


def submit_js(query):
    if not isinstance(query, CaseSearchQuery) or parse_query(query.number) != query:
        raise ValueError("Номер дела не принят")
    # JSON literal, not a selector or interpolated script from the user.
    expected = json.dumps(query.number, ensure_ascii=False)
    return "(function(){" + _COMMON + r"""
if (!home()) return {state:'wrong_origin'};
if (challenge()) return {state:'manual_required'};
const controls = form();
const field = controls.field;
const normalize = s => String(s || '').replace(/\s/g,'').replace(/^[AaАа]/,'А');
if (controls.state !== 'ready' || !field || normalize(field.value) !== normalize(""" + expected + r"""))
  return {state:'not_ready'};
const selector = 'div.b-button-container button,div.b-button-container a,'+
  'div.b-button-container input[type=submit],div.b-button-container [role=button]';
const buttons = [...new Set(document.querySelectorAll(selector))].filter(e => visible(e) &&
  !e.disabled && (e.innerText || e.value || e.textContent || '').trim() === 'Найти');
if (buttons.length !== 1) return {state:'not_ready'};
buttons[0].click();
return {state:'submitted'};
})()"""


SNAPSHOT_JS = "(function(){" + _COMMON + r"""
if (!home()) return {state:'wrong_origin',row_count:0,rows:[]};
if (challenge()) return {state:'manual_required',row_count:0,rows:[]};
const table = document.querySelector('#b-cases tbody');
if (!table) return {state:'pending',row_count:0,rows:[]};
const rows = Array.from(document.querySelectorAll('#b-cases tbody tr')).filter(visible);
if (rows.length > 100) return {state:'too_many',row_count:rows.length,rows:[]};
const numberOnly = value => {
  const t = String(value || '').trim();
  return /^[АAаa] *[0-9]{2,3} *- *[0-9]{1,10} *\/ *([0-9]{2}|[0-9]{4})$/.test(t) ? t : '';
};
const card = /^\/Card\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
return {state:'rows',row_count:rows.length,rows:rows.map(row => {
  const nums = row.querySelectorAll('td.num');
  const links = Array.from(row.querySelectorAll('a[href]')).flatMap(a => {
    try {
      const u = new URL(a.getAttribute('href'), location.origin);
      if (u.origin !== 'https://kad.arbitr.ru' || u.username || u.password ||
          u.search || u.hash || !card.test(u.pathname)) return [];
      return [{url:u.href,text:numberOnly(a.textContent)}];
    } catch { return []; }
  }).slice(0,9);
  return {num:nums.length === 1 ? numberOnly(nums[0].textContent) : '',links};
})};
})()"""


def _observation(snapshot, query):
    """Interpret only the minimal structural projection emitted by SNAPSHOT_JS."""
    if not isinstance(snapshot, dict):
        return CaseSearchResult("unavailable")
    state = snapshot.get("state")
    if state == "manual_required":
        return CaseSearchResult("manual_required")
    if state == "wrong_origin":
        return CaseSearchResult("unavailable")
    n = snapshot.get("row_count")
    rows = snapshot.get("rows")
    if type(n) is not int or n < 0 or not isinstance(rows, list):
        return CaseSearchResult("unconfirmed")
    if state == "too_many" or n > MAX_ROWS:
        return CaseSearchResult("unconfirmed", observed_rows=n)
    if state == "pending" and n == 0 and not rows:
        return CaseSearchResult("pending")
    if state != "rows" or len(rows) != n:
        return CaseSearchResult("unconfirmed", observed_rows=n)
    if not n:
        return CaseSearchResult("pending")
    found = {}
    uncertain = False
    for row in rows:
        if not isinstance(row, dict):
            uncertain = True
            continue
        num = parse_query(row.get("num"))
        links = row.get("links")
        if not isinstance(links, list) or len(links) > 8:
            if num is None or _matches_number(query, num) or not num.full_year:
                uncertain = True
            continue
        ids = {}
        numbers = {num.number} if num and num.full_year else set()
        hints = [num] if num and not num.full_year else []
        for link in links:
            if not isinstance(link, dict):
                continue
            url = official_card_url(link.get("url"))
            if not url:
                continue
            text_num = parse_query(link.get("text"))
            ids[url] = True
            if text_num and text_num.full_year:
                numbers.add(text_num.number)
            elif text_num:
                hints.append(text_num)
        matching = [number for number in numbers if _matches_number(query, parse_query(number))]
        if not matching:
            continue
        if len(numbers) != 1 or len(ids) != 1 or any(
                not _matches_number(hint,parse_query(matching[0])) for hint in hints):
            uncertain = True
            continue
        url = next(iter(ids))
        found[(matching[0],url)] = CaseSearchMatch(matching[0],url)
    matches = tuple(found.values())
    if len(matches) > 1 or (uncertain and matches):
        return CaseSearchResult("ambiguous",matches,n)
    if uncertain:
        return CaseSearchResult("unconfirmed",observed_rows=n)
    if len(matches) == 1:
        return CaseSearchResult("match" if query.full_year else "needs_confirmation",matches,n)
    return CaseSearchResult("unconfirmed",observed_rows=n)


def _signature(snapshot):
    """Compare only projected rows, never raw page or account data."""
    if not isinstance(snapshot, dict):
        return None
    return json.dumps(snapshot,ensure_ascii=False,sort_keys=True,separators=(",",":"))


class _SearchCancelled(Exception):
    pass


def search_case_number(tab, number, *, timeout_s=30, _clock=time.monotonic, _sleep=time.sleep,
                       _cancel=lambda:False):
    """Run one explicit search in a caller-owned fresh temporary tab.

    Uses documented cdp.Tab/EgoTab.call, with bounded individual CDP calls.
    An in-flight EGO bridge request has its own transport grace period; no
    further action starts after the client deadline. No retry submit, no
    automatic case creation/linking, no respondent watch scheduling.
    New caller handles closing its own tab.
    """
    query = parse_query(number)
    if not query or type(timeout_s) not in (int,float) or not 1 <= timeout_s <= 60:
        return CaseSearchResult("invalid_query")
    deadline = _clock() + timeout_s

    def remaining():
        return max(0, deadline - _clock())

    def call(method, **params):
        if _cancel():
            raise _SearchCancelled()
        left = remaining()
        if left <= 0:
            raise TimeoutError()
        return tab.call(method,timeout=max(0.1,min(8,left)),**params)

    def read(js):
        reply = call("Runtime.evaluate",expression=js,returnByValue=True,awaitPromise=False)
        if not isinstance(reply,dict) or reply.get("exceptionDetails"):
            return None
        return (reply.get("result") or {}).get("value")

    def rejected(result):
        state = result.get("state") if isinstance(result,dict) else None
        return CaseSearchResult("manual_required" if state=="manual_required" else "unavailable")

    try:
        # Guard against accidentally operating on a user's existing tab.
        if read(FRESH_JS) is not True:
            return CaseSearchResult("unavailable")
        call("Page.enable")
        navigation=call("Page.navigate",url=HOME)
        if not isinstance(navigation,dict) or navigation.get("errorText"):
            return CaseSearchResult("unavailable")
        while remaining()>0:
            prepared=read(PREPARE_JS)
            state=prepared.get("state") if isinstance(prepared,dict) else None
            if state=="ready":
                break
            if state!="pending":
                return rejected(prepared)
            _sleep(min(1,remaining()))
        else:
            return CaseSearchResult("unavailable")
        call("Input.insertText",text=query.number)
        before = read(SNAPSHOT_JS)
        initial = _observation(before,query)
        if initial.status in ("manual_required","unavailable"):
            return initial
        submitted = read(submit_js(query))
        if not isinstance(submitted,dict) or submitted.get("state") != "submitted":
            return rejected(submitted)
        baseline = _signature(before)
        baseline_matches = set(initial.matches)
        changed = False
        distinct_matches = False
        visible_empty = False
        last = CaseSearchResult("pending")
        while remaining() > 0:
            observed = read(SNAPSHOT_JS)
            if observed is None:
                return CaseSearchResult("unavailable")
            last = _observation(observed,query)
            if last.status in ("manual_required","unavailable"):
                return last
            if _signature(observed) != baseline:
                changed = True
            if set(last.matches) != baseline_matches and last.status in ("match","needs_confirmation","ambiguous"):
                distinct_matches = True
            if isinstance(observed,dict) and observed.get("state")=="rows" and observed.get("row_count")==0:
                visible_empty = True
                if baseline_matches:
                    distinct_matches = True
            # A stale exact row must actually disappear or its matching
            # identity set must change; unrelated row changes are not proof.
            if changed and distinct_matches and last.status in ("match","needs_confirmation","ambiguous"):
                return last
            if remaining() > 0:
                _sleep(min(1,remaining()))
        # No confirmed empty-state marker was observed live. A zero row count
        # can mean pending JavaScript, unavailable site or genuine no results.
        if _cancel():
            return CaseSearchResult("cancelled")
        if last.status=="pending" and last.observed_rows==0:
            return CaseSearchResult("empty_unconfirmed" if visible_empty else "pending_unconfirmed")
        return CaseSearchResult("unconfirmed",observed_rows=last.observed_rows)
    except _SearchCancelled:
        return CaseSearchResult("cancelled")
    except Exception:
        # Do not expose URLs, paths, input values or raw browser exceptions.
        return CaseSearchResult("unavailable")
