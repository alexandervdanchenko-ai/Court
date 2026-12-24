"""Offline P0 regression for KAD public PDF case/document/origin binding."""
import base64
from contextlib import contextmanager
import json

import pytest

from courtmon import arb, kad

CASE = "aaaa1111-2222-3333-4444-555566667777"
OTHER = "bbbb1111-2222-3333-4444-555566667777"
DOC = "cccc1111-2222-3333-4444-555566667777"
DOC2 = "dddd1111-2222-3333-4444-555566667777"
CARD = f"https://kad.arbitr.ru/Card/{CASE}"
VIEW = f"https://kad.arbitr.ru/Kad/PdfDocument/{CASE}/{DOC}/act.pdf"
DIRECT = VIEW.replace("/Kad/PdfDocument/", "/Document/Pdf/")
FOREIGN_CARD = DIRECT.replace(CASE, OTHER)
FOREIGN_DOC = DIRECT.replace(DOC, DOC2)
FOREIGN_ORIGIN = DIRECT.replace("kad.arbitr.ru", "evil.invalid")
PDF = b"%PDF-1.4\nfixture\n%%EOF\n"


def _event(marker, href):
    return (f'<div class="b-chrono-item" data-instance_id="inst" data-id="{marker}" data-date="01.01.2027">'
            '<div class="case-type">Определение</div><div class="b-case-result-text">Вопрос</div>'
            f'<a class="js-case-result-text--doc_link" href="{href}">PDF</a></div>')


def test_parser_never_registers_foreign_documents_and_keeps_chronology():
    header = ('<div class="b-case-header"><span class="js-case-header-case_num">А40-1/2027</span></div>'
              '<div class="b-chrono-item-header" data-id="inst"><div class="b-case-instance">'
              '<div class="l-col"><strong>Stage</strong></div><div class="instantion-name">Court</div></div>'
              f'<h2 class="b-case-result"><a href="{FOREIGN_CARD}">Result</a></h2></div>')
    html = header + '<div id="cm-chrono-all"><!-- cm-kad-chrono-complete -->' + (
        _event("row-marker", VIEW) + _event("alternate-marker", DIRECT) +
        _event("foreign-case", FOREIGN_CARD) + _event("foreign-origin", FOREIGN_ORIGIN)) + '</div>'
    html += (f'<div class="b-case-chrono-ed-item"><a class="b-case-chrono-ed-item-link" href="{FOREIGN_CARD}">PDF</a></div>'
             f'<div class="b-case-chrono-ed-item"><a class="b-case-chrono-ed-item-link" href="{FOREIGN_DOC}">PDF</a></div>')
    c = kad.parse_card(html, CARD)
    assert len(c.events) == 4  # document rejection does not discard chronology
    assert {a.ext_id for a in c.acts} == {DOC, DOC2}
    assert len(c.acts) == 2 and all(kad._act_identity(a.url) == (CASE,a.ext_id) for a in c.acts)
    assert not c.instances[0]["url"]
    assert not next(e for e in c.events if e.ext_id=="foreign-case").url
    assert not next(e for e in c.events if e.ext_id=="foreign-origin").url
    assert next(e for e in c.events if e.ext_id=="row-marker").url == VIEW


def test_viewer_links_only_observed_same_card_document_and_origin():
    valid = DIRECT + "?isAddStamp=True"
    other_valid = DIRECT + "?isAddStamp=False"
    links = [FOREIGN_CARD, FOREIGN_DOC, FOREIGN_ORIGIN, DIRECT.replace("https:", "http:"),
             DIRECT.replace("kad.arbitr.ru", "user@kad.arbitr.ru"),
             DIRECT.replace("https://", "//"), valid, valid, other_valid, DIRECT+"?extra=1"]
    html = "<html>" + "".join(f'<iframe src="{url}"></iframe>' for url in links) + "</html>"
    assert kad._pdf_links_in_html(html, VIEW) == [valid, other_valid]
    assert kad._pdf_links_in_html(html, None) == []
    assert kad._pdf_links_in_html("captcha "+html, VIEW) == []
    assert kad.pdf_candidates(VIEW) == [VIEW]
    assert kad.pdf_candidates(FOREIGN_ORIGIN) == []


