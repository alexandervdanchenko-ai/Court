"""Opt-in real CDP/Chromium acceptance on two disposable loopback HTTP origins.
Set COURTMON_RUN_NATIVE_AUTH_FIXTURE=1, COURTMON_AUTH_FIXTURE_CHROME to a verified
Chrome executable, and COURTMON_AUTH_FIXTURE_ROOT to an existing test directory.
Never starts the application's configured browser or persistent profile.
All non-loopback HTTP proxy requests are denied, DNS resolution is disabled
in this process only, and the fixture contains no external network requests.
"""
import contextlib
import http.server
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.request import build_opener, ProxyHandler

from courtmon import gas, moslk
from courtmon.cdp import Tab

CFG = {"login": "fixture-user", "password": "fixture-password", "totp": "fixture-key",
       "mos_role": "Юридическое лицо"}
PWD = """<html><body><input id="login"><input type="password" id="password">
<button class="plain-button" onclick="window.submitted=true;if(login.value==='fixture-user'&&password.value==='fixture-password')location='/otp'">Войти</button>
<script>window.submitted=false</script></body></html>"""
OTP = """<html><body><div id="codes"></div><script>
for(let n=0;n<6;n++){const e=document.createElement('input');e.type='text';e.autocomplete='one-time-code';e.maxLength=1;
e.addEventListener('input',()=>{let code=Array.from(document.querySelectorAll('input')).map(x=>x.value).join('');
if(code==='123456')location='/done'});document.querySelector('#codes').append(e)}
</script></body></html>"""
ROLE_ONE = '<a class="role-choice__item" href="/lk/home?role=1">Частное лицо Учебная запись</a>'
ROLE_FIRM = '<a class="role-choice__item" href="/lk/home?role=3">Юридическое лицо ООО «Учебное»</a>'
ROLE_OTHER = '<a class="role-choice__item" href="/lk/home?role=3">Юридическое лицо ООО «Второе»</a>'
DONE = '<html><body><li id="logout-link"><a href="/lk/logout">Выход</a></li></body></html>'


class LocalServer:
    def __init__(self, pages):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(handler):
                # Absolute-form requests indicate a proxy attempt: never forward.
                path = handler.path.split("?", 1)[0]
                body = pages.get(path)
                if body is None or handler.path.startswith(("http://", "https://")):
                    handler.send_error(403)
                    return
                raw = body.encode("utf-8")
                handler.send_response(200)
                handler.send_header("Content-Type", "text/html; charset=utf-8")
                handler.send_header("Content-Length", str(len(raw)))
                handler.end_headers()
                handler.wfile.write(raw)
            def do_CONNECT(handler):
                handler.send_error(403)
            def do_POST(handler):
                handler.send_error(403)
            def log_message(handler, *args):
                pass
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def origin(self):
        return "http://127.0.0.1:" + str(self.server.server_address[1])

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


class OwnBrowser:
    def __init__(self, exe, root, proxy):
        self.profile = Path(tempfile.mkdtemp(prefix="auth-fixture-", dir=root))
        self.proc = None
        self.browser_ws = None
        self.port = None
        args = [exe, "--headless=new", "--disable-gpu",
                "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
                "--user-data-dir=" + str(self.profile), "--no-first-run", "--no-default-browser-check",
                "--disable-background-networking", "--disable-component-update", "--disable-sync",
                "--disable-default-apps", "--disable-domain-reliability", "--metrics-recording-only",
                "--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                "--disable-features=MediaRouter,OptimizationHints,AutofillServerCommunication,DnsOverHttps",
                "--proxy-server=" + proxy, "--proxy-bypass-list=127.0.0.1;localhost",
                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1", "about:blank"]
        try:
            self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, close_fds=True)
            print("Owned PID/profile:", self.proc.pid, self.profile, flush=True)
            active = self.profile / "DevToolsActivePort"
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    raise RuntimeError("Owned Chrome exited before DevTools")
                if active.exists():
                    lines = active.read_text(encoding="utf-8").splitlines()
                    if len(lines) >= 2 and lines[0].isdigit() and lines[1].startswith("/devtools/browser/"):
                        self.port = int(lines[0])
                        self.browser_ws = "ws://127.0.0.1:" + str(self.port) + lines[1]
                        self.version = self.json("/json/version")
                        if self.version["webSocketDebuggerUrl"] != self.browser_ws:
                            raise RuntimeError("DevTools endpoint mismatch")
                        break
                time.sleep(0.1)
            else:
                raise RuntimeError("Owned Chrome DevTools unavailable")
        except Exception:
            self.close()
            raise

    def json(self, path):
        with build_opener(ProxyHandler({})).open("http://127.0.0.1:" + str(self.port) + path, timeout=5) as r:
            return json.load(r)

    def tab(self):
        pages = [p for p in self.json("/json/list") if p.get("type") == "page"]
        if len(pages) != 1:
            raise RuntimeError("Unexpected owned fixture tabs")
        return Tab(pages[0]["webSocketDebuggerUrl"], timeout=10, activity=False)

    def close(self):
        if self.proc is None:
            return
        if self.browser_ws:
            with contextlib.suppress(Exception):
                with Tab(self.browser_ws, timeout=5, activity=False) as t:
                    t.call("Browser.close", timeout=5)
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.terminate()  # only this exact Popen handle, no process-name kill
            self.proc.wait(timeout=5)


