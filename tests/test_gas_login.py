"""Вход в ГАС «Правосудие» по логину и паролю Госуслуг: одноразовые коды и пошаговое заполнение форм входа
(на упрощённых копиях страниц ej.sudrf.ru и esia.gosuslugi.ru, в браузере без окна)."""
import http.server
import shutil
import socket
import threading
from pathlib import Path

import pytest

from courtmon import gas


def test_totp_rfc6238_vectors():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"      # «12345678901234567890» — пример из RFC 6238
    assert gas.totp(secret, now=59) == "287082"
    assert gas.totp(secret, now=1111111109) == "081804"
    assert gas.totp("gezd gnbv gy3t qojq gezd gnbv gy3t qojq", now=59) == "287082"   # пробелы и строчные буквы
    with pytest.raises(ValueError):
        gas.totp("не ключ")


def test_login_config_defaults(tmp_path):
    from courtmon.db import Database
    db = Database(tmp_path / "t.db")
    cfg = gas.login_config(db)
    assert cfg["method"] == "password" and cfg["auto"] and not cfg["password"]
    db.set_setting("esia_login", " +7 999 000-00-00 "); db.set_setting("esia_password", "p w")
    cfg = gas.login_config(db)
    assert cfg["login"] == "+7 999 000-00-00" and cfg["password"] == "p w"
    assert gas._digits("8 (999) 000-00-00") == gas._digits("+79990000000") == "79990000000"


EJ_LOGIN = """<html><body><h3>Авторизация пользователя</h3>
<label><input type="checkbox" id="iAgree"> Я ознакомился</label>
<button class="btn btn-primary esia-login esiaLogin" onclick="if (document.getElementById('iAgree').checked) location='/esia.html'">Войти</button>
<button id="loginWithSign">Войти</button></body></html>"""

ESIA = """<html><body><h1>Вход с логином и паролем от Госуслуг</h1>
<input id="login" type="text"><input id="password" type="password">
<div id="err"></div>
<button class="plain-button plain-button_wide" onclick="
  if (document.getElementById('login').value === 'user@example.ru' && document.getElementById('password').value === 'secret pass')
    location = '/otp.html';
  else { const e = document.getElementById('err'); e.className = 'error'; e.textContent = 'Неверный логин или пароль'; }">Войти</button>
<button class="plain-button plain-button_wide plain-button_white">Электронная подпись</button></body></html>"""

OTP = """<html><body><h1>Подтвердите вход по одноразовому коду</h1>
<div id="c"></div>
<script>
  const c = document.getElementById('c');
  for (let i = 0; i < 6; i++) {
    const inp = document.createElement('input'); inp.type = 'tel'; inp.maxLength = 1;
    inp.setAttribute('autocomplete', 'one-time-code');
    inp.addEventListener('input', () => {
      const all = Array.from(document.querySelectorAll('input'));
      const code = all.map(x => x.value).join('');
      if (code.length === 6) location = '/done.html?code=' + code;
    });
    c.appendChild(inp);
  }
</script></body></html>"""

DONE = """<html><body><div>Иванов И. И.</div><div>Выход</div><h2>Обращения</h2></body></html>"""


def _chrome_exe():
    from courtmon.browser import find
    for p in (find("chrome"), shutil.which("chromium"), shutil.which("google-chrome"), "/opt/pw-browsers/chromium"):
        if p and Path(p).exists():
            return p
    return None


@pytest.fixture()
def site(tmp_path):
    pages = {"/login.html": EJ_LOGIN, "/esia.html": ESIA, "/otp.html": OTP, "/done.html": DONE}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = pages.get(self.path.split("?")[0], "<html><body>нет</body></html>").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture()
def browser(tmp_path):
    exe = _chrome_exe()
    if not exe:
        pytest.skip("Chrome не установлен")
    from courtmon.cdp import Chrome
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    ch = Chrome(tmp_path / "profile", port, exe=exe, extra_args=["--headless=new", "--no-sandbox", "--disable-gpu"])
    ch.launch("about:blank", wait=30)
    yield ch
    try:
        from courtmon.cdp import Tab
        import requests
        ws = requests.get(ch.base + "/json/version", timeout=5).json()["webSocketDebuggerUrl"]
        Tab(ws).call("Browser.close", timeout=5)
    except Exception:  # noqa
        pass


def _open(ch, url):
    t = ch.tab(url, url)
    t.navigate(url)
    return t


def test_password_login_with_authenticator_key(site, browser):
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    cfg = {"method": "password", "login": "user@example.ru", "password": "secret pass", "totp": secret, "auto": True}
    said = []
    with _open(browser, site + "/login.html") as t:
        ok, msg = gas.login_loop(t, cfg, said.append, timeout=60, start_url=site + "/login.html")
        assert ok, (msg, said, t.eval("location.href"))
        url = t.eval("location.href")
    code = url.split("code=")[1]
    assert code in {gas.totp(secret, now=x) for x in (__import__("time").time() - 30, __import__("time").time())}
    assert any("Логин и пароль" in m for m in said)


def test_password_login_waits_for_manual_code(site, browser):
    cfg = {"method": "password", "login": "user@example.ru", "password": "secret pass", "totp": "", "auto": True}
    with _open(browser, site + "/login.html") as t:
        ok, msg = gas.login_loop(t, cfg, None, timeout=60, stop_at_otp=True, start_url=site + "/login.html")
    assert not ok and "одноразовый код" in msg


def test_wrong_password_is_reported(site, browser):
    cfg = {"method": "password", "login": "user@example.ru", "password": "wrong", "totp": "", "auto": True}
    with _open(browser, site + "/login.html") as t:
        ok, msg = gas.login_loop(t, cfg, None, timeout=60, start_url=site + "/login.html")
    assert not ok and "Неверный логин или пароль" in msg
