"""Браузер ego lite (Citro Labs) как исполнитель всех сценариев программы на сайтах.

С 0.67.2 программа по умолчанию не запускает собственное окно Chrome (см. cdp.py), а работает в ego, который и так
открыт для других автономных задач. У ego нет обычного порта управления (DevTools): связь с ним идёт только через
его службу и команду «ego-browser nodejs». Поэтому программа один раз запускает в ego небольшой сценарий-мост
(BRIDGE_JS ниже): он держит своё пространство задач «CourtMonitor», слушает 127.0.0.1 с ключом доступа и выполняет
те же команды протокола DevTools (Runtime.evaluate, Page.navigate, Network.*, DOM.setFileInputFiles, Input.*),
что раньше программа посылала окну Chrome. Классы Ego и EgoTab повторяют интерфейс cdp.ChromeWindow и cdp.Tab,
поэтому сценарии сайтов (mos-gorsud.ru, КАД, ГАС «Правосудие», личные кабинеты, справочник судов) не менялись.

Совместная работа с другими задачами ego: программа работает только в своём пространстве (чужие пространства и
вкладки пользователя не трогает), открывает не больше нужного числа вкладок и закрывает их; при простое мост сам
закрывает вкладки программы и завершается, при следующем обращении запускается снова (около 2 секунд). Входы на
сайты (Госуслуги, mos.ru) хранятся в профиле ego и сохраняются между запусками.
"""
import json
import os
import secrets
import shutil
import socket
import subprocess
import time
from pathlib import Path

from . import personal_test_scope as _test_scope
from .cdp import PAGE_STATE_JS, CdpError, _deny_reserved_path, _reserved_test_path
from .lazynet import requests   # requests - при первом сетевом обращении (W6-A, backlog №8)

SPACE = "CourtMonitor"
IDLE_MINUTES = 20            # после стольких минут без команд мост закрывает вкладки программы и завершается


# ---------------------------------------------------------------- поиск ego на компьютере
def _home():
    return Path(os.environ.get("USERPROFILE") or Path.home())


def _link_target(d):
    """Цель точки соединения (junction) или символьной ссылки d без прохода через неё, иначе None.

    ego хранит текущую версию за точкой соединения active_version_dir. Windows 11 может запрещать процессу
    проходить через «недоверенную» точку соединения (WinError 448, ERROR_UNTRUSTED_MOUNT_POINT), поэтому путь
    к ego-browser строится по цели ссылки, а не через саму ссылку. os.readlink читает цель, не проходя её."""
    try:
        t = os.readlink(d)
    except (OSError, ValueError, NotImplementedError):
        return None
    t = str(t)
    for pre in ("\\\\?\\UNC\\", "\\\\?\\", "\\??\\"):
        if t.startswith(pre):
            t = ("\\\\" + t[len(pre):]) if "UNC" in pre else t[len(pre):]
            break
    tp = Path(t)
    return tp if tp.is_absolute() else Path(d).parent / tp


def _is_file(p) -> bool:
    try:
        return os.path.isfile(p)
    except (OSError, ValueError):
        return False


def cli_path():
    """Путь к команде ego-browser (её регистрирует ego lite при первоначальной настройке) или None."""
    _test_scope.deny_unverified_external_operation()
    base = _home() / ".local" / "share" / "ego"
    link = base / "active_version_dir"
    dirs = []
    real = _link_target(link)
    if real is not None:
        dirs.append(real)              # сначала настоящая папка версии - без прохода через точку соединения
    dirs.append(link)
    for d in dirs:
        for name in ("ego-browser.exe", "ego-browser"):
            c = d / name
            if _is_file(c):
                return str(c)
    p = shutil.which("ego-browser")
    if p:
        p = os.path.abspath(p)
        real = _link_target(Path(p).parent)
        if real is not None and _is_file(real / Path(p).name):
            return str(real / Path(p).name)
        return p
    return None


def exe_path():
    """Путь к самому браузеру ego.exe (для открытия ссылок) или None."""
    _test_scope.deny_unverified_external_operation()
    from .browser import find
    return find("ego")


