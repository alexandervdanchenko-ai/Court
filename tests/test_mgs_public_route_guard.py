"""Offline MGS public route and separate hearing-clock regressions."""
from pathlib import Path
from types import SimpleNamespace
import pytest
from courtmon import mosgorsud as MG, monitor, batch, sudrf

CARD="/mgs/services/cases/appeal-civil/details/fixture-card"
DOC="https://www.mos-gorsud.ru/mgs/cases/docs/content/fixture-doc"
def page(clock="14:55", head="Время"):
    return f"""<html><body><ul class="breadcrumb"><li>Московский городской суд</li></ul>
    <div class="card-sud"><div class="row"><span class="left">Номер дела</span><span class="right">33-1/2026</span></div></div>
    <li class="tablist__tab" data-tab="h">Судебные заседания</li>
    <li class="tablist__panel" data-tab="h"><table><thead><tr><th>Дата</th><th>{head}</th><th>Зал</th><th>Стадия</th></tr></thead>
    <tbody><tr><td>28.12.2026</td><td>{clock}</td><td>502</td><td>Судебное заседание</td></tr></tbody></table></li></body></html>"""

def test_exact_mobile_alias_and_identity():
    canonical="https://www.mos-gorsud.ru"+CARD
    for host in ("mos-gorsud.ru","www.mos-gorsud.ru","m.mos-gorsud.ru"):
        url="https://"+host+CARD+"?participant=fixture"
        assert MG.canonical_card_url(url)==canonical
        assert monitor._mos_link_key(url)==batch.case_key(canonical)==batch.case_key(url)
    for bad in ("https://mos-gorsud.ru.evil.invalid"+CARD,"https://evil-mos-gorsud.ru"+CARD,"https://x@mos-gorsud.ru"+CARD,"https://mos-gorsud.ru:443"+CARD,"https://foo.mos-gorsud.ru"+CARD):
        assert not MG.is_mos(bad)
        assert MG.canonical_card_url(bad) is None
        assert monitor._mos_link_key(bad) is None

def test_mobile_fetch_uses_pinned_canonical_route_and_drops_search_query():
    class Sess:
        def get(self,*a,**kw): raise AssertionError("unverified get prohibited")
        def get_exact(self,url,encoding):
            assert url=="https://www.mos-gorsud.ru"+CARD
            return page()
    c=MG.fetch_card(Sess(),"https://m.mos-gorsud.ru"+CARD+"?participant=fixture")
    assert c.url=="https://www.mos-gorsud.ru"+CARD and c.number=="33-1/2026"
    assert c.events[0].date=="28.12.2026" and c.events[0].time=="14:55"

@pytest.mark.parametrize("clock",["","00:00","14:55"])
def test_separate_time_preserves_blank_and_actual_midnight(clock):
    c=MG.parse_card(page(clock),"https://www.mos-gorsud.ru"+CARD)
    assert c.events[0].time==clock
    assert c.events[0].place=="зал 502"

class Resp:
    def __init__(self,url=DOC,status=200,history=()):
        self.url=url;self.status_code=status;self.history=history;self.headers={"Content-Type":"application/pdf","Content-Length":"4"}
    def __enter__(self):return self
    def __exit__(self,*a):pass
    def iter_content(self,n):yield b"%PDF"
class Sess:
    def __init__(self,resp):
        self.s=self;self.resp=resp;self.calls=[]
    def get(self,url,**kw):
        self.calls.append((url,kw));return self.resp

@pytest.mark.parametrize("url",["https://mos-gorsud.ru.evil.invalid/mgs/cases/docs/content/fixture-doc",DOC+"?token=fixture","https://x@www.mos-gorsud.ru/mgs/cases/docs/content/fixture-doc","http://127.0.0.1/fixture"])
def test_bad_document_never_fetched(url,tmp_path):
    sess=Sess(Resp())
    with pytest.raises(sudrf.SudrfError):MG.download_doc(sess,url,tmp_path,"fixture")
    assert not sess.calls and not list(tmp_path.iterdir())

