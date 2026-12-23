"""Synthetic owned-process CDP tests; never launch a real browser or make HTTP calls."""
from pathlib import Path
from types import SimpleNamespace
import subprocess
import requests
import pytest
from courtmon import cdp as C, browser as B, pilot_courts as PC, build_config as CFG, paths

PUBLIC="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/10000000-0000-4000-8000-000000000001"

@pytest.fixture
def scope(tmp_path, monkeypatch):
    monkeypatch.setattr(CFG,"LOCAL_PILOT_BUILD",True,raising=False)
    monkeypatch.setattr(CFG,"DEFAULT_SERVER","https://127.0.0.1:18443")
    monkeypatch.setattr(paths,"app_dir",lambda:tmp_path)
    monkeypatch.setattr(C,"_pilot_process",None)
    def public(url):
        if url != PUBLIC:raise PC.PilotError("not public")
        return url
    # The companion public adapter owns its actual route matrix.
    monkeypatch.setattr(PC,"public_url",public,raising=False)
    monkeypatch.setattr(subprocess,"Popen",lambda *_a,**_k:pytest.fail("real process"))
    return tmp_path


def test_pilot_fixed_scope_and_no_foreign_http_ws(scope,monkeypatch):
    monkeypatch.setenv("COURTMON_BROWSER_STATE",str(scope/"foreign"))
    win=C.ChromeWindow(scope/"foreign",9223,"other.exe",("--no-sandbox",))
    assert win.profile==scope/"PublicCourtBrowser" and win.port==19444 and win.exe is None and win.extra_args==[]
    assert C.engine()=="chrome" and C.state_dir()==scope/"PublicCourtBrowserState"
    monkeypatch.setattr(requests,"Session",lambda:pytest.fail("no owned listener"))
    assert not win.running() and win.pages()==[] and not win.shutdown() and not C.close_idle()
    for ws in ("ws://127.0.0.1:9223/devtools/page/foo","ws://127.0.0.1:19444/devtools/page/foo","ws://example.invalid:19444/devtools/page/foo"):
        with pytest.raises(C.CdpError):C.Tab(ws)
    for url in ("https://example.invalid/","https://ej.sudrf.ru/","file:///C:/test","https://127.0.0.1:18443@evil.invalid/"):
        assert not B.open_url(url)
    monkeypatch.setattr(C,"_pilot_port_free",lambda:(_ for _ in ()).throw(C.CdpError("occupied")))
    with pytest.raises(C.CdpError,match="occupied"):win.launch(PUBLIC)


def test_pilot_listener_matches_exact_owned_pid_profile(scope,monkeypatch):
    import psutil
    pth=scope/"PublicCourtBrowser";pth.mkdir()
    exe=str(scope/"chrome.exe")
    fake=SimpleNamespace(pid=123,poll=lambda:None)
    cmd=[exe,"--remote-debugging-port=19444",f"--user-data-dir={pth}"]
    rec=SimpleNamespace(create_time=lambda:44.0,exe=lambda:exe,cmdline=lambda:cmd,
                        net_connections=lambda **_: [SimpleNamespace(status=psutil.CONN_LISTEN,laddr=SimpleNamespace(ip="127.0.0.1",port=19444))])
    monkeypatch.setattr(psutil,"Process",lambda pid:rec if pid==123 else pytest.fail("foreign process"))
    monkeypatch.setattr(C,"_pilot_process",(fake,44.0,exe,pth))
    assert C._pilot_owner()
    rec.create_time=lambda:55.0
    assert not C._pilot_owner()
    rec.create_time=lambda:44.0;cmd[-1]=f"--user-data-dir={scope/'foreign'}"
    assert not C._pilot_owner()
    cmd[-1]=f"--user-data-dir={pth}"
    rec.net_connections=lambda **_: [SimpleNamespace(status=psutil.CONN_LISTEN,laddr=SimpleNamespace(ip="0.0.0.0",port=19444))]
    assert not C._pilot_owner()


def test_pilot_http_no_proxy_redirect_and_ws_route(scope,monkeypatch):
    monkeypatch.setattr(C,"_pilot_owner",lambda **_:True)
    win=C.Chrome()
    class Session:
        trust_env=True
        def __enter__(self):return self
        def __exit__(self,*_):pass
        def get(self,url,**kw):
            assert not self.trust_env and kw["allow_redirects"] is False
            assert url=="http://127.0.0.1:19444/json/version"
            return SimpleNamespace(status_code=302)
    monkeypatch.setattr(requests,"Session",Session)
    assert not win.running()
    assert C._pilot_ws("ws://127.0.0.1:19444/devtools/page/Ab-12")
    with pytest.raises(C.CdpError):C._pilot_ws("ws://127.0.0.1:19444/devtools/page/Ab?redirect=1")
    assert C._pilot_url(PUBLIC)==PUBLIC
    with pytest.raises(C.CdpError):C._pilot_url("https://ej.sudrf.ru/")


def test_pilot_rejects_redirect_before_dom_script(scope,monkeypatch):
    monkeypatch.setattr(C,"_pilot_owner",lambda **_:True)
    t=object.__new__(C.Tab);t.target_id="a";t.key="chrome-19444";seen=[]
    def raw(method,**kw):
        seen.append((method,kw))
        return {"result":{"value":"https://ej.sudrf.ru/"}}
    monkeypatch.setattr(t,"_call_raw",raw)
    with pytest.raises(C.CdpError):t.call("Runtime.evaluate",expression="document.body.innerText")
    assert len(seen)==1 and seen[0][1]["expression"]=="location.href"
    with pytest.raises(C.CdpError):t.call("Page.navigate",url="https://example.invalid/")
    with pytest.raises(C.CdpError):t.call("Target.closeTarget",targetId="foreign")
    with pytest.raises(C.CdpError):t.call("Page.setDownloadBehavior",behavior="allow")
    assert len(seen)==1


def test_pilot_launch_timeout_terminates_only_exact_popen(scope,monkeypatch):
    import psutil
    exe=scope/"chrome.exe";exe.write_bytes(b"not executable synthetic")
    monkeypatch.setattr(B,"_candidates",lambda kind:[exe] if kind=="chrome" else [])
    monkeypatch.setattr(C,"_pilot_port_free",lambda:None)
    class Proc:
        pid=987
        code=None
        stopped=False
        def poll(self):return self.code
        def terminate(self):self.stopped=True;self.code=1
        def wait(self,timeout):return self.code
    proc=Proc();args=[]
    monkeypatch.setattr(subprocess,"Popen",lambda a,**_:args.extend(a) or proc)
    monkeypatch.setattr(psutil,"Process",lambda pid:SimpleNamespace(create_time=lambda:1.0) if pid==987 else pytest.fail("foreign PID"))
    monkeypatch.setattr(C,"_pilot_owner",lambda **_:False)
    clock=iter((0,2))
    monkeypatch.setattr(C.time,"monotonic",lambda:next(clock))
    win=C.Chrome()
    with pytest.raises(C.CdpError,match="timed out"):win.launch(PUBLIC,wait=1)
    assert proc.stopped and C._pilot_process is None
    assert "--remote-debugging-port=19444" in args and f"--user-data-dir={scope/'PublicCourtBrowser'}" in args
    assert "--no-sandbox" not in args and "--disable-sync" in args