def available() -> bool:
    _test_scope.deny_unverified_external_operation()
    return bool(cli_path())


# ---------------------------------------------------------------- мост
BRIDGE_JS = r"""// Мост между программой CourtMonitor и браузером ego lite.
// Выполняется командой «ego-browser nodejs» (программа подставляет значения __ПОЛЕЙ__ и передаёт текст на вход).
// Слушает только 127.0.0.1; каждый запрос должен содержать ключ доступа. Программа работает в одном своём
// пространстве задач ego (не трогает чужие пространства и вкладки пользователя), держит в нём свои вкладки
// и закрывает их после работы. При долгом простое мост сам закрывает свои вкладки и завершается.
const http = await import("node:http");
const fs = await import("node:fs/promises");

const PORT = __PORT__;
const TOKEN = __TOKEN__;
const SPACE = __SPACE__;
const IDLE_MS = __IDLE_MS__;
const STATE = __STATE__;
const STATE_JS = __STATE_JS__;
const KEEP_DIR = __KEEP_DIR__;
const KEEP_KEY = __KEEP_KEY__;
const HANDOFF_MS = __HANDOFF_MS__;
const HOLD_MS = __HOLD_MS__;

const task = await taskSpace(SPACE);
let last = Date.now();
let quitting = false;

const busyCodes = /EGO_(TASK_SPACE_INACTIVE|USER_CONTROL|NOT_ASSIGNED|TASK_SPACE_UNASSIGNED)|handOff|user (has )?taken control/i;

function page(label) {
  if (!label) throw new Error("не указана вкладка");
  return task.page(label);
}

async function list() {
  const out = [];
  for (const p of await task.pages()) {
    let url = "", title = "";
    try { url = await p.url(); } catch {}
    try { title = await p.title(); } catch {}
    out.push({ label: p.label, url, title });
  }
  return out;
}

async function handle(q) {
  switch (q.op) {
    case "ping":
      return { space: task.spaceId, name: SPACE };
    case "pages":
      return await list();
    case "open": {
      // Первая вкладка нового пространства (p1) пустая - используем её, иначе открываем новую.
      let p = null;
      for (const x of await task.pages()) {
        let u = "";
        try { u = await x.url(); } catch {}
        if (!q.fresh && (u === "about:blank" || u.startsWith("chrome://new-tab-page") || u === "")) { p = x; break; }
      }
      if (!p) p = await task.newPage();
      if (q.url && q.url !== "about:blank") {
        await p.cdp("Page.navigate", { url: q.url }, { timeout: q.timeout_ms || 40000 });
      }
      return { label: p.label };
    }
    case "cdp":
      return await page(q.label).cdp(q.method, q.params || {}, { timeout: q.timeout_ms || 60000 });
    case "events":
      return await page(q.label).events();
    case "goto":
      await page(q.label).goto(q.url, { timeout: q.timeout_ms || 40000 });
      return true;
    case "screenshot":
      return await page(q.label).screenshot({ path: q.path });
    case "close":
      // A refused close is an error, not success. Already-closed labels are idempotent.
      if ((await task.pages()).some((p) => p.label === q.label)) await page(q.label).close();
      return true;
    case "finish":
      // Refused close must stop the finish/quit sequence, not kill user-controlled tabs.
      for (const p of await task.pages()) await p.close();
      return true;
    case "quit":
      quitting = true;
      return true;
    default:
      throw new Error("неизвестная команда: " + q.op);
  }
}

const srv = http.createServer(async (req, res) => {
  let body = "";
  for await (const c of req) body += c;
  res.setHeader("content-type", "application/json; charset=utf-8");
  let q;
  try { q = JSON.parse(body || "{}"); } catch { res.end(JSON.stringify({ ok: false, error: "неверный запрос" })); return; }
  if (q.token !== TOKEN) { res.statusCode = 403; res.end(JSON.stringify({ ok: false, error: "нет доступа" })); return; }
  last = Date.now();
  try {
    const r = await handle(q);
    res.end(JSON.stringify({ ok: true, r }));
  } catch (e) {
    const msg = String((e && (e.code ? e.code + ": " : "") + (e.message || e)) || e);
    res.end(JSON.stringify({ ok: false, error: msg, user: busyCodes.test(msg) }));
  }
  last = Date.now();
});

await new Promise((resolve, reject) => { srv.once("error", reject); srv.listen(PORT, "127.0.0.1", resolve); });
await fs.writeFile(STATE, JSON.stringify({ port: PORT, space: task.spaceId, started: new Date().toISOString() }), "utf8");

// Простой: вкладки программы не закрываются, пока пользователь работает в пространстве (фокус) или на вкладке
// вход, капча, заполненная форма или выбранный файл (план оптимизации, раздел 7.5). Состояние не определилось -
// сохраняем вкладки пользователя, а не угадываем отсутствие работы.
// Отметки программы (общая папка состояния браузера): «форма передана человеку» и «вход / капча / подача».
async function marked(labels) {
  if (!KEEP_DIR) return false;
  try {
    for (const n of await fs.readdir(KEEP_DIR)) {
      const ho = n.startsWith("handoff-" + KEEP_KEY + "-"), hd = n.startsWith("hold-" + KEEP_KEY + "-");
      if (!ho && !hd) continue;
      try {
        const d = JSON.parse(await fs.readFile(KEEP_DIR + "/" + n, "utf8"));
        if (Date.now() - Number(d.at || 0) * 1000 > (ho ? HANDOFF_MS : HOLD_MS)) continue;
        if (ho && d.target && !labels.includes(String(d.target))) continue;
        return true;
      } catch {}
    }
  } catch {}
  return false;
}

async function keepOpen() {
  try {
    const labels = (await task.pages()).map((p) => String(p.label));
    if (await marked(labels)) return true;
  } catch { return true; }
  try {
    for (const p of await task.pages()) {
      const r = await p.cdp("Runtime.evaluate", { expression: STATE_JS, returnByValue: true }, { timeout: 10000 });
      const st = r && r.result ? r.result.value : null;
      if (!st) {
        const u = await p.url();
        if (u === "about:blank" || u.startsWith("chrome://new-tab-page")) continue;
        return true;
      }
      if (st.focus || st.captcha || st.login || st.form) return true;
    }
  } catch { return true; }
  return false;
}

while (!quitting) {
  if (Date.now() - last >= IDLE_MS) {
    if (await keepOpen()) last = Date.now();
    else break;
  }
  await new Promise((r) => setTimeout(r, 1000));
}
srv.close();
try { await task.finish({ keep: [] }); } catch {}
try { await fs.unlink(STATE); } catch {}
process.exit(0);
"""


