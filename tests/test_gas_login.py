"""Вход в ГАС «Правосудие» по логину и паролю Госуслуг: одноразовые коды и пошаговое заполнение форм входа
(на упрощённых копиях страниц ej.sudrf.ru и esia.gosuslugi.ru, в браузере без окна)."""
import http.server
import os
import json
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

NAV = """<style>.hidden-sm { display: none; }</style><ul><li id="profile-link"><a href="/profile/">Иванов И.  И.</a></li>
<li id="logout-link"><a href="/?authMngr[op]=logout" title="Выход"><span class="hidden-sm">Выход</span></a></li></ul>"""
DONE = "<html><body>" + NAV + "<h2>Обращения</h2></body></html>"   # «Выход» на сайте виден только на узком экране


def _chrome_exe():
    from courtmon.browser import find
    for p in (find("chrome"), shutil.which("chromium"), shutil.which("google-chrome"), "/opt/pw-browsers/chromium"):
        if p and Path(p).exists():
            return p
    return None


@pytest.fixture()
def site(tmp_path, monkeypatch):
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
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    monkeypatch.setattr(gas, "ESIA", base)
    monkeypatch.setattr(gas, "EJ", base)
    yield base
    srv.shutdown()


@pytest.fixture()
def browser(tmp_path):
    exe = _chrome_exe()
    if not exe:
        pytest.skip("Chrome не установлен")
    from courtmon.cdp import Chrome
    from courtmon.cdp import CdpError
    for attempt in range(3):          # на сервере сборки Chrome иногда запускается дольше обычного
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        args=["--headless=new","--no-sandbox","--disable-gpu"]
        if os.environ.get("COURTMON_ACCEPTANCE_OFFLINE")=="1":
            args += ["--disable-background-networking","--disable-component-update","--no-proxy-server",
                     "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1"]
        ch = Chrome(tmp_path / f"profile{attempt}", port, exe=exe, extra_args=args)
        try:
            ch.launch("about:blank", wait=45)
            break
        except CdpError:
            if attempt == 2:
                raise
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


# ---------- раздел «Обращения»: поиск кнопкой «Найти» по шестимесячным периодам ----------
APPEALS_PAGE = r"""<html><body>NAVBAR
<form><div><input type="hidden" id="date_start" value="2026-03-26T21:00:00.000Z"><input type="text" class="form-control" value="27.03.2026"></div>
<div><input type="hidden" id="date_end" value=""><input type="text" class="form-control" value=""></div>
<button type="button" class="btn btn-default">Очистить</button><button type="button" class="btn btn-primary" id="find">Найти</button></form>
<div id="res"></div>
<script>
  for (const id of ['date_start', 'date_end']) {
    const h = document.getElementById(id), e = h.parentElement.querySelector('input[type=text]');
    e.addEventListener('input', () => {
      const m = e.value.match(/^(\d{2})\.(\d{2})\.(\d{4})$/);
      h.value = m ? new Date(+m[3], +m[2] - 1, +m[1]).toISOString() : '';
    });
  }
  let page = 1;
  const row = it => `<tbody><tr><td></td><td><div><div>№ ${it.number}</div><div>от ${it.date}</div></div></td>
    <td><div><span><a>Тестовый суд</a> (Московская область)</span></div></td><td><span>Обращения граждан</span></td>
    <td><div><span class="appeal-status-text">Зарегистрировано</span></div></td></tr>
    <tr class="tr-expanded"><td></td><td colspan="4"><table class="table status-history"><tbody>
    <tr><td>${it.date}</td><td><b>Зарегистрировано</b></td><td></td></tr></tbody></table></td></tr></tbody>`;
  async function load() {
    const q = new URLSearchParams({start: document.getElementById('date_start').value,
                                   end: document.getElementById('date_end').value, page: page});
    const data = await (await fetch('/api/appealsHistory?' + q)).json();
    document.getElementById('res').innerHTML = data.items.length ?
      '<table class="table-history">' + data.items.map(row).join('') + '</table>' +
      '<ul class="pager"><li class="' + (data.more ? '' : 'disabled') + '"><a href="#">Следующая</a></li></ul>' : 'Ничего не найдено';
    const a = document.querySelector('ul.pager a');
    if (a) a.addEventListener('click', ev => { ev.preventDefault(); page += 1; load(); });
  }
  document.getElementById('find').addEventListener('click', () => { page = 1; load(); });
</script></body></html>""".replace("NAVBAR", NAV)