class FakeTab:
    def __init__(self, response_url=DIRECT, redirected=False, data=PDF, size=None, error=None):
        self.response_url = response_url
        self.redirected = redirected
        self.data = data
        self.size = len(data) if size is None else size
        self.error = error
        self.calls = []
    def eval(self, js, timeout=None):
        if js.startswith(kad.FETCH_KEEP_JS):
            self.calls.append("fetch")
            if self.error is not None:
                return {"error":self.error}
            return {"head":base64.b64encode(self.data[:256]).decode(),"size":self.size,
                    "type":"application/pdf","url":self.response_url,"redirected":self.redirected}
        if js.startswith(kad.CHUNK_JS):
            self.calls.append("chunk")
            return base64.b64encode(self.data).decode()
        if js.startswith(kad.DROP_JS):
            self.calls.append("drop")
            return True
        raise AssertionError("Unexpected synthetic browser action")


@pytest.mark.parametrize("response_url,redirected",[(FOREIGN_CARD,False),(FOREIGN_DOC,False),
    (FOREIGN_ORIGIN,False),(DIRECT,True),(None,False)])
def test_wrong_or_redirected_response_never_writes_or_reads_chunks(tmp_path,response_url,redirected):
    dest=tmp_path/"existing.pdf"; dest.write_bytes(PDF)
    tab=FakeTab(response_url,redirected)
    path,why=kad._fetch_pdf_to(tab,DIRECT,dest)
    assert path is None and why
    assert tab.calls==["fetch","drop"] and dest.read_bytes()==PDF
    assert list(tmp_path.iterdir())==[dest]


def test_invalid_initial_url_never_reaches_browser(tmp_path):
    tab=FakeTab()
    assert kad._fetch_pdf_to(tab,FOREIGN_ORIGIN,tmp_path/"bad.pdf")[0] is None
    assert not tab.calls and not list(tmp_path.iterdir())


def test_valid_transfer_and_partial_preserve_existing_bytes(tmp_path):
    dest=tmp_path/"existing.pdf"; dest.write_bytes(PDF)
    tab=FakeTab(size=len(PDF)+5)
    assert kad._fetch_pdf_to(tab,DIRECT,dest)[0] is None
    assert dest.read_bytes()==PDF and list(tmp_path.iterdir())==[dest]
    good=FakeTab()
    path,why=kad._fetch_pdf_to(good,DIRECT,dest)
    assert path!=dest and path.read_bytes()==PDF and dest.read_bytes()==PDF and not why
    assert good.calls==["fetch","chunk","drop"]


def test_fetch_js_explicitly_forbids_redirect_and_cross_origin():
    assert "credentials: 'same-origin'" in kad.FETCH_KEEP_JS
    assert "redirect: 'error'" in kad.FETCH_KEEP_JS
    assert "location.origin !== expected.origin" in kad.FETCH_KEEP_JS
    assert "r.redirected" in kad.FETCH_KEEP_JS
    assert "total!==declared" in kad.FETCH_KEEP_JS


@pytest.fixture
def db(tmp_path,monkeypatch):
    from courtmon.db import Database
    from courtmon import paths
    monkeypatch.setattr(paths,"documents_dir",lambda:tmp_path)
    monkeypatch.setattr(paths,"cases_root",lambda:tmp_path/"cases")
    d=Database(tmp_path/"fixture.db")
    cid=d.save_case({"category":"Арбитражное дело","number":"А40-1/2027","court_id":None,"url":CARD,"monitored":1})
    yield d,cid
    d.conn.close()


@pytest.mark.parametrize("url,doc",[(FOREIGN_CARD,DOC),(FOREIGN_ORIGIN,DOC),(FOREIGN_DOC,DOC)])
def test_arb_invalid_case_or_document_rejected_before_analysis_download(db,monkeypatch,url,doc):
    d,cid=db;c=d.case(cid)
    d.add_arb_act(cid,doc,name="Existing",saved_path="old-fixture.pdf")
    def forbidden(*args,**kwargs):
        pytest.fail("unbound source must not enter analysis or downloading")
    monkeypatch.setattr(arb,"_act_text",forbidden)
    monkeypatch.setattr(kad,"download_act",forbidden)
    card=kad.ArbCard(url=CARD,card_id=CASE,acts=[kad.ArbAct(ext_id=doc,url=url)])
    analysis,appts,saved,changes=arb._analyze_acts(d,c,card,None,None)
    assert not analysis and not appts and not saved
    assert d.arb_acts(cid)[0]["saved_path"]=="old-fixture.pdf"
    assert changes  # explicit bounded error, not silent false success