def _state_file():
    _test_scope.deny_unverified_external_operation()
    from .paths import app_dir
    d = app_dir() / "ego"
    _deny_reserved_path(d)
    d.mkdir(parents=True, exist_ok=True)
    return d / "bridge.json"


def _free_port():
    _test_scope.deny_unverified_external_operation()
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def render_bridge(port, token, space=SPACE, idle_ms=IDLE_MINUTES * 60000, state="", keep_dir=None):
    """Текст сценария-моста с подставленными значениями (значения - литералы JSON, без кода). keep_dir - папка
    отметок программы (cdp.state_dir); по умолчанию - текущая."""
    _test_scope.deny_unverified_external_operation()
    if str(space).casefold() == _test_scope.TEST_NAMESPACE.casefold():
        raise CdpError("Пространство персональной тестовой версии не принадлежит рабочей программе.")
    _deny_reserved_path(state)
    _deny_reserved_path(keep_dir)
    from . import cdp
    if keep_dir is None:
        try:
            keep_dir = cdp.state_dir()
        except OSError:
            keep_dir = ""
    vals = {"__PORT__": str(int(port)), "__TOKEN__": json.dumps(token), "__SPACE__": json.dumps(space, ensure_ascii=False),
            "__IDLE_MS__": str(int(idle_ms)), "__STATE__": json.dumps(str(state).replace("\\", "/"), ensure_ascii=False),
            "__STATE_JS__": json.dumps(PAGE_STATE_JS, ensure_ascii=False),
            "__KEEP_DIR__": json.dumps(str(keep_dir).replace("\\", "/") if keep_dir else "", ensure_ascii=False),
            "__KEEP_KEY__": json.dumps(ego_key(space), ensure_ascii=False),
            "__HANDOFF_MS__": str(int(cdp.HANDOFF_TTL_S * 1000)), "__HOLD_MS__": str(int(cdp.HOLD_STALE_S * 1000))}
    js = BRIDGE_JS
    for k, v in vals.items():
        js = js.replace(k, v)
    return js


