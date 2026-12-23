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
    """Решение о закрытии. Под нагрузкой (параллельные прогоны с Chrome) осмотр вкладки может не уложиться в срок -
    это законный отказ «вкладка не ответила»; для проверки самого правила - одна повторная попытка."""
    kw.setdefault("idle_s", 1800)
    kw.setdefault("busy", False)
    kw.setdefault("next_work_s", None)
    for _ in range(2):
        log = []
        done = cdp._close_window_idle(ch, say=log.append, **kw)
        if done or not log or "не ответила" not in log[-1]:
            break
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


def _bg_tab(ch, url, own=True):
    """Вкладка в фоне, которая остаётся открытой (как вкладка ГАС программы или вкладка пользователя). /json/new в
    Chrome без окна иногда отдаёт новой вкладке фокус - для проверок правил фокус не нужен."""
    ws = requests.get(ch.base + "/json/version", timeout=5).json()["webSocketDebuggerUrl"]
    with cdp.Tab(ws, activity=False) as b:
        tid = b.call("Target.createTarget", url=url, background=True)["targetId"]
    if own:
        cdp.own_add(ch.key, tid)
    return tid


def _first_page(ch):
    p = next(p for p in ch.pages() if p["id"] in cdp.own_ids(ch.key))
    return cdp.Tab(p["webSocketDebuggerUrl"], activity=False)


