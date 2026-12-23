"""Веб-версия для телефона: вход по паролю, данные дел, изменения, файлы только из папок дел."""
import json
import socket
import time
import urllib.error
import urllib.request

import pytest

from courtmon import web as W
from courtmon.db import Database


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


@pytest.fixture()
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    db = Database(tmp_path / "court_monitor.db")
    court = db.conn.execute("SELECT id FROM courts WHERE name LIKE 'Люберецкий%' LIMIT 1").fetchone()["id"]
    a = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-13803/2026", "client": "Сидоров",
                      "court_id": court, "next_hearing": "2099-01-10 11:00", "monitored": 1})
    db.conn.execute("INSERT INTO events(case_id, event_date, event_time, name, result, fingerprint) VALUES "
                    "(?, '10.01.2026', '10:00', 'Подготовка дела (собеседование)', 'Проведена', 'f1')", (a,))
    db.add_change(a, "Назначено судебное заседание на 10.01.2099", "Назначено заседание")
    db.add_change(a, "Сайт суда не ответил", "Сбой проверки")
    db.conn.commit()
    port = _free_port()
    for k, v in (("web_enabled", "1"), ("web_password", "секрет-123"), ("web_tunnel", "0"), ("web_port", str(port))):
        db.set_setting(k, v)
    srv = W.WebServer()
    calls = []
    srv.run_check = lambda ids, source="веб-версия": calls.append(ids) or True
    srv.apply(db)
    for _ in range(50):
        if srv.httpd is not None:
            break
        time.sleep(0.1)
    yield {"base": f"http://127.0.0.1:{port}", "db": db, "case": a, "srv": srv, "calls": calls, "tmp": tmp_path}
    srv.stop()


class Client:
    def __init__(self, base):
        self.base, self.cookie = base, ""

    def req(self, path, data=None, method=None):
        body = None if data is None else json.dumps(data).encode()
        r = urllib.request.Request(self.base + path, data=body, method=method or ("POST" if body is not None else "GET"),
                                   headers={"Content-Type": "application/json", "Cookie": self.cookie})
        try:
            with urllib.request.urlopen(r, timeout=20) as resp:
                sc = resp.headers.get("Set-Cookie")
                if sc:
                    self.cookie = sc.split(";")[0]
                raw = resp.read()
                ct = resp.headers.get("Content-Type", "")
                return resp.status, (json.loads(raw) if "json" in ct else raw)
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, raw

    def api(self, action, **data):
        return self.req("/api/" + action, data)


def test_login_required_and_wrong_password(site):
    c = Client(site["base"])
    st, page = c.req("/")
    assert st == 200 and "Мониторинг судебных дел" in page.decode("utf-8")
    assert c.api("overview")[0] == 401
    assert c.req("/file?p=x")[0] == 401
    st, r = c.req("/login", {"password": "не тот"})
    assert st == 401 and "Неверный" in r["error"]
    st, r = c.req("/login", {"password": "секрет-123"})
    assert st == 200 and c.cookie.startswith(W.COOKIE + "=")
    assert c.api("overview")[0] == 200


def test_password_change_invalidates_login(site):
    c = Client(site["base"])
    c.req("/login", {"password": "секрет-123"})
    site["db"].set_setting("web_password", "новый-пароль")
    assert c.api("overview")[0] == 401


def test_login_attempts_limited(site):
    srv = site["srv"]
    db = site["db"]
    for _ in range(8):
        assert srv.check_login(db, "плохой")[0] is None
    tok, err = srv.check_login(db, "секрет-123")
    assert tok is None and "Слишком много" in err


def test_data_views(site):
    c = Client(site["base"])
    c.req("/login", {"password": "секрет-123"})
    st, ov = c.api("overview")
    assert st == 200 and ov["cases_live"] == 1 and "remaining_text" in ov["money"]
    assert all(x["kind"] != "Сбой проверки" for x in ov["recent"])            # скрыто по умолчанию
    st, cs = c.api("cases", query="сидор")
    assert cs["total"] == 1 and cs["cases"][0]["case_id"] == site["case"]
    st, card = c.api("case", id=site["case"])
    assert card["number"] == "2-13803/2026" and card["events"] and "folder" not in card["editable"]
    st, jr = c.api("changes", days=3)
    kinds = {x["kind"] for x in jr["items"]}
    assert "Назначено заседание" in kinds and "Сбой проверки" not in kinds
    st, jr = c.api("changes", days=3, hidden=[])
    assert "Сбой проверки" in {x["kind"] for x in jr["items"]}
    for action in ("deadlines", "writs", "plan", "gas", "moslk", "stale", "overview_program"):
        st, r = c.api(action)
        assert st == 200, (action, r)
    st, r = c.api("calc236", amount="100 000", due="2026-01-10", until="2026-02-10")
    assert st == 200 and r["interest"] > 0
    assert c.api("nope")[0] == 404