class Ego:
    """Браузер ego с интерфейсом cdp.ChromeWindow (running, launch, shutdown, pages, tab, background_tab)."""

    kind = "ego"

    def __init__(self, space=SPACE, state_file=None, cli=None):
        _test_scope.deny_unverified_external_operation()
        if str(space).casefold() == _test_scope.TEST_NAMESPACE.casefold():
            raise CdpError("Пространство персональной тестовой версии не принадлежит рабочей программе.")
        _deny_reserved_path(state_file)
        self.space = space
        self.state_file = Path(state_file) if state_file else _state_file()
        self.cli = cli
        self.port = None
        self._token = None
        self._load()

    # --- связь с мостом
    def _load(self):
        _test_scope.deny_unverified_external_operation()
        try:
            st = json.loads(self.state_file.read_text(encoding="utf-8"))
            self.port, self._token = int(st["port"]), st["token"]
        except (OSError, ValueError, KeyError, TypeError):
            self.port, self._token = None, None

    @property
    def key(self):
        return ego_key(self.space)

    def rpc(self, op, timeout=70, _activity=True, **kw):
        """Команда мосту. _activity=False - не отмечать работу программы (проверка связи, осмотр в close_idle)."""
        _test_scope.deny_unverified_external_operation()
        if not self.port:
            raise CdpError("Браузер ego не подключён.")
        if _activity and op != "ping":
            from .cdp import touch
            touch(self.key)
        try:
            r = requests.post(f"http://127.0.0.1:{self.port}/", json={"token": self._token, "op": op, **kw},
                              timeout=timeout, proxies={"http": None, "https": None})
            data = r.json()
        except requests.RequestException as ex:
            raise CdpError(f"Нет связи с браузером ego: {ex}")
        except ValueError:
            raise CdpError("Браузер ego ответил непонятно.")
        if not data.get("ok"):
            msg = data.get("error") or "ошибка ego"
            if data.get("user"):
                raise CdpError("ego ждёт действий пользователя (вход, код, капча или настройка ego): " + msg)
            raise CdpError(f"ego: {msg}")
        return data.get("r")

    def running(self) -> bool:
        _test_scope.deny_unverified_external_operation()
        self._load()
        if not self.port:
            return False
        try:
            return bool(self.rpc("ping", timeout=3))
        except CdpError:
            return False

    def launch(self, url="about:blank", wait=40, minimized=False):
        """minimized - для совместимости с cdp.ChromeWindow: мост ego своего окна не открывает."""
        _test_scope.deny_unverified_external_operation()
        if self.running():
            if url and url != "about:blank":
                self.rpc("open", url=url, fresh=True, timeout=60)
            return True
        cli = self.cli or cli_path()
        if not cli:
            raise CdpError("Не найден браузер ego lite (команда ego-browser). Установите ego lite с https://lite.ego.app "
                           "и пройдите первоначальную настройку либо выберите в настройках программы окно Chrome.")
        port, token = _free_port(), secrets.token_urlsafe(24)
        d = self.state_file.parent
        script = d / "bridge.mjs"
        live = d / "bridge-live.json"
        script.write_text(render_bridge(port, token, self.space, state=live), encoding="utf-8")
        self.state_file.write_text(json.dumps({"port": port, "token": token}), encoding="utf-8")
        try:
            os.chmod(self.state_file, 0o600)
        except OSError:
            pass
        flags = (0x08000000 | 0x00000200) if os.name == "nt" else 0    # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        log = open(d / "bridge.log", "w", encoding="utf-8", errors="replace")
        with open(script, "rb") as inp:
            subprocess.Popen([cli, "nodejs"], stdin=inp, stdout=log, stderr=subprocess.STDOUT, close_fds=True,
                             creationflags=flags)
        log.close()
        self.port, self._token = port, token
        t0 = time.time()
        while time.time() - t0 < wait:
            if self.running():
                if url and url != "about:blank":
                    self.rpc("open", url=url, timeout=60)
                return True
            time.sleep(0.5)
        try:
            out = (d / "bridge.log").read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            out = ""
        if "onboarding" in out.lower():
            raise CdpError("ego lite просит завершить первоначальную настройку: откройте окно ego, пройдите её и повторите.")
        raise CdpError("Браузер ego не ответил." + (f" {out[-300:]}" if out else ""))

    def shutdown(self):
        """Закрыть вкладки программы в ego и остановить мост (сам ego и чужие задачи не затрагиваются)."""
        _test_scope.deny_unverified_external_operation()
        if not self.running():
            return False
        try:
            self.rpc("quit", timeout=10, _activity=False)
        except CdpError:
            pass
        return True

    def close_tabs(self):
        _test_scope.deny_unverified_external_operation()
        if self.running():
            self.rpc("finish", timeout=30)

    def pages(self):
        _test_scope.deny_unverified_external_operation()
        try:
            return [{"type": "page", "url": p.get("url", ""), "title": p.get("title", ""), "id": p.get("label"),
                     "label": p.get("label")} for p in (self.rpc("pages", timeout=20) or [])]
        except CdpError as ex:
            raise CdpError(f"Нет связи с браузером ego: {ex}")

    def tab(self, host_prefix, url=None):
        _test_scope.deny_unverified_external_operation()
        for p in self.pages():
            if p.get("url", "").startswith(host_prefix):
                return EgoTab(self, p["label"])
        r = self.rpc("open", url=url or host_prefix, timeout=60)
        return EgoTab(self, r["label"])

    def background_tab(self, url="about:blank"):
        _test_scope.deny_unverified_external_operation()
        import contextlib
        from .cdp import hold, handoffs, handed_off_target

        @contextlib.contextmanager
        def ctx():
            with hold(self.key, "фоновая вкладка проверки"):
                # Get the exact label before navigating. If navigation fails we can still close it.
                r = self.rpc("open", url="about:blank", fresh=True, timeout=60)
                label = r["label"]
                try:
                    tab = EgoTab(self, label)
                    if url and url != "about:blank":
                        tab.call("Page.navigate", url=url, timeout=40)
                    yield tab
                finally:
                    # Never interfere with explicit user control; an ordinary transient
                    # failure permits just one repeat close of the same fresh label.
                    for _attempt in range(2):
                        if handed_off_target(self.key, label):
                            break
                        try:
                            self.rpc("close", label=label, timeout=20)
                            break
                        except CdpError as ex:
                            if "ждёт действий пользователя" in str(ex):
                                break
                            try:
                                pages = self.pages()
                                if label not in {p.get("id") for p in pages} or handoffs(self.key, pages):
                                    break
                            except CdpError:
                                break
        return ctx()


