from types import SimpleNamespace
import pytest
from courtmon import sudrf, monitor, browser

HOST = "https://fixture.mo.sudrf.ru"
URL = HOST + "/modules.php?name=sud_delo&srv_num=1&name_op=case&case_id=123&case_uid=aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee&delo_id=1540005"
HTML = URL.replace("&", "&amp;")

def test_both_selectors_and_encoded_separators():
    assert sudrf.canonical_card_url(HTML) == URL
    assert sudrf.canonical_card_url(URL) == URL
    assert sudrf.is_card_url(HTML)
    key = monitor._sudrf_card_key(URL)
    assert key and monitor._sudrf_card_key(HTML) == key
    assert monitor._sudrf_card_key(URL.replace("case_id=123", "case_id=124")) != key
    assert monitor._sudrf_card_key(URL.replace("aaaaaaaa", "ffffffff")) != key
    assert sudrf.canonical_card_url(URL + "&case_id=124") is None
    assert sudrf.canonical_card_url(URL + "&case_uid=foo") is None
    assert sudrf.canonical_card_url(URL.replace(HOST, HOST + ".invalid")) is None
    assert sudrf.canonical_card_url(HOST + "/modules.php?name=sud_delo") is None

def test_fetch_and_browser_use_canonical_url(monkeypatch):
    fetched=[]
    monkeypatch.setattr(sudrf, "parse_card", lambda html,url: SimpleNamespace(url=url))
    session=SimpleNamespace(get=lambda url:(fetched.append(url),"fixture")[1])
    assert sudrf.fetch_card(session,HTML).url == URL
    assert fetched == [URL]
    monkeypatch.setattr(browser,"resolve",lambda db:("chrome.exe","fixture"))
    seen=[]
    monkeypatch.setattr(browser.subprocess,"Popen",lambda args,**kw:seen.append(args))
    assert browser.open_url(HTML)
    assert seen[-1][-1]==URL
    unrelated="https://example.invalid/path?q=one&amp;two=3"
    assert browser.open_url(unrelated)
    assert seen[-1][-1]==unrelated

def test_generic_redirect_denies_without_parsing(monkeypatch):
    session=sudrf.Session()
    monkeypatch.setattr(sudrf,"PAUSE",0)
    requested=[]
    def get(url,**kwargs):
        requested.append((url,kwargs))
        return SimpleNamespace(status_code=302,url=url,headers={"Location":HOST+"/modules.php?name=sud_delo"},content=b"")
    monkeypatch.setattr(session.s,"get",get)
    monkeypatch.setattr(sudrf,"parse_card",lambda *a:pytest.fail("redirect must not parse"))
    with pytest.raises(sudrf.SudrfError):
        sudrf.fetch_card(session,HTML)
    assert len(requested)==1 and requested[0][0]==URL and requested[0][1]["allow_redirects"] is False

def test_mismatched_response_card_denies(monkeypatch):
    session=sudrf.Session()
    monkeypatch.setattr(sudrf,"PAUSE",0)
    monkeypatch.setattr(session.s,"get",lambda *a,**kw:SimpleNamespace(status_code=200,url=URL.replace("case_id=123","case_id=124"),headers={},content=b"x"))
    monkeypatch.setattr(sudrf,"parse_card",lambda *a:pytest.fail("wrong card must not parse"))
    with pytest.raises(sudrf.SudrfError):
        sudrf.fetch_card(session,HTML)

def test_existing_saved_link_normalized_without_writing(monkeypatch):
    db=SimpleNamespace()
    assert monitor.resolve_card_url(None,db,{"url":HTML})==URL
    assert monitor._sudrf_card_identity("", "", HTML, SimpleNamespace(url=URL,uid="",number=""),resolved=False)

@pytest.mark.parametrize("host", [
    "https://fixture.mo.sudrf.ru",
    "https://fixture--twr.sudrf.ru",
    "https://fixture.spb.sudrf.ru",
    "https://fixture--ros.sudrf.ru",
])
def test_regional_canonicalization_and_narrow_markdown_escape(host):
    url=URL.replace(HOST,host)
    assert sudrf.canonical_card_url(url)==url
    assert sudrf.canonical_card_url(url.replace("&","&amp;"))==url
    assert sudrf.canonical_card_url(url.replace("&",r"\&amp;"))==url
    assert sudrf.canonical_card_url(url.replace("&",r"\&")) is None
    assert sudrf.canonical_card_url(url.replace("&","&amp;amp;")) is None
    assert sudrf.canonical_card_url(url.replace(host,host+".invalid")) is None

def test_region_court_optional_parameters_remain_exact():
    url=URL.replace("delo_id=1540005","delo_id=5")+"&new=5"
    html=url.replace("&","&amp;")
    assert sudrf.canonical_card_url(html)==url
    assert sudrf.card_url_variants(sudrf.canonical_card_url(html))==[url]
    key=sudrf.card_url_key(html)
    assert key[-2:]==("5","5")
    assert sudrf.card_url_key(url.replace("new=5","new=6"))!=key
    assert sudrf.card_url_key(url.replace("delo_id=5","delo_id=6"))!=key
    assert sudrf.card_url_key(url+"&new=6") is None

def test_ordinary_selected_case_on_redirect_never_applies(monkeypatch):
    session=sudrf.Session()
    monkeypatch.setattr(sudrf,"PAUSE",0)
    monkeypatch.setattr(session.s,"get",lambda *a,**kw:SimpleNamespace(status_code=302,url=URL,headers={},content=b""))
    monkeypatch.setattr(monitor,"apply_card",lambda *a,**kw:pytest.fail("wrong/absent card must never apply"))
    record={"url":HTML,"number":"2-100/2026","uid":"","notes":"unchanged"}
    before=dict(record)
    with pytest.raises(sudrf.SudrfError):
        monitor._ordinary_check(session,SimpleNamespace(),record,"sudrf")
    assert record==before

def test_conflicting_uid_preserved_with_existing_signed_commercial_fixture():
    # Reuse the already reviewed synthetic signed-permit fixture rather than
    # switching off the commercial license gate or mocking its admission.
    from test_generic_monitor_permit import GenericMonitor
    fixture=GenericMonitor(methodName="runTest")
    try:
        fixture.setUp()
        fixture.seed(HTML)
        expected="50RS0001-01-2027-000001-01"
        conflicting="50RS0002-01-2027-000002-02"
        fixture.db.update_case_fields(fixture.cid,uid=expected,notes="retain")
        before=dict(fixture.db.case(fixture.cid))
        fixture.replace(sudrf,"parse_card",lambda html,url:SimpleNamespace(url=url,uid=conflicting,number="2-100/2027"))
        fixture.replace(monitor,"apply_card",lambda *a,**kw:pytest.fail("conflicting UID must never apply"))
        with pytest.raises(sudrf.SudrfError):
            monitor.check_case(sudrf.Session(),fixture.db,fixture.db.case(fixture.cid))
        assert fixture.calls == [URL]
        assert dict(fixture.db.case(fixture.cid))==before
    finally:
        fixture.doCleanups()