def test_changes_from_phone(site):
    c = Client(site["base"])
    c.req("/login", {"password": "секрет-123"})
    cid = site["case"]
    assert c.api("add_note", id=cid, text="позвонить секретарю")[0] == 200
    assert c.api("add_deadline", id=cid, title="Подать жалобу", due_date="2099-02-01")[0] == 200
    st, card = c.api("case", id=cid)
    assert "позвонить секретарю" in card["values"]["notes"]
    dl = card["deadlines"][0]
    assert c.api("deadline_done", deadline_id=dl["deadline_id"], done=True)[0] == 200
    st, r = c.api("update_case", id=cid, fields={"client": "Сидоров О.П.", "folder": "C:\\Windows"})
    assert st == 200
    db = site["db"]
    assert db.case(cid)["client"] == "Сидоров О.П." and not db.case(cid)["folder"]
    log = [r[0] for r in db.conn.execute("SELECT description FROM changes WHERE case_id = ?", (cid,))]
    assert any(x.startswith("Веб-версия:") for x in log)
    assert c.api("add_receipt", id=cid, amount="1 500,50", date="2026-10-01")[0] == 200
    st, s = c.api("case_sums", id=cid)
    assert s["received"][0]["amount"] == "1 500,50"
    assert c.api("set_groups", id=cid, add=["Трудовые"])[0] == 200
    assert "Трудовые" in c.api("case", id=cid)[1]["groups"]
    assert c.api("check", case_id=cid)[0] == 200 and site["calls"] == [[cid]]
    assert c.api("delete_case", id=cid)[0] == 400                         # без подтверждения не удаляется
    assert c.api("delete_case", id=cid, confirm=True)[0] == 200
    assert db.case(cid) is None


def test_files_only_from_case_folders(site):
    c = Client(site["base"])
    c.req("/login", {"password": "секрет-123"})
    from courtmon.monitor import case_folder
    folder = case_folder(site["db"].case(site["case"]))
    (folder / "иск.txt").write_text("Исковое заявление", encoding="utf-8")
    st, files = c.api("case_files", id=site["case"])
    path = next(f["path"] for f in files["files"] if f["name"].endswith("иск.txt"))
    from urllib.parse import quote
    st, body = c.req("/file?p=" + quote(path))
    assert st == 200 and body.decode("utf-8") == "Исковое заявление"
    assert c.req("/file?p=" + quote(str(site["tmp"] / "court_monitor.db")))[0] == 403
    assert c.api("read_file", path=path)[1]["text"] == "Исковое заявление"


def test_tunnel_adopts_running_process(site, monkeypatch):
    """Туннель, оставленный прежней копией программы, подхватывается: адрес для телефона не меняется."""
    srv = site["srv"]
    t = W.Tunnel(srv)
    srv.port = 8912
    t._state_file().write_text(json.dumps({"pid": 4242, "url": "https://abc-def.trycloudflare.com", "port": 8912}))
    alive = {"n": 0}

    def fake_alive(pid):
        alive["n"] += 1
        return alive["n"] < 3
    monkeypatch.setattr(W.Tunnel, "_alive", staticmethod(fake_alive))
    monkeypatch.setattr(t._stop, "wait", lambda s: False)
    assert t._adopt() is True
    assert site["db"].get_setting("web_url") == "https://abc-def.trycloudflare.com"


def test_bot_web_command_owner_only(site):
    from courtmon import bot as B
    db = site["db"]
    db.set_setting("web_url", "https://x-y.trycloudflare.com")
    db.tg_add_user(1, "Владелец", "owner")
    db.tg_add_user(2, "Коллега", "member")
    sent = []

    class Api:
        def send(self, chat, text, *a, **k):
            sent.append((chat, text))
    b = B.Bot.__new__(B.Bot)
    b.db, b.api = db, Api()
    b.cmd_web({"type": "private", "id": 1}, {"id": 1})
    b.cmd_web({"type": "private", "id": 2}, {"id": 2})
    assert "x-y.trycloudflare.com" in sent[0][1] and "x-y" not in sent[1][1]