@pytest.fixture()
def appeals_site():
    import json
    from urllib.parse import parse_qs, urlparse
    requests_seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            u = urlparse(self.path)
            if u.path == "/api/appealsHistory":
                q = {k: v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
                requests_seen.append(q)
                recent = q["start"].startswith("2026-03")
                page = int(q["page"])
                if recent:
                    items = [{"number": f"50RS0001-900-26-000000{i}", "date": "20.09.2026"} for i in ((1, 2) if page == 1 else (3,))]
                    body = {"items": items, "more": page == 1}
                elif q["start"].startswith("2025-09"):
                    body = {"items": [{"number": "50RS0001-900-25-0000009", "date": "10.12.2025"}], "more": False}
                else:
                    body = {"items": [], "more": False}
                data, ctype = json.dumps(body).encode(), "application/json"
            else:
                data, ctype = APPEALS_PAGE.encode("utf-8"), "text/html; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", requests_seen
    srv.shutdown()


def test_periods_are_six_months_back():
    from datetime import date
    p = gas.periods(1, today=date(2026, 9, 26))
    assert p == [(date(2026, 3, 27), date(2026, 9, 26)), (date(2025, 9, 27), date(2026, 3, 26))]
    assert gas.add_months(date(2026, 8, 31), -6) == date(2026, 2, 28)
    assert len(gas.periods(3, today=date(2026, 9, 26))) == 6


def test_search_presses_find_and_walks_periods_and_pages(appeals_site, browser):
    from datetime import date
    site, seen_requests = appeals_site
    with _open(browser, site + "/appeals/") as t:
        t.call("Network.enable")
        out, seen = [], set()
        for per in gas.periods(2, today=date(2026, 9, 26)):
            assert gas._set_period(t, *per)
            if gas._api_call(t, gas.FIND_JS) == 0:
                continue
            gas._collect(t, 10, out, seen)
    assert [a["number"] for a in out] == ["50RS0001-900-26-0000001", "50RS0001-900-26-0000002",
                                          "50RS0001-900-26-0000003", "50RS0001-900-25-0000009"]
    assert all(a["history"] for a in out)
    assert len(seen_requests) == 5          # 2 страницы первого периода + по одному запросу на остальные три периода


def test_logged_in_detected_when_logout_text_is_hidden(site, browser):
    """На сайте текст «Выход» скрыт стилями на обычном экране — вход определяется по ссылке выхода."""
    logged_js = gas.LOGGED_JS.replace("location.host === 'ej.sudrf.ru' &&", "")
    with _open(browser, site + "/done.html") as t:
        assert "Выход" not in t.eval("document.body.innerText")
        assert t.eval(gas.STAGE_JS)["stage"] == "logged"
        st = t.eval(logged_js)
        assert st["loggedIn"] and st["user"] == "Иванов И. И."
        t.navigate(site + "/login.html")
        assert not t.eval(logged_js)["loggedIn"] and t.eval(gas.STAGE_JS)["stage"] == "ej-login"


def test_phonebook_reads_court_site_in_background_tab(browser, tmp_path, monkeypatch):
    """Телефонный справочник: сайт суда читается в фоновой вкладке окна браузера программы, вкладка закрывается."""
    from courtmon import paths, phonebook as PB
    from courtmon.db import Database
    sample = (Path(__file__).parent / "data" / "phonebook_sample.html").read_text(encoding="utf-8")

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = sample.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    db = Database(tmp_path / "t.db")
    cid = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    before = len(browser.pages())
    try:
        ok, errors, changed = PB.refresh(db, browser.port, [(cid, "Тестовый суд", f"http://127.0.0.1:{srv.server_address[1]}/")])
    finally:
        srv.shutdown()
    assert (ok, errors) == (1, 0)
    names = [e["name"] for e in PB.all_entries(PB.load(db, cid)["data"])]
    assert "Петров Пётр Сергеевич" in names
    assert len(browser.pages()) == before          # фоновая вкладка закрыта


ROLE = """<html><body><h1>Войдите как</h1>
<a class="role-choice__item" href="/lk/home?role=1">Частное лицо Иванов Иван Иванович</a>
<a class="role-choice__item" href="/lk/home?role=3">Юридическое лицо ООО «Ромашка»</a></body></html>"""
LK_HOME = """<html><body><a href="/lk/logout">Выход</a><h1>Личный кабинет</h1></body></html>"""


def test_mos_lk_login_through_gosuslugi_and_role(browser, monkeypatch):
    """Личный кабинет mos-gorsud.ru: вход через Госуслуги (логин, пароль, код) и выбор роли."""
    from courtmon import moslk
    pages = {"/lk": "<html><body><a href='/lk/login'>Войти</a></body></html>",
             "/lk/login": "<html><head><meta http-equiv='refresh' content='0; url=/esia.html'></head></html>",
             "/esia.html": ESIA, "/otp.html": OTP.replace("/done.html?code=", "/lk/role?code="),
             "/lk/role": ROLE, "/lk/home": LK_HOME}
    chosen = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/lk/home":
                chosen.append(self.path)
            body = pages.get(path, "<html><body>нет</body></html>").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    monkeypatch.setattr(moslk, "_MOS_ORIGINS", frozenset({base}))
    monkeypatch.setattr(gas, "ESIA", base)
    cfg = {"method": "password", "login": "user@example.ru", "password": "secret pass",
           "totp": "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", "auto": True, "mos_role": "Юридическое лицо"}
    try:
        with _open(browser, base + "/lk") as t:
            ok, msg = moslk.login(t, cfg, None, timeout=60, logged_js="!!document.querySelector('a[href*=\"/lk/logout\"]')",
                                  login_url=base + "/lk/login")
    finally:
        srv.shutdown()
    assert ok, msg
    assert chosen and chosen[-1].endswith("role=3")          # выбрана роль из настроек


def test_mos_portal_pages_through_program_browser(browser, monkeypatch, tmp_path):
    """mos-gorsud.ru: карточка, которую портал формирует в браузере, и проверка «Я не робот» (её «проходит» страница
    сама через 3 секунды — как если бы её прошёл пользователь) читаются через окно браузера программы."""
    from courtmon import actionlog, mosgorsud as MG, sudrf
    monkeypatch.setattr(actionlog, "reports_dir", lambda: tmp_path / "reports")
    card = (Path(__file__).parent / "data" / "mos_civil.html").read_text(encoding="utf-8")
    body = card[card.index("<body>") + 6:card.index("</body>")]
    dynamic = ("<html><body><main class='content'>Загрузка…</main><script>setTimeout(() => {document.body.innerHTML = "
               + json.dumps(body) + "}, 1500)</script></body></html>")
    captcha = ("<html><body><iframe title='SmartCaptcha checkbox'></iframe><p>Я не робот</p><script>setTimeout(() => "
               "{document.body.innerHTML = " + json.dumps(body) + "}, 3000)</script></body></html>")
    pages = {"/rs/butyrskij/services/cases/civil/details/a1": dynamic, "/rs/butyrskij/services/cases/civil/details/a2": captcha}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            b = pages.get(self.path, "<html><body>нет</body></html>").encode("utf-8")
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    # Keep official-route validation and redirect checks. Only the transport
    # maps these two known fixture paths to the loopback server.
    read_page = MG._browser_html
    def fixture_page(port, url):
        assert url in {MG.BASE + path for path in pages}
        return read_page(port, base + url[len(MG.BASE):])
    monkeypatch.setattr(MG, "_browser_html", fixture_page)

    class NoRequests:
        def get_exact(self, url, encoding="utf-8"):
            raise sudrf.SudrfError("обычный запрос отклонён")
    try:
        c = MG.parse_card(MG.fetch(NoRequests(), MG.BASE + "/rs/butyrskij/services/cases/civil/details/a1", browser.port),
                          "https://www.mos-gorsud.ru/rs/butyrskij/services/cases/civil/details/a1")
        assert c.number == "02-6633/2025"
        html = MG.fetch(NoRequests(), MG.BASE + "/rs/butyrskij/services/cases/civil/details/a2", browser.port)
        assert "card-sud" in html
    finally:
        srv.shutdown()
