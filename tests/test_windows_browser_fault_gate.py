"""Real Chromium/CDP + local synthetic server: no court sites or private user files."""
from datetime import datetime
import io
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import threading
from pathlib import Path
from unittest.mock import MagicMock,patch

import pytest
from pypdf import PdfWriter

from courtmon import arb,kad,cdp,arb_extract as AX,monitor as M,inbox as IB

CASE="aaaa1111-2222-3333-4444-555566667777"
DOC="bbbb1111-2222-3333-4444-555566667777"


@pytest.fixture
def local_site():
    writer=PdfWriter()
    writer.add_blank_page(width=100,height=100)
    output=io.BytesIO()
    writer.write(output)
    pdf=output.getvalue()
    state={"status":200,"requests":0}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*a):
            pass
        def do_GET(self):
            if self.path.startswith("/Document/Pdf/"):
                state["requests"]+=1
                status=state["status"]
                body=pdf if status==200 else b"synthetic error"
                ctype="application/pdf" if status==200 else "text/plain"
            else:
                status,body,ctype=200,b"<html><body>local fixture</body></html>","text/html"
            self.send_response(status)
            self.send_header("Content-Type",ctype)
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}",state,pdf
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(autouse=True)
def isolated_state(tmp_path,monkeypatch):
    monkeypatch.setenv("COURTMON_BROWSER_STATE",str(tmp_path/"browser-state"))


def _configure(browser,local_site,tmp_path,monkeypatch):
    base,state,pdf=local_site
    monkeypatch.setattr(kad,"BASE",base)
    monkeypatch.setattr("courtmon.gas.profile_dir",lambda:browser.profile)
    # Browser fixture has an explicit local executable and profile. Reuse that
    # exact running instance rather than launch the configured user browser.
    monkeypatch.setattr(cdp,"Chrome",lambda *a,**k:browser)
    url=f"{base}/Document/Pdf/{CASE}/{DOC}/synthetic.pdf"
    return base,state,pdf,kad.ArbAct(ext_id=DOC,name="Синтетический акт",date="01.01.2026",url=url)


def test_real_local_pdf_recheck_never_downloads_duplicate(browser,local_site,tmp_path,monkeypatch):
    base,state,pdf,act=_configure(browser,local_site,tmp_path,monkeypatch)
    before={p["id"] for p in browser.pages()}
    folder=tmp_path/"synthetic-acts"
    first=kad.download_act(None,act,folder,browser.port)
    # The cache must recover even without access to the browser.
    second=kad.download_act(None,act,folder,None)
    assert first==second and state["requests"]==1 and first.read_bytes()==pdf
    assert len(list(folder.glob("*.pdf")))==1 and not list(folder.glob("*.part"))
    assert {p["id"] for p in browser.pages()}==before


def test_real_local_503_retries_are_bounded_and_tabs_close(browser,local_site,tmp_path,monkeypatch):
    base,state,_pdf,act=_configure(browser,local_site,tmp_path,monkeypatch)
    state["status"]=503
    before={p["id"] for p in browser.pages()}
    db=MagicMock()
    settings={}
    db.get_setting.side_effect=lambda k,default="":settings.get(k,default)
    db.set_setting.side_effect=lambda k,v:settings.__setitem__(k,v)
    db.arb_act_known.return_value=False
    c={"id":1,"url":f"{base}/Card/{CASE}"}
    card=kad.ArbCard(url=c["url"],acts=[act])
    folder=tmp_path/"synthetic-acts"
    with patch.object(arb,"_arb_saved_path",return_value=""), \
         patch.object(arb,"_valid_saved",return_value=False), \
         patch.object(IB,"acts_dir",return_value=folder), \
         patch.object(arb,"_analysis_for",return_value=AX.ActAnalysis()):
        for _ in range(4):
            out,_,saved,_=arb._analyze_acts(db,c,card,None,browser.port)
            assert len(out)==1 and not saved
            assert {p["id"] for p in browser.pages()}==before
    assert state["requests"]==M.ACT_FAIL_LIMIT==3
    assert not list(folder.glob("*.pdf")) and not list(folder.glob("*.part"))