def ego_key(space=SPACE):
    return f"ego-{space}"


def close_idle(db=None, *, busy=False, next_job_in=None, idle_s=None, log=None) -> bool:
    """Контракт W5-A (как cdp.close_idle): только ego - вкладки и пространство задач CourtMonitor. Учитывает
    настройку чтения порталов «по интервалу» (gas.keep_browser_reason)."""
    _test_scope.deny_unverified_external_operation()
    keep = ""
    if db is not None:
        try:
            from .gas import keep_browser_reason
            keep = keep_browser_reason(db)
        except Exception as ex:  # noqa
            keep = f"настройки не прочитаны: {ex}"
    return _close_idle(idle_s=idle_s, busy=keep or busy, next_work_s=next_job_in, log=log)


def _close_idle(*, idle_s=None, busy=False, next_work_s=None, log=None, bridge=None) -> bool:
    """Закрытие по простою в ego (план 7.5): только вкладки и пространство задач CourtMonitor - команды мосту
    «finish» и «quit». Сам ego, другие пространства и вкладки пользователя не затрагиваются, процессы не
    завершаются. Не закрывается при работе программы (busy, признаки hold в любом процессе, простой меньше
    порога) и если на любой вкладке пространства фокус, вход, капча, заполненная форма или выбранный файл.
    Возвращает True, если вкладки закрыты и мост остановлен."""
    _test_scope.deny_unverified_external_operation()
    from . import cdp
    say = log or (lambda _m: None)
    idle_s = cdp.IDLE_CLOSE_S if idle_s is None else idle_s
    b = bridge or Ego()
    if (str(getattr(b, "space", "")).casefold() == _test_scope.TEST_NAMESPACE.casefold()
            or _reserved_test_path(getattr(b, "state_file", None))):
        return False
    if not b.running():
        return False
    why = cdp.idle_reason(b.key, idle_s=idle_s, busy=busy, next_work_s=next_work_s)
    if why:
        say(f"ego: вкладки программы не закрыты: {why}")
        return False
    try:
        pages = b.rpc("pages", timeout=20, _activity=False) or []
        ho = cdp.handoffs(b.key, [{"id": p.get("label"), "url": p.get("url", "")} for p in pages])
        if ho:
            say(f"ego: вкладки программы не закрыты: форма передана пользователю ({', '.join(sorted(set(ho)))})")
            return False
        for p in pages:
            r = b.rpc("cdp", timeout=20, _activity=False, label=p.get("label"), method="Runtime.evaluate",
                      params={"expression": PAGE_STATE_JS, "returnByValue": True}, timeout_ms=10000) or {}
            st = (r.get("result") or {}).get("value")
            if st is None and cdp._is_blank(p.get("url")):
                continue
            why = cdp.page_reason(st)
            if why:
                say(f"ego: вкладки программы не закрыты: {why} ({p.get('url', '')[:80]})")
                return False
    except CdpError as ex:
        say(f"ego: вкладки программы не закрыты: {ex}")
        return False
    why = cdp.idle_reason(b.key, idle_s=idle_s, busy=busy, next_work_s=next_work_s)
    if why:
        say(f"ego: вкладки программы не закрыты: {why}")
        return False
    try:
        b.rpc("finish", timeout=30, _activity=False)
        b.rpc("quit", timeout=10, _activity=False)
    except CdpError as ex:
        say(f"ego: {ex}")
        return False
    say(f"ego: вкладки и пространство задач {b.space} закрыты после простоя")
    return True