class FakeCf:
    """Имитация API Cloudflare: запоминает запросы."""
    def __init__(self, has_sub=True):
        self.calls, self.has_sub = [], has_sub

    def request(self, method, url, headers=None, timeout=None, **kw):
        self.calls.append((method, url.replace("https://api.cloudflare.com/client/v4", ""), kw))
        path = self.calls[-1][1]

        class R:
            status_code = 200
            def __init__(s, result, ok=True):
                s._d = {"success": ok, "result": result, "errors": [] if ok else [{"code": 10007, "message": "not found"}]}
            def json(s):
                return s._d
        if path == "/accounts":
            return R([{"id": "acc1"}])
        if path.endswith("/workers/subdomain") and method == "GET":
            return R({"subdomain": "alex"}) if self.has_sub else R(None, ok=False)
        if path.endswith("/workers/subdomain") and method == "PUT":
            return R({"subdomain": kw["json"]["subdomain"]})
        return R({})


def test_stable_address_via_cloudflare_worker(site):
    from courtmon import cfworker
    db = site["db"]
    db.set_setting("web_url", "https://old-one.trycloudflare.com")
    cf = FakeCf()
    url = cfworker.setup(db, "tok-123", session=cf)
    script = db.get_setting("cf_script")
    assert url == f"https://{script}.alex.workers.dev" and db.get_setting("web_stable_url") == url
    put = next(c for c in cf.calls if c[0] == "PUT" and "/workers/scripts/" in c[1])
    meta = json.loads(put[2]["files"]["metadata"][1])
    assert meta["bindings"][0] == {"type": "plain_text", "name": "TARGET", "text": "https://old-one.trycloudflare.com"}
    assert any(c[0] == "POST" and c[1].endswith(f"/scripts/{script}/subdomain") for c in cf.calls)
    # новый адрес туннеля — обработчик обновляется, адрес для телефона прежний, в Telegram не сообщается
    sent = []
    monkey = []
    srv = site["srv"]
    orig = cfworker.update_target
    cfworker.update_target = lambda d, t, session=None: monkey.append(t) or True
    srv.tell_owner = lambda d, text: sent.append(text)
    try:
        srv.announce("https://new-two.trycloudflare.com")
    finally:
        cfworker.update_target = orig
    assert monkey == ["https://new-two.trycloudflare.com"] and sent == []
    assert db.get_setting("cf_target") == "https://new-two.trycloudflare.com"
    assert db.get_setting("web_stable_url") == url


def test_cloudflare_subdomain_created_when_missing(site):
    from courtmon import cfworker
    cf = FakeCf(has_sub=False)
    url = cfworker.setup(site["db"], "tok", session=cf)
    assert url.endswith(".workers.dev") and any(c[0] == "PUT" and c[1].endswith("/workers/subdomain") for c in cf.calls)


def test_bot_web_command_prefers_stable(site):
    from courtmon import bot as B
    db = site["db"]
    db.set_setting("web_url", "https://tmp-x.trycloudflare.com")
    db.set_setting("web_stable_url", "https://cm-abc.alex.workers.dev")
    db.tg_add_user(1, "Владелец", "owner")
    sent = []

    class Api:
        def send(self, chat, text, *a, **k):
            sent.append(text)
    b = B.Bot.__new__(B.Bot)
    b.db, b.api = db, Api()
    b.cmd_web({"type": "private", "id": 1}, {"id": 1})
    assert "cm-abc.alex.workers.dev" in sent[0] and "trycloudflare" not in sent[0]


def test_ping_without_login(site):
    """/ping отвечает без входа — по нему программа проверяет, открывается ли адрес из интернета."""
    import urllib.request
    with urllib.request.urlopen(site["base"] + "/ping", timeout=10) as r:
        assert r.status == 200 and r.read().decode() == "ok"


def test_watchdog_restarts_dead_tunnel(site, monkeypatch):
    """Адрес не отвечает при работающем интернете — после WATCH_FAILS проверок туннель перезапускается."""
    srv = site["srv"]
    t = W.Tunnel(srv)
    t.url = "https://dead-url.trycloudflare.com"
    restarted = []
    monkeypatch.setattr(W.Tunnel, "_probe", staticmethod(lambda url, timeout=20: False))
    monkeypatch.setattr(W.Tunnel, "_internet", staticmethod(lambda timeout=15: True))
    monkeypatch.setattr(t, "restart", lambda reason="": restarted.append(reason))
    calls = {"n": 0}

    def fake_wait(sec):
        calls["n"] += 1
        return calls["n"] > W.WATCH_FAILS + 1
    monkeypatch.setattr(t._stop, "wait", fake_wait)
    t._watchdog()
    assert len(restarted) == 1


