"""W5-B: закрытие браузера программы по простою (план оптимизации, раздел 7.5, находка Н8).

Окно Chrome - настоящий Chrome без окна (фикстура browser; без Chrome проверки пропускаются), ego - имитация моста
(как в test_ego.py) и сам сценарий моста под node с имитацией ego (без node пропускается)."""
import json
import os
import shutil
import subprocess
import time

import pytest
import requests

from courtmon import cdp, ego


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    d = tmp_path / "browser-state"
    monkeypatch.setenv("COURTMON_BROWSER_STATE", str(d))
    cdp._touched.clear()
    yield d
    cdp._touched.clear()


def _age(key, seconds):
    """Отметка активности - seconds назад (простой без ожидания)."""
    p = cdp.state_dir() / f"activity-{key}"
    p.touch()
    t = time.time() - seconds
    os.utime(p, (t, t))


def _close(ch, **kw):
    log = []
    kw.setdefault("idle_s", 1800)
    kw.setdefault("busy", False)
    kw.setdefault("next_work_s", None)
    done = cdp._close_window_idle(ch, say=log.append, **kw)
    return done, log


# ------------------------------------------------------------------ решение без браузера
def test_idle_reason_rules(state):
    key = "chrome-1"
    assert "не измерен" in cdp.idle_reason(key)                    # нет отметки - простой не доказан
    assert "меньше порога" in cdp.idle_reason(key)                 # первая отметка поставлена сейчас
    _age(key, 4000)
    assert cdp.idle_reason(key) == ""
    assert cdp.idle_reason(key, busy=True) == "выполняется задача программы"
    assert cdp.idle_reason(key, busy=lambda: "проверка дел") == "проверка дел"
    assert "не определена" in cdp.idle_reason(key, busy=lambda: 1 / 0)    # ошибка службы - не закрывать
    assert "скоро" in cdp.idle_reason(key, next_work_s=60)
    with cdp.hold(key, "вход в ГАС «Правосудие»"):
        assert "вход" in cdp.idle_reason(key, idle_s=0)
    _age(key, 4000)
    assert cdp.idle_reason(key) == ""                              # признак снят при выходе


def test_stale_hold_of_dead_process_ignored(state, monkeypatch):
    key = "chrome-2"
    _age(key, 4000)
    (cdp.state_dir() / f"hold-{key}-999999-1").write_text(json.dumps({"reason": "вход", "pid": 999999,
                                                                      "at": time.time()}), encoding="utf-8")
    monkeypatch.setattr(cdp, "_pid_alive", lambda pid: False)
    assert cdp.idle_reason(key) == ""
    monkeypatch.setattr(cdp, "_pid_alive", lambda pid: True)
    assert "вход" in cdp.idle_reason(key)


def test_activity_touch_is_throttled(state):
    cdp.touch("k")
    t1 = cdp.last_activity("k")
    os.utime(cdp.state_dir() / "activity-k", (t1 - 100, t1 - 100))
    cdp.touch("k")                                     # не чаще раза в 10 с на процесс
    assert cdp.last_activity("k") == pytest.approx(t1 - 100)
    cdp.touch("k", force=True)
    assert cdp.last_activity("k") > t1 - 10


@pytest.mark.parametrize("st,word", [({"focus": True}, "работает"), ({"captcha": True}, "капча"),
                                     ({"login": True}, "вход"), ({"form": True}, "форма"), (None, "не определено"),
                                     ({"focus": False, "visible": True}, "")])
def test_page_reason(st, word):
    r = cdp.page_reason(st)
    assert (word in r) if word else r == ""


# ------------------------------------------------------------------ настоящее окно Chrome (без экрана)
def test_window_closed_after_idle(browser):
    assert cdp.own_ids(browser.key)                    # первая вкладка окна - вкладка программы
    done, log = _close(browser)
    assert not done and "меньше порога" in log[0]      # только что запущено
    _age(browser.key, 4000)
    done, log = _close(browser)
    assert done and "закрыто" in log[-1]
    for _ in range(20):
        if not browser.running():
            break
        time.sleep(0.2)
    assert not browser.running()