class EgoTab:
    """Вкладка программы в ego с интерфейсом cdp.Tab (call, eval, navigate, wait, wait_event, wait_for)."""

    def __init__(self, ego: Ego, label: str):
        _test_scope.deny_unverified_external_operation()
        self.ego = ego
        self.label = label
        self.events = []

    def close(self):
        pass                 # как у cdp.Tab: закрывается связь, а не вкладка

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def call(self, method, timeout=60, **params):
        _test_scope.deny_unverified_external_operation()
        return self.ego.rpc("cdp", timeout=timeout + 10, label=self.label, method=method, params=params,
                            timeout_ms=int(timeout * 1000)) or {}

    def _drain(self):
        _test_scope.deny_unverified_external_operation()
        try:
            evs = self.ego.rpc("events", timeout=20, label=self.label) or []
        except CdpError:
            return
        self.events.extend(evs)
        if len(self.events) > 2000:
            del self.events[:1000]

    eval = None              # заменяется ниже: та же логика, что у cdp.Tab
    navigate = None
    wait = None

    def wait_event(self, name, timeout=15):
        return self.wait_for(lambda ev: ev.get("method") == name, timeout)

    def wait_for(self, pred, timeout=15):
        _test_scope.deny_unverified_external_operation()
        t0 = time.time()
        while True:
            self._drain()
            for i, ev in enumerate(self.events):
                if pred(ev):
                    return self.events.pop(i)
            if time.time() - t0 >= timeout:
                return None
            time.sleep(0.3)


def _bind_tab_helpers():
    from .cdp import Tab
    EgoTab.eval = Tab.eval
    EgoTab.navigate = Tab.navigate
    EgoTab.wait = Tab.wait


_bind_tab_helpers()