@pytest.mark.parametrize("resp",[Resp("https://evil.invalid/doc"),Resp(DOC+"x"),Resp(DOC,302),Resp(DOC,200,history=[object()])])
def test_redirect_or_final_binding_mismatch_no_save(resp,tmp_path):
    sess=Sess(resp)
    with pytest.raises(sudrf.SudrfError):MG.download_doc(sess,DOC,tmp_path,"fixture")
    assert len(sess.calls)==1 and sess.calls[0][1]["allow_redirects"] is False
    assert not list(tmp_path.iterdir())

def test_exact_document_success(tmp_path):
    sess=Sess(Resp())
    out=MG.download_doc(sess,"https://m.mos-gorsud.ru/mgs/cases/docs/content/fixture-doc",tmp_path,"fixture")
    assert out.read_bytes()==b"%PDF" and sess.calls[0][0]==DOC

@pytest.mark.parametrize("final,redirected,valid",[(DOC,False,True),("https://evil.invalid/doc",False,False),(DOC,True,False)])
def test_browser_document_origin_no_redirect(monkeypatch,tmp_path,final,redirected,valid):
    import base64
    from contextlib import contextmanager
    from courtmon import gas,cdp
    seen=[]
    class Tab:
        def wait(self,*a):return True
        def eval(self,js,timeout):
            seen.append(js)
            return {"data":base64.b64encode(b"%PDF").decode(),"url":final,"redirected":redirected,"type":"application/pdf"}
    class Chrome:
        def __init__(self,*a):pass
        def running(self):return True
        @contextmanager
        def background_tab(self,url):
            assert url==MG.BASE+"/"
            yield Tab()
    monkeypatch.setattr(cdp,"Chrome",Chrome)
    monkeypatch.setattr(gas,"profile_dir",lambda:tmp_path)
    sess=Sess(Resp(DOC,404))
    if valid:
        assert MG.download_doc(sess,DOC,tmp_path,"fixture",port=9999).read_bytes()==b"%PDF"
    else:
        with pytest.raises(sudrf.SudrfError):MG.download_doc(sess,DOC,tmp_path,"fixture",port=9999)
        assert not list(tmp_path.iterdir())
    assert seen and "credentials: 'same-origin'" in seen[0] and "redirect: 'error'" in seen[0]

def test_browser_card_foreign_final_url_not_read(monkeypatch,tmp_path):
    from contextlib import contextmanager
    from courtmon import gas,cdp
    class Tab:
        def navigate(self,*a,**kw):pass
        def wait(self,*a):return True
        def eval(self,expr,timeout):
            assert expr=="location.href"
            return "https://evil.invalid"+CARD
    class Chrome:
        def __init__(self,*a):pass
        def running(self):return True
        @contextmanager
        def background_tab(self):yield Tab()
    monkeypatch.setattr(cdp,"Chrome",Chrome)
    monkeypatch.setattr(gas,"profile_dir",lambda:tmp_path)
    with pytest.raises(sudrf.SudrfError):MG._browser_html(9999,"https://www.mos-gorsud.ru"+CARD)

@pytest.mark.parametrize("final,status,valid",[("https://www.mos-gorsud.ru"+CARD,200,True),("https://evil.invalid"+CARD,200,False),("https://www.mos-gorsud.ru"+CARD+"x",200,False),("https://www.mos-gorsud.ru"+CARD,302,False)])
def test_pinned_http_response_identity(final,status,valid):
    requested="https://www.mos-gorsud.ru"+CARD
    class R:
        status_code=status
        url=final
        headers={}
        content=page().encode("utf-8")
    class HTTP:
        def get(self,url,**kw):
            assert url==requested and kw["allow_redirects"] is False
            return R()
    sess=sudrf.Session()
    sess.s=HTTP()
    if valid:
        assert "card-sud" in sess.get_exact(requested)
    else:
        with pytest.raises(sudrf.SudrfError):sess.get_exact(requested)