def test_not_closed_while_busy_or_hold(browser):
    _age(browser.key, 4000)
    assert not _close(browser, busy=lambda: "проверка дел")[0]
    with cdp.hold(browser.key, "проверка браузера КАД"):
        _age(browser.key, 4000)
        assert not _close(browser)[0]
    assert browser.running()


def test_program_work_resets_idle(browser):
    _age(browser.key, 4000)
    with browser.background_tab() as t:                # работа программы во вкладке
        cdp._touched.clear()
        t.eval("1 + 1")
    done, log = _close(browser)
    assert not done and "меньше порога" in log[0] and browser.running()


def _first_page(ch):
    p = next(p for p in ch.pages() if p["id"] in cdp.own_ids(ch.key))
    return cdp.Tab(p["webSocketDebuggerUrl"], activity=False)


@pytest.mark.parametrize("html,setup,word", [
    ("<textarea id=t></textarea>", "document.getElementById('t').value = 'Жалоба на волокиту'", "форма"),
    ("<form><input type=password name=p></form>", "", "вход"),
    ("<div class='smart-captcha' style='width:300px;height:100px'>капча</div>", "", "капча"),
])
def test_not_closed_on_form_login_captcha(browser, html, setup, word):
    with _first_page(browser) as t:
        t.navigate("data:text/html;charset=utf-8," + html, timeout=20)
        if setup:
            t.eval(setup)
    _age(browser.key, 4000)
    done, log = _close(browser)
    assert not done and word in log[-1] and browser.running()


def test_not_closed_when_user_works_in_window(browser):
    with _first_page(browser) as t:
        t.call("Emulation.setFocusEmulationEnabled", enabled=True)     # вкладка в фокусе - как у пользователя
        assert t.eval("document.hasFocus()") is True
        _age(browser.key, 4000)
        done, log = _close(browser)
        assert not done and "пользователь работает" in log[-1] and browser.running()


def test_user_tab_keeps_window_only_program_tabs_closed(browser):
    with browser.tab("data:text/html,", "data:text/html,<p>program</p>"):
        pass                                           # вкладка программы осталась открытой (как вкладка ГАС)
    own_before = set(cdp.own_ids(browser.key))
    r = requests.put(browser.base + "/json/new?data:text/html,<p>user</p>", timeout=5).json()   # открыл пользователь
    _age(browser.key, 4000)
    done, log = _close(browser)
    assert done and "вкладки пользователя" in log[-1]
    assert browser.running()
    ids = {p["id"] for p in browser.pages()}
    assert r["id"] in ids and not (own_before & ids)  # закрыты только вкладки программы


def test_window_not_closed_when_owner_unverified(browser, monkeypatch):
    monkeypatch.setattr(cdp, "_verify_profile", lambda port, profile: None)
    with browser.tab("data:text/html,", "data:text/html,<p>program</p>"):
        pass
    _age(browser.key, 4000)
    done, log = _close(browser)
    assert "не удалось подтвердить" in log[-1] and browser.running()


def test_close_idle_entry_point_without_running_browser(state, tmp_path, monkeypatch):
    monkeypatch.setattr(ego, "available", lambda: False)
    assert cdp.close_idle(None, busy=False, next_job_in=None, profile=tmp_path / "p", port=1) is False


def test_contract_signature_and_interval_mode(state, tmp_path, monkeypatch, browser):
    """Контракт W5-A: close_idle(db, *, busy, next_job_in) -> bool; «по интервалу» окно сохраняется."""
    from courtmon.db import Database
    monkeypatch.setattr(ego, "available", lambda: False)
    db = Database(tmp_path / "t.db")
    db.set_setting("gas_port", str(browser.port))
    monkeypatch.setattr("courtmon.gas.profile_dir", lambda: browser.profile)
    _age(browser.key, 4000)
    assert cdp.close_idle(db, busy=True, next_job_in=None) is False
    assert cdp.close_idle(db, busy=False, next_job_in=60) is False
    db.set_setting("portals_mode", "interval")
    log = []
    assert cdp.close_idle(db, busy=False, next_job_in=None, log=log.append) is False and "интервал" in log[-1]
    db.set_setting("portals_mode", "daily")
    assert cdp.close_idle(db, busy=False, next_job_in=None) is True