def test_case_reassignment_during_check_cannot_download(db,monkeypatch):
    d,cid=db;c=d.case(cid)
    d.update_case_fields(cid,url=f"https://kad.arbitr.ru/Card/{OTHER}")
    monkeypatch.setattr(kad,"download_act",lambda *a,**k:pytest.fail("wrong case"))
    card=kad.ArbCard(url=CARD,card_id=CASE,acts=[kad.ArbAct(ext_id=DOC,url=VIEW)])
    assert not arb._analyze_acts(d,c,card,None,None)[2]


def test_download_viewer_fallback_never_guesses_or_changes_identity(tmp_path,monkeypatch):
    from courtmon import cdp, monitor
    class Browser:
        def running(self): return True
        @contextmanager
        def background_tab(self,*a): yield self
        def wait(self,*a):return True
    monkeypatch.setattr(cdp,"Chrome",lambda *a:Browser())
    monkeypatch.setattr("courtmon.gas.profile_dir",lambda:tmp_path)
    monkeypatch.setattr(monitor,"mark_downloaded",lambda *a:None)
    calls=[]
    def fake_fetch(_tab,url,dest,viewer=None):
        calls.append(url)
        if url==VIEW:
            assert viewer is not None
            viewer["html"]=f'<iframe src="{FOREIGN_CARD}"></iframe><iframe src="{DIRECT}"></iframe>'
            return None,"html"
        assert url==DIRECT
        dest.write_bytes(PDF)
        return dest,""
    monkeypatch.setattr(kad,"_fetch_pdf_to",fake_fetch)
    act=kad.ArbAct(ext_id=DOC,url=VIEW,name="fixture")
    out=kad.download_act(None,act,tmp_path,port=1)
    assert out.read_bytes()==PDF and calls==[VIEW,DIRECT]
    denied=kad.ArbAct(ext_id=DOC2,url=FOREIGN_DOC,name="denied")
    calls.clear()
    def deny(_tab,url,dest,viewer=None):
        calls.append(url)
        return None,"ответ сайта: 403"
    monkeypatch.setattr(kad,"_fetch_pdf_to",deny)
    with pytest.raises(kad.KadError):kad.download_act(None,denied,tmp_path,port=1)
    assert calls==[FOREIGN_DOC]
    with pytest.raises(kad.KadError):
        kad.download_act(None,kad.ArbAct(ext_id=DOC,url=FOREIGN_DOC),tmp_path,port=1)
    assert calls==[FOREIGN_DOC]


@pytest.mark.parametrize("known", [False, True])
def test_case_reassignment_during_pdf_transfer_preserves_records(db, monkeypatch, known):
    d,cid=db;c=d.case(cid)
    if known:
        d.add_arb_act(cid,DOC,name="Existing",saved_path="old-fixture.pdf")
    files=[]
    def download(_session,_act,folder,_port):
        path=folder/"approved-original.pdf"
        path.write_bytes(PDF)
        files.append(path)
        d.update_case_fields(cid,url=f"https://kad.arbitr.ru/Card/{OTHER}")
        return path
    monkeypatch.setattr(kad,"download_act",download)
    card=kad.ArbCard(url=CARD,card_id=CASE,acts=[kad.ArbAct(ext_id=DOC,url=VIEW)])
    with pytest.raises(kad.KadError,match="изменилось"):
        arb.apply_arb_card(d,c,card,None,None)
    assert d.case(cid)["url"].endswith(OTHER)
    assert not d.events(cid) and not d.arb_subcases(cid)
    records=d.arb_acts(cid)
    assert len(records)==int(known)
    if known:
        assert records[0]["saved_path"]=="old-fixture.pdf"
    assert len(files)==1 and files[0].read_bytes()==PDF
