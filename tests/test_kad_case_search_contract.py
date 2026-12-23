"""Synthetic snapshot/transport contract, no real KAD query or browser."""
import json
from pathlib import Path
from courtmon import kad_search as ks

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "kad_search_dom.json").read_text(encoding="utf-8"))


class _Clock:
    def __init__(self):
        self.now=0.0
    def time(self):
        return self.now
    def sleep(self, seconds):
        self.now+=seconds


class _Tab:
    """Fake documented Tab/EgoTab.call CDP surface, not a network browser."""
    def __init__(self, snapshots, *, fresh=True, prepare="ready", submit="submitted"):
        self.snapshots=list(snapshots)
        self.fresh=fresh
        self.prepare=prepare
        self.submit=submit
        self.calls=[]
        self.inserted=[]
        self.submissions=0

    def call(self, method, timeout=60, **params):
        assert 0.1 <= timeout <= 8
        self.calls.append(method)
        if method=="Page.enable":
            return {}
        if method=="Page.navigate":
            assert params=={"url":ks.HOME}
            return {"frameId":"synthetic"}
        if method=="Input.insertText":
            self.inserted.append(params["text"])
            return {}
        assert method=="Runtime.evaluate" and params["returnByValue"] is True
        expression=params["expression"]
        if expression==ks.FRESH_JS:
            result=self.fresh
        elif expression==ks.PREPARE_JS:
            result={"state":self.prepare}
        elif expression==ks.SNAPSHOT_JS:
            result=self.snapshots.pop(0) if len(self.snapshots)>1 else self.snapshots[0]
        elif expression.startswith("(function(){") and "buttons[0].click()" in expression:
            self.submissions+=1
            result={"state":self.submit}
        else:
            raise AssertionError("unexpected script")
        return {"result":{"value":result}}


def _run(tab, query="A50-5568/2008", timeout=5):
    clock=_Clock()
    result=ks.search_case_number(tab,query,timeout_s=timeout,_clock=clock.time,_sleep=clock.sleep)
    assert clock.now <= timeout
    return result


def test_pending_then_exact_identity_and_single_submit():
    tab=_Tab([FIXTURE["empty"],FIXTURE["empty"],FIXTURE["match"]])
    result=_run(tab)
    assert result.status=="match"
    assert result.matches==(ks.CaseSearchMatch("А50-5568/2008",FIXTURE["match"]["rows"][0]["links"][0]["url"]),)
    assert tab.inserted==["А50-5568/2008"] and tab.submissions==1
    assert tab.calls.count("Page.navigate")==1


def test_zero_rows_not_absent_and_stale_preexisting_row_not_reused():
    empty=_Tab([FIXTURE["empty"]])
    assert _run(empty).status=="empty_unconfirmed"
    assert empty.submissions==1
    never_ready=_Tab([FIXTURE["pending"]])
    assert _run(never_ready).status=="pending_unconfirmed"
    stale=_Tab([FIXTURE["match"]])
    assert _run(stale).status=="unconfirmed" and stale.submissions==1
    unrelated_change={"state":"rows","row_count":2,"rows":FIXTURE["match"]["rows"]+FIXTURE["other"]["rows"]}
    still_stale=_Tab([FIXTURE["match"],unrelated_change])
    assert _run(still_stale).status=="unconfirmed"
    transitioned=_Tab([FIXTURE["match"],FIXTURE["empty"],FIXTURE["match"]])
    assert _run(transitioned).status=="match"
    unrelated=_Tab([FIXTURE["empty"],FIXTURE["other"]])
    assert _run(unrelated).status=="unconfirmed"


def test_short_year_needs_confirmation_and_unique_anchor_fallback():
    tab=_Tab([FIXTURE["empty"],FIXTURE["anchor_only"]])
    result=_run(tab,"А50-5568/08")
    assert result.status=="needs_confirmation"
    assert result.matches[0].number=="А50-5568/2008"
    assert tab.inserted==["А50-5568/08"] and tab.submissions==1
    exact=_Tab([FIXTURE["empty"],FIXTURE["anchor_only"]])
    assert _run(exact).status=="match"


def test_conflicting_multiple_or_untrusted_card_identity_not_bound():
    tab=_Tab([FIXTURE["empty"],FIXTURE["ambiguous"]])
    result=_run(tab)
    assert result.status=="ambiguous" and len(result.matches)==2
    for name in ("conflict","bad_link"):
        tab=_Tab([FIXTURE["empty"],FIXTURE[name]])
        result=_run(tab)
        assert result.status=="unconfirmed" and not result.matches
    for url in (
        "https://evil.invalid/Card/11111111-1111-1111-1111-111111111111",
        "https://kad.arbitr.ru@evil.invalid/Card/11111111-1111-1111-1111-111111111111",
        "https://kad.arbitr.ru/Card/11111111-1111-1111-1111-111111111111?token=synthetic",
        "https://kad.arbitr.ru/Card/11111111-1111-1111-1111-111111111111#x",
        "https://kad.arbitr.ru/Card/not-a-uuid",
    ):
        assert ks.official_card_url(url) is None


def test_no_navigation_of_existing_tab_or_submission_on_invalid_form_or_challenge():
    invalid=_Tab([FIXTURE["empty"]])
    assert _run(invalid,"synthetic arbitrary participant text").status=="invalid_query"
    assert not invalid.calls
    existing=_Tab([FIXTURE["empty"]],fresh=False)
    assert _run(existing).status=="unavailable"
    assert "Page.navigate" not in existing.calls and existing.submissions==0
    restored_filters=_Tab([FIXTURE["empty"]],prepare="not_ready")
    assert _run(restored_filters).status=="unavailable"
    assert not restored_filters.inserted and restored_filters.submissions==0
    challenge=_Tab([FIXTURE["empty"]],prepare="manual_required")
    assert _run(challenge).status=="manual_required"
    assert not challenge.inserted and challenge.submissions==0
    during=_Tab([FIXTURE["empty"],FIXTURE["manual"]])
    assert _run(during).status=="manual_required" and during.submissions==1


def test_projection_and_submit_scope_are_structural_only():
    assert "#sug-cases input.g-ph" in ks.PREPARE_JS
    assert "#sug-participants textarea.g-ph" in ks.PREPARE_JS
    assert "#sug-dates label.from input" in ks.PREPARE_JS
    assert "others.every(blank)" in ks.PREPARE_JS
    assert "#b-cases tbody tr" in ks.SNAPSHOT_JS and "td.num" in ks.SNAPSHOT_JS
    assert "numberOnly(a.textContent)" in ks.SNAPSHOT_JS
    assert "numberOnly(nums[0].textContent)" in ks.SNAPSHOT_JS
    assert "document.cookie" not in ks.SNAPSHOT_JS and "localStorage" not in ks.SNAPSHOT_JS
    assert "outerHTML" not in ks.SNAPSHOT_JS
    script=ks.submit_js(ks.parse_query("А50-5568/2008"))
    assert script.count("buttons[0].click()")==1
    assert "Найти" in script and "А50-5568/2008" in script