def test_watchdog_no_restart_without_internet(site, monkeypatch):
    srv = site["srv"]
    t = W.Tunnel(srv)
    t.url = "https://x.trycloudflare.com"
    restarted = []
    monkeypatch.setattr(W.Tunnel, "_probe", staticmethod(lambda url, timeout=20: False))
    monkeypatch.setattr(W.Tunnel, "_internet", staticmethod(lambda timeout=15: False))
    monkeypatch.setattr(t, "restart", lambda reason="": restarted.append(reason))
    calls = {"n": 0}

    def fake_wait(sec):
        calls["n"] += 1
        return calls["n"] > 5
    monkeypatch.setattr(t._stop, "wait", fake_wait)
    t._watchdog()
    assert restarted == []


def test_watchdog_inconclusive_probe_does_not_restart(site, monkeypatch):
    """Компьютер не смог проверить адрес (нет DNS) — туннель не трогаем: он, скорее всего, работает."""
    t = W.Tunnel(site["srv"])
    t.url = "https://x.trycloudflare.com"
    restarted = []
    monkeypatch.setattr(W.Tunnel, "_probe", classmethod(lambda cls, url, timeout=20: None))
    monkeypatch.setattr(W.Tunnel, "_internet", staticmethod(lambda timeout=15: True))
    monkeypatch.setattr(t, "restart", lambda reason="": restarted.append(reason))
    calls = {"n": 0}

    def fake_wait(sec):
        calls["n"] += 1
        return calls["n"] > 8
    monkeypatch.setattr(t._stop, "wait", fake_wait)
    t._watchdog()
    assert restarted == []


def test_tunnel_re_skips_api_host():
    text = 'failed to request quick Tunnel: Post "https://api.trycloudflare.com/tunnel" ... https://good-name.trycloudflare.com'
    assert W.TUNNEL_RE.search(text).group(0) == "https://good-name.trycloudflare.com"


def test_probe_against_local_tls_server(monkeypatch):
    """_probe разбирает ответ: 200 ok — True, другой код — False, нет адресов — None."""
    monkeypatch.setattr(W.Tunnel, "_resolve", staticmethod(lambda host, timeout=10: []))
    assert W.Tunnel._probe("https://nobody.trycloudflare.com") is None


def test_licensed_web_existing_session_is_blocked_without_touching_cases(site):
    from courtmon import license as LIC
    c = Client(site["base"])
    assert c.req("/login", {"password": "секрет-123"})[0] == 200
    assert c.api("overview")[0] == 200
    site["db"].set_setting(LIC.SETTING_ENABLED, "1")
    assert c.api("overview")[0] == 403
    assert c.req("/ics")[0] == 403
    assert c.req("/login", {"password": "секрет-123"})[0] == 403
    assert c.req("/logout", {})[0] == 200
    assert site["db"].case(site["case"]) is not None


def test_commercial_web_fails_closed_even_with_personal_cookie(site, monkeypatch):
    from courtmon import license as LIC
    client=Client(site["base"])
    assert client.req("/login", {"password":"секрет-123"})[0]==200
    assert client.api("overview")[0]==200
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",True)
    # A running legacy server must reject even previously valid cookie and no DB read.
    monkeypatch.setattr(W,"_db",lambda: (_ for _ in ()).throw(AssertionError("no commercial web DB")))
    assert client.req("/ping")[0]==403
    assert client.api("overview")[0]==403
    assert client.req("/ics")[0]==403
    assert client.req("/login", {"password":"секрет-123"})[0]==403
    assert W.cfg(site["db"])["enabled"] is False
    fresh=W.WebServer()
    assert not fresh.authed(site["db"], "cmweb=anything")
    assert fresh.check_login(site["db"], "секрет-123")[0] is None
    with pytest.raises(RuntimeError):
        fresh.start({"port":0,"lan":True,"tunnel":False})
    with pytest.raises(RuntimeError):
        fresh.tunnel.start()
    assert not fresh.apply(site["db"])["running"]