def test_close_idle_never_kills_processes_by_name():
    import inspect
    src = inspect.getsource(cdp) + inspect.getsource(ego)
    for bad in ("taskkill", "killall", "pkill", ".kill(", ".terminate("):
        assert bad not in src


# ------------------------------------------------------------------ ego: имитация моста
from tests.test_ego import FakeBridge  # noqa: E402


class StateBridge(FakeBridge):
    def __init__(self):
        super().__init__()
        self.state = {"focus": False}
        self.ops = []

    def handle(self, q):
        self.ops.append(q["op"])
        if q["op"] == "cdp" and q.get("method") == "Runtime.evaluate" and "hasFocus" in q["params"]["expression"]:
            return {"result": {"type": "object", "value": dict(self.state)}}
        if q["op"] in ("finish", "quit"):
            return True
        return super().handle(q)


def _ego(tmp_path, fb):
    st = tmp_path / "bridge.json"
    st.write_text(json.dumps({"port": fb.port, "token": fb.token}), encoding="utf-8")
    return ego.Ego(state_file=st)


def test_ego_close_idle(tmp_path):
    fb = StateBridge()
    try:
        b = _ego(tmp_path, fb)
        b.rpc("open", url="https://ej.sudrf.ru/", fresh=True)      # работа программы
        assert cdp.last_activity(b.key) is not None
        log = []
        assert not ego._close_idle(bridge=b, log=log.append) and "меньше порога" in log[-1]
        _age(b.key, 4000)
        fb.state = {"focus": True}
        assert not ego._close_idle(bridge=b, log=log.append) and "пользователь работает" in log[-1]
        fb.state = {"form": True}
        assert not ego._close_idle(bridge=b, log=log.append) and "форма" in log[-1]
        fb.state = {"focus": False}
        assert not ego._close_idle(bridge=b, busy=True, log=log.append)
        assert "finish" not in fb.ops and "quit" not in fb.ops
        assert ego._close_idle(bridge=b, log=log.append)
        assert fb.ops[-2:] == ["finish", "quit"]           # только вкладки и пространство CourtMonitor
        assert cdp.idle_reason(b.key) == ""                 # осмотр вкладок не считается работой программы
    finally:
        fb.srv.shutdown()


# ------------------------------------------------------------------ ego: сам сценарий моста (node)
HARNESS = r"""
let pages = [{label: "p1", st: %s}];
globalThis.taskSpace = async () => ({
  spaceId: 7,
  pages: async () => pages.map(p => ({label: p.label, url: async () => "about:blank", title: async () => "",
    cdp: async (m, prm) => ({result: {type: "object", value: p.st}}), close: async () => {}})),
  newPage: async () => ({label: "p2"}),
  finish: async () => { console.log("FINISH"); },
});
"""


@pytest.mark.parametrize("st,stays", [({"focus": False}, False), ({"focus": True}, True), ({"captcha": True}, True),
                                      (None, False)])
def test_bridge_idle_respects_user_state(tmp_path, st, stays):
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен")
    js = ego.render_bridge(_free_port(), "tok", idle_ms=300, state=tmp_path / "live.json")
    script = tmp_path / "bridge.mjs"
    script.write_text(HARNESS % json.dumps(st) + js, encoding="utf-8")
    p = subprocess.Popen([node, str(script)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        out, _ = p.communicate(timeout=4)
        exited = True
    except subprocess.TimeoutExpired:
        p.kill()
        out, _ = p.communicate()
        exited = False
    assert exited != stays, out.decode(errors="replace")
    if exited:
        assert b"FINISH" in out


def _free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port