@pytest.mark.parametrize("html,setup,word", [
    ("<textarea id=t></textarea>", "document.getElementById('t').value = 'Жалоба на волокиту'", "форма"),
    ("<input id=i type=text>", "document.getElementById('i').value = '02-1234/2026'", "форма"),
    ("<select id=s><option>-</option><option>Ходатайство</option></select>",
     "document.getElementById('s').selectedIndex = 1", "форма"),
    ("<input id=c type=checkbox>", "document.getElementById('c').checked = true", "форма"),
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
    _bg_tab(browser, "data:text/html,<p>program</p>")    # вкладка программы осталась открытой (как вкладка ГАС)
    own_before = set(cdp.own_ids(browser.key))
    r = {"id": _bg_tab(browser, "data:text/html,<p>user</p>", own=False)}   # открыл пользователь
    _age(browser.key, 4000)
    done, log = _close(browser)
    assert done and "вкладки пользователя" in log[-1]
    assert browser.running()
    ids = {p["id"] for p in browser.pages()}
    assert r["id"] in ids and not (own_before & ids)  # закрыты только вкладки программы


def test_window_not_closed_when_owner_unverified(browser, monkeypatch):
    monkeypatch.setattr(cdp, "_verify_profile", lambda port, profile: None)
    _bg_tab(browser, "data:text/html,<p>program</p>")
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
    # One local-pilot-only exception is the exact fresh Popen handle if startup fails.
    # No idle cleanup or name-based process terminator may kill a browser.
    startup = inspect.getsource(cdp.ChromeWindow._launch_pilot)
    assert startup.count("proc.terminate()") == 1 and "proc = subprocess.Popen(" in startup
    src = src.replace(startup, startup.replace("proc.terminate()", ""), 1)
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
        out, _ = p.communicate(timeout=4 if stays else 15)   # запуск node на раннере Windows медленный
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



def test_program_reading_fields_not_a_form(browser):
    """Поля, которые программа меняет при чтении (период поиска ГАС, data-cm-own-fields), формой не считаются."""
    with _first_page(browser) as t:
        t.navigate("data:text/html;charset=utf-8,<input id=d type=text value='01.01.2026'>", timeout=20)
        t.eval("document.getElementById('d').value = '01.06.2026';"
               "document.documentElement.setAttribute('data-cm-own-fields', '1')")
    _age(browser.key, 4000)
    assert _close(browser)[0]


def test_untouched_form_is_not_a_form(browser):
    with _first_page(browser) as t:
        t.navigate("data:text/html;charset=utf-8,<input type=text value='по умолчанию'><select><option>а</option>"
                   "<option selected>б</option></select><input type=checkbox checked>", timeout=20)
    _age(browser.key, 4000)
    assert _close(browser)[0]


def test_handoff_holds_window_until_tab_closed(browser):
    """Форма передана человеку (mos-gorsud.ru): окно не закрывается без фокуса и без признаков формы, пока вкладку
    не закрыли."""
    tid = _bg_tab(browser, "data:text/html,<p>форма передана</p>")
    with cdp.Tab(f"ws://127.0.0.1:{browser.port}/devtools/page/{tid}") as t:
        assert t.target_id == tid
        assert cdp.handoff(t, "подача документа в mos-gorsud.ru")
    _age(browser.key, 4000)
    done, log = _close(browser)
    assert not done and "форма передана пользователю" in log[-1] and "mos-gorsud" in log[-1]
    requests.get(f"{browser.base}/json/close/{tid}", timeout=5)          # пользователь закрыл вкладку
    time.sleep(0.5)
    _age(browser.key, 4000)
    assert _close(browser)[0]
    assert not list(cdp.state_dir().glob("handoff-*"))


def test_handoff_removed_when_tab_left_form_and_by_ttl(browser, monkeypatch):
    tid = _bg_tab(browser, "data:text/html,<p>форма</p>")
    t = cdp.Tab(f"ws://127.0.0.1:{browser.port}/devtools/page/{tid}")
    cdp.handoff(t, "подача документа в mos-gorsud.ru", url="https://mos-gorsud.ru/lk/documents/add")
    t.close()
    pages = [{"id": t.target_id, "url": "https://mos-gorsud.ru/lk/documents/add#x"}]
    assert cdp.handoffs(browser.key, pages)                              # та же страница формы
    assert cdp.handoffs(browser.key, [{"id": t.target_id, "url": "https://mos-gorsud.ru/lk/documents"}]) == []
    cdp.handoff(t, "подача", url="u")
    assert cdp.handoffs(browser.key, now=time.time() + cdp.HANDOFF_TTL_S + 1) == []


def test_handoff_for_ego_tab(tmp_path):
    fb = StateBridge()
    try:
        b = _ego(tmp_path, fb)
        r = b.rpc("open", url="https://mos-gorsud.ru/lk/documents/add", fresh=True)
        tab = ego.EgoTab(b, r["label"])
        assert cdp.handoff(tab, "подача документа в mos-gorsud.ru", url="https://mos-gorsud.ru/lk/documents/add")
        _age(b.key, 4000)
        log = []
        assert not ego._close_idle(bridge=b, log=log.append) and "передана" in log[-1]
        fb.pages = [p for p in fb.pages if p["label"] != r["label"]]          # вкладку закрыли
        assert ego._close_idle(bridge=b, log=log.append)
    finally:
        fb.srv.shutdown()


def test_parallel_launch_starts_one_window(tmp_path, monkeypatch):
    """Две группы проверки (КАД и mos-gorsud.ru) одновременно открывают окно: запускается одно."""
    import threading
    started = []
    up = threading.Event()
    w = cdp.ChromeWindow(tmp_path / "p", 65001, exe="x")
    monkeypatch.setattr(cdp.ChromeWindow, "running", lambda self: up.is_set())

    def fake_launch(self, url, wait):
        started.append(url)
        time.sleep(0.3)
        up.set()
        return True
    monkeypatch.setattr(cdp.ChromeWindow, "_launch", fake_launch)
    ths = [threading.Thread(target=w.launch) for _ in range(4)]
    [x.start() for x in ths]
    [x.join() for x in ths]
    assert len(started) == 1


def test_kad_launches_minimized(monkeypatch):
    from courtmon import kad
    calls = []

    class W:
        key = "chrome-1"

        def __init__(self, *a, **k):
            pass

        def running(self):
            return False

        def launch(self, url="about:blank", wait=15, minimized=False):
            calls.append(minimized)
            raise cdp.CdpError("нет Chrome")
    monkeypatch.setattr(cdp, "Chrome", W)
    assert kad._browser_html(9, "https://kad.arbitr.ru/Card/x") is None
    assert calls == [True]


def test_minimize_on_headless_is_harmless(browser):
    browser.minimize()                       # без окна - без ошибки
    assert browser.running()


@pytest.mark.parametrize("mark,stays", [("handoff", True), ("hold", True), ("old", False), ("other-tab", False)])
def test_bridge_respects_program_marks(tmp_path, mark, stays):
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен")
    keep = tmp_path / "keep"
    keep.mkdir()
    key = ego.ego_key()
    at = time.time() - (cdp.HANDOFF_TTL_S + 10 if mark == "old" else 0)
    target = "p9" if mark == "other-tab" else "p1"
    name = f"hold-{key}-1-1" if mark == "hold" else f"handoff-{key}-{target}"
    (keep / name).write_text(json.dumps({"reason": "подача", "target": target, "at": at}), encoding="utf-8")
    js = ego.render_bridge(_free_port(), "tok", idle_ms=300, state=tmp_path / "live.json", keep_dir=keep)
    script = tmp_path / "bridge.mjs"
    script.write_text(HARNESS % json.dumps({"focus": False}) + js, encoding="utf-8")
    p = subprocess.Popen([node, str(script)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        out, _ = p.communicate(timeout=4)
        exited = True
    except subprocess.TimeoutExpired:
        p.kill()
        out, _ = p.communicate()
        exited = False
    assert exited != stays, out.decode(errors="replace")


def test_mosforms_handoff_survives_step_change(state):
    """Многошаговая форма mos-gorsud.ru: смена адреса после «Продолжить» отметку не снимает - только закрытие
    вкладки или срок."""
    from courtmon import mosforms

    class T:
        key, target_id = "chrome-7", "T1"

        def eval(self, js, timeout=60):
            return "https://mos-gorsud.ru/lk/documents/add"
    mosforms._handoff(T())
    assert cdp.handoffs("chrome-7", [{"id": "T1", "url": "https://mos-gorsud.ru/lk/documents/add/step2"}])
    assert cdp.handoffs("chrome-7", [{"id": "T2", "url": "about:blank"}]) == []       # вкладку закрыли