@unittest.skipUnless(os.environ.get("COURTMON_RUN_NATIVE_AUTH_FIXTURE") == "1", "explicit disposable Chromium gate")
class ActualAuthBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        exe = Path(os.environ["COURTMON_AUTH_FIXTURE_CHROME"])
        root = Path(os.environ["COURTMON_AUTH_FIXTURE_ROOT"])
        if not exe.is_file() or not root.is_dir():
            raise RuntimeError("Explicit fixture paths required")
        cls.foreign = LocalServer({"/password": PWD, "/otp": OTP, "/done": DONE})
        cls.addClassCleanup(cls.foreign.close)
        cls.trusted = LocalServer({
            "/password": PWD, "/otp": OTP, "/done": DONE, "/lk/home": DONE,
            "/role": ROLE_ONE + ROLE_FIRM, "/ambiguous": ROLE_ONE + ROLE_FIRM + ROLE_OTHER,
            "/foreign-role": ROLE_ONE + ROLE_FIRM.replace('href="/lk/home?role=3"',
                                            'href="' + cls.foreign.origin + '/done"'),
        })
        cls.addClassCleanup(cls.trusted.close)
        cls.proxy = LocalServer({})
        cls.addClassCleanup(cls.proxy.close)
        cls.browser = OwnBrowser(str(exe), str(root), cls.proxy.origin)
        cls.addClassCleanup(cls.browser.close)
        print("Owned Chromium fixture:", cls.browser.version.get("Browser", "unknown"), flush=True)

    def setUp(self):
        self.tab = self.browser.tab()
        self.addCleanup(self.tab.close)
        self.patches = [
            patch.object(gas, "ESIA", self.trusted.origin),
            patch.object(gas, "EJ", self.trusted.origin),
            patch.object(gas, "totp", return_value="123456"),
            patch.object(moslk, "_MOS_ORIGINS", frozenset({self.trusted.origin})),
            patch.object(moslk, "_handoff_login"),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def go(self, origin, path):
        self.tab.call("Page.enable", timeout=5)
        result = self.tab.call("Page.navigate", url=origin + path, timeout=10)
        self.assertNotIn("errorText", result, result)
        self.assertTrue(self.tab.wait("location.href === " + json.dumps(origin + path) +
                                      " && document.readyState === 'complete'", timeout=5),
                        self.tab.eval("[location.href,document.title]"))

    def role_login(self, tab=None):
        logged = "location.origin === " + json.dumps(self.trusted.origin) + " && !!document.querySelector('#logout-link')"
        return moslk.login(tab or self.tab, CFG, timeout=8, logged_js=logged,
                           login_url=self.trusted.origin + "/role")

    def test_password_and_six_digit_otp_in_actual_browser(self):
        self.go(self.trusted.origin, "/password")
        ok, msg = gas.login_loop(self.tab, CFG, timeout=12, start_url=self.trusted.origin + "/password")
        self.assertTrue(ok, msg)
        self.assertEqual(self.tab.eval("location.pathname"), "/done")

    def test_foreign_password_never_filled_or_submitted(self):
        self.go(self.foreign.origin, "/password")
        self.assertFalse(gas.login_loop(self.tab, CFG, timeout=4)[0])
        self.assertEqual(self.tab.eval("[login.value,password.value,window.submitted]"), ["", "", False])
        self.assertFalse(gas._credential_input(self.tab, "#password", "fixture-password"))
        self.assertFalse(gas._origin_click(self.tab, "button", "Войти", self.trusted.origin))
        self.assertEqual(self.tab.eval("[login.value,password.value,window.submitted]"), ["", "", False])

    def test_foreign_otp_never_filled(self):
        self.go(self.foreign.origin, "/otp")
        self.assertFalse(gas.login_loop(self.tab, CFG, timeout=4)[0])
        self.assertEqual(self.tab.eval("Array.from(document.querySelectorAll('input')).map(x=>x.value)"), [""] * 6)

    def test_actual_stale_object_after_navigation(self):
        self.go(self.trusted.origin, "/password")
        real_call = self.tab.call
        did = []
        def redirected(method, **params):
            result = real_call(method, **params)
            if method == "Runtime.evaluate" and not params.get("returnByValue") and not did:
                self.assertTrue(result["result"].get("objectId"))
                did.append(True)
                self.go(self.foreign.origin, "/password")
            return result
        with patch.object(self.tab, "call", side_effect=redirected):
            self.assertFalse(gas._credential_input(self.tab, "#password", "fixture-password"))
        self.assertEqual(did, [True])
        self.assertEqual(self.tab.eval("[login.value,password.value,window.submitted]"), ["", "", False])

    def test_real_role_unique_and_exact(self):
        self.go(self.trusted.origin, "/role")
        ok, msg = self.role_login()
        self.assertTrue(ok, msg)
        self.assertEqual(self.tab.eval("location.search"), "?role=3")

    def test_real_role_ambiguous_no_navigation(self):
        self.go(self.trusted.origin, "/ambiguous")
        self.assertFalse(self.role_login()[0])
        self.assertEqual(self.tab.eval("location.pathname"), "/ambiguous")

    def test_real_foreign_role_href_no_navigation(self):
        self.go(self.trusted.origin, "/foreign-role")
        self.assertFalse(self.role_login()[0])
        self.assertEqual(self.tab.eval("location.pathname"), "/foreign-role")

    def test_real_stale_role_list_no_navigation(self):
        self.go(self.trusted.origin, "/role")
        real_eval = self.tab.eval
        did = []
        def changed(expr, *args, **kwargs):
            result = real_eval(expr, *args, **kwargs)
            if expr == moslk.ROLES_JS and not did:
                did.append(True)
                real_eval("document.body.insertAdjacentHTML('beforeend'," + json.dumps(ROLE_OTHER) + ")")
            return result
        with patch.object(self.tab, "eval", side_effect=changed):
            self.assertFalse(self.role_login()[0])
        self.assertEqual(did, [True])
        self.assertEqual(self.tab.eval("location.pathname"), "/role")


if __name__ == "__main__":
    unittest.main()
