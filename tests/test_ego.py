"""Браузер ego lite как основной исполнитель (0.67.2): выбор исполнителя, шаблон моста, вкладка через мост."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from courtmon import cdp, ego


class FakeBridge:
    """Имитация сценария-моста ego: те же команды и ответы, что у BRIDGE_JS."""

    def __init__(self, token="k"):
        self.token = token
        self.pages = [{"label": "p1", "url": "about:blank", "title": ""}]
        self.calls = []
        self.pending = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if q.get("token") != outer.token:
                    body = {"ok": False, "error": "нет доступа"}
                else:
                    try:
                        body = {"ok": True, "r": outer.handle(q)}
                    except Exception as ex:  # noqa
                        body = {"ok": False, "error": str(ex)}
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def handle(self, q):
        op = q["op"]
        if op == "ping":
            return {"space": 1}
        if op == "pages":
            return self.pages
        if op == "open":
            label = f"p{len(self.pages) + 1}" if q.get("fresh") else "p1"
            if label != "p1":
                self.pages.append({"label": label, "url": "", "title": ""})
            next(p for p in self.pages if p["label"] == label)["url"] = q.get("url") or "about:blank"
            return {"label": label}
        if op == "close":
            self.pages = [p for p in self.pages if p["label"] != q["label"]]
            return True
        if op == "events":
            ev, self.pending = self.pending, []
            return ev
        if op == "cdp":
            self.calls.append((q["label"], q["method"], q["params"]))
            if q["method"] == "Runtime.evaluate":
                expr = q["params"]["expression"]
                if "readyState" in expr:
                    return {"result": {"value": True}}
                if "boom" in expr:
                    return {"exceptionDetails": {"text": "boom"}}
                return {"result": {"value": 42}}
            if q["method"] == "Page.navigate":
                next(p for p in self.pages if p["label"] == q["label"])["url"] = q["params"]["url"]
                self.pending.append({"method": "Page.loadEventFired", "params": {}})
            return {}
        raise ValueError("неизвестная команда")

    def close(self):
        self.srv.shutdown()


@pytest.fixture
def bridge(tmp_path):
    b = FakeBridge()
    st = tmp_path / "bridge.json"
    st.write_text(json.dumps({"port": b.port, "token": b.token}), encoding="utf-8")
    yield b, st
    b.close()


def test_render_bridge_literals_only():
    js = ego.render_bridge(9300, 'a"b', "CourtMonitor", idle_ms=1000, state="C:\\x\\y.json")
    assert "const PORT = 9300;" in js
    assert 'const TOKEN = "a\\"b";' in js           # значение - литерал JSON, не код
    assert 'const STATE = "C:/x/y.json";' in js
    assert "__" + "PORT__" not in js and "__TOKEN__" not in js


def test_engine_choice(monkeypatch):
    monkeypatch.setattr(ego, "cli_path", lambda: "C:/ego-browser.exe")
    cdp.set_engine("ego")
    try:
        assert cdp.engine() == "ego"
        assert isinstance(cdp.Chrome(), ego.Ego)
        assert isinstance(cdp.Chrome(None, 9223, exe="/usr/bin/chrome"), cdp.ChromeWindow)   # проверки - окно Chrome
        cdp.set_engine("chrome")
        assert isinstance(cdp.Chrome(), cdp.ChromeWindow)
        cdp.set_engine("ego")
        monkeypatch.setattr(ego, "cli_path", lambda: None)                  # ego не установлен - окно Chrome
        assert cdp.engine() == "chrome"
    finally:
        cdp.set_engine(None)


def test_tab_through_bridge(bridge):
    b, st = bridge
    e = ego.Ego(state_file=st)
    assert e.running()
    t = e.tab("https://kad.arbitr.ru", "https://kad.arbitr.ru/Card/1")
    assert t.label == "p1" and b.pages[0]["url"] == "https://kad.arbitr.ru/Card/1"
    assert t.eval("1+1") == 42
    with pytest.raises(cdp.CdpError):
        t.eval("boom()")
    assert t.navigate("https://kad.arbitr.ru/Card/2")
    assert ("p1", "Page.navigate", {"url": "https://kad.arbitr.ru/Card/2"}) in b.calls
    assert t.wait_event("Page.loadEventFired", timeout=2)
    assert e.tab("https://kad.arbitr.ru").label == "p1"          # существующая вкладка программы
    with e.background_tab("https://mos-gorsud.ru/") as bt:
        assert bt.label == "p2"
        assert bt.call("Page.bringToFront") == {}
    assert [p["label"] for p in b.pages] == ["p1"]                # фоновая вкладка закрыта


def test_wrong_token_is_refused(bridge):
    b, st = bridge
    st.write_text(json.dumps({"port": b.port, "token": "чужой"}), encoding="utf-8")
    e = ego.Ego(state_file=st)
    assert not e.running()
    with pytest.raises(cdp.CdpError):
        e.rpc("pages")


def test_browser_choice_ego_falls_back_to_chrome(monkeypatch):
    from courtmon import browser
    monkeypatch.setattr(browser, "find", lambda k: "/usr/bin/chrome" if k == "chrome" else None)

    class DB:
        def get_setting(self, k, d=None):
            return {"browser": "ego"}.get(k, d)
    assert browser.resolve(DB()) == ("/usr/bin/chrome", "Google Chrome")
    assert browser._accepts_dashdash(r"C:\Program Files\Citro Labs\ego lite\Application\ego.exe")
