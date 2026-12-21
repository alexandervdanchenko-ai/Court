"""Отдельный коннектор «ego-browser» (EgoBrowserMCP): управление браузером ego lite из ИИ-клиента.

    CourtMonitor.exe --mcp-ego        транспорт stdio (Claude Desktop, локальные агенты)
    CourtMonitor.exe --mcp-ego-http   транспорт HTTP: 127.0.0.1 с ключом доступа (туннель, удалённые клиенты)

Инструменты - тонкая обёртка над мостом ego (courtmon/ego.py): открыть вкладку, перейти по адресу, выполнить
JavaScript, сырой вызов протокола DevTools, снимок вкладки, список вкладок, закрытие вкладок программы. Мост
работает только в пространстве задач «CourtMonitor» (чужие пространства и вкладки пользователя не трогает),
запускается при первом обращении (около 2 с) и сам завершается после 20 минут простоя; входы на сайты хранятся
в профиле ego. Отправку форм выполняет пользователь: коннектор кнопку «Отправить» не нажимает.
"""
import json
from pathlib import Path

from .mcp_server import Server, main as _main, _cut, _s, S, I, MAX_TEXT, _inside_case_folders

SERVER_NAME = "ego-browser"

RULES = ("Работайте только во вкладках программы (ego_pages) и не закрывайте чужие вкладки. Перед отправкой формы "
         "на сайте передайте её пользователю: проверить и нажать кнопку отправки самостоятельно. Для типовых "
         "действий программы (реестр дел, обращения ГАС «Правосудие», формы mos-gorsud.ru) используйте инструменты "
         "коннектора «court-monitor» - этот коннектор для сценариев, которых в программе нет.")

INSTRUCTIONS = (
    "Браузер ego lite как исполнитель сценариев на сайтах: открыть вкладку (ego_open), перейти по адресу "
    "(ego_goto), текст страницы (ego_content), выполнить JavaScript (ego_eval), сырой вызов протокола DevTools "
    "(ego_cdp), снимок вкладки в файл PNG (ego_screenshot), список вкладок (ego_pages), состояние моста "
    "(ego_status), закрытие вкладок программы (ego_finish). Вкладка указывается меткой label из ego_pages; без "
    "метки команда выполняется на первой вкладке программы. Мост запускается при первом обращении, входы на "
    "сайты - из профиля ego. " + RULES)


# ---------------------------------------------------------------- вспомогательное
def _eg():
    from .ego import Ego
    return Ego()


def _ensure(eg=None):
    """Мост ego: запустить, если ещё не работает (около 2 с; нужен установленный и настроенный ego lite)."""
    eg = eg or _eg()
    if not eg.running():
        eg.launch()
    return eg


def _label(eg, a):
    """Метка вкладки: явная label либо первая вкладка программы."""
    lab = (a.get("label") or "").strip()
    if lab:
        return lab
    pages = eg.rpc("pages", timeout=20) or []
    if pages:
        return pages[0].get("label")
    raise ValueError("нет вкладок программы в ego: откройте страницу (ego_open)")


def _url(u, blank=False):
    u = (u or "").strip()
    if blank and u in ("", "about:blank"):
        return u or "about:blank"
    if not u.lower().startswith(("http://", "https://")):
        raise ValueError("открыть можно только адрес http(s): " + u[:80])
    return u


def _timeout_ms(a, default=60000):
    return max(1000, min(int(a.get("timeout_ms") or default), 300000))


def _within(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


def _shot_path(db, p):
    """Снимок - только в рабочую папку программы или в папку дела (как документы из инструментов court-monitor)."""
    from .paths import app_dir
    path = Path(p or "")
    if path.suffix.lower() != ".png":
        path = path.with_suffix(".png")
    if not (_inside_case_folders(db, path) or _within(path, app_dir())):
        raise ValueError("снимок сохраняется только в рабочую папку программы или в папку дела")
    return path


# ---------------------------------------------------------------- инструменты
def t_status(db, a):
    from . import ego as EG
    eg = EG.Ego()
    out = {"ego_cli": EG.cli_path(), "space": EG.SPACE, "bridge_running": eg.running()}
    if out["bridge_running"]:
        try:
            out["space_id"] = eg.rpc("ping", timeout=5).get("space")
            out["pages"] = eg.rpc("pages", timeout=10)
        except Exception:  # noqa - состояние моста уже отражено bridge_running
            pass
    return out


def t_pages(db, a):
    eg = _ensure()
    return {"space": eg.space, "pages": eg.rpc("pages", timeout=20) or []}


def t_open(db, a):
    eg = _ensure()
    r = eg.rpc("open", url=_url(a.get("url"), blank=True), fresh=a.get("fresh") is True,
               timeout_ms=_timeout_ms(a, 40000))
    return {"label": r.get("label")}


def t_goto(db, a):
    eg = _ensure()
    eg.rpc("goto", label=_label(eg, a), url=_url(a.get("url")), timeout_ms=_timeout_ms(a, 40000))
    return {"done": True}


def t_eval(db, a):
    eg = _ensure()
    expr = (a.get("expression") or "").strip()
    if not expr:
        raise ValueError("пустой JavaScript-код")
    label = _label(eg, a)
    r = eg.rpc("cdp", label=label, method="Runtime.evaluate",
               params={"expression": expr, "returnByValue": True, "awaitPromise": True},
               timeout_ms=_timeout_ms(a)) or {}
    res = r.get("result") or {}
    val = res.get("value")
    if isinstance(val, str):
        val = _cut(val)
    return {"label": label, "type": res.get("type"), "value": val}


def t_content(db, a):
    eg = _ensure()
    label = _label(eg, a)
    r = eg.rpc("cdp", label=label, method="Runtime.evaluate",
               params={"expression": "document.body ? document.body.innerText : ''", "returnByValue": True},
               timeout_ms=_timeout_ms(a)) or {}
    text = ((r.get("result") or {}).get("value")) or ""
    return {"label": label, "text": _cut(text)}


def t_cdp(db, a):
    eg = _ensure()
    method = (a.get("method") or "").strip()
    if not method:
        raise ValueError("не указан метод протокола DevTools (например Page.captureSnapshot)")
    params = a.get("params") or {}
    if isinstance(params, str):
        params = json.loads(params) if params.strip() else {}
    label = _label(eg, a)
    r = eg.rpc("cdp", label=label, method=method, params=params, timeout_ms=_timeout_ms(a))
    return {"label": label, "response_json": _cut(json.dumps(r, ensure_ascii=False, default=str))}


def t_screenshot(db, a):
    eg = _ensure()
    path = _shot_path(db, a.get("path"))
    eg.rpc("screenshot", label=_label(eg, a), path=str(path), timeout=120)
    return {"saved": str(path)}


def t_finish(db, a):
    eg = _ensure()
    eg.rpc("finish", timeout=30)
    if a.get("quit") is True:
        try:
            eg.rpc("quit", timeout=10, _activity=False)
        except Exception:  # noqa
            pass
    return {"closed": True, "note": "входы на сайты сохранены в профиле ego"}


# ---------------------------------------------------------------- описание инструментов
B = {"type": "boolean"}
LABEL = dict(S, description="метка вкладки из ego_pages; без неё - первая вкладка программы")
TIMEOUT = dict(I, description="ожидание ответа вкладки, мс (по умолчанию 60000, не больше 300000)")

TOOLS = [
    ("ego_status", "Состояние связи с ego lite: найдена ли команда ego-browser, запущен ли мост, пространство "
                   "задач и его вкладки. Мост не запускает.",
     _s({}), t_status, True),
    ("ego_pages", "Вкладки программы в ego (метка, адрес, заголовок). Мост запускается при первом обращении.",
     _s({}), t_pages, True),
    ("ego_open", "Открыть адрес во вкладке программы и вернуть её метку. fresh=true - всегда новая вкладка; "
                 "иначе мост переиспользует пустую вкладку. Открыть можно только адрес http(s).",
     _s({"url": dict(S, description="адрес http(s); about:blank - пустая вкладка"),
         "fresh": B, "timeout_ms": TIMEOUT}, ["url"]), t_open, False),
    ("ego_goto", "Перейти по адресу http(s) во вкладке программы.",
     _s(dict(LABEL, url=dict(S, description="адрес http(s)"), timeout_ms=TIMEOUT), ["url"]), t_goto, False),
    ("ego_content", "Текст страницы вкладки (так, как его видит пользователь). Для частей страницы и ожидания "
                    "элемента используйте ego_eval.",
     _s(dict(LABEL, timeout_ms=TIMEOUT)), t_content, True),
    ("ego_eval", "Выполнить JavaScript во вкладке и вернуть результат (returnByValue, awaitPromise). Для чтения "
                 "страницы, ожидания элемента и простых действий, которых нет среди инструментов программы.",
     _s(dict(LABEL, expression=dict(S, description="код JavaScript"), timeout_ms=TIMEOUT), ["expression"]),
     t_eval, False),
    ("ego_cdp", "Сырой вызов протокола DevTools во вкладке (method - например Page.captureSnapshot, "
                "Network.enable; params - объект параметров). Для задач, которые не решает ego_eval.",
     _s(dict(LABEL, method=dict(S, description="метод протокола DevTools"),
             params={"type": "object"}, timeout_ms=TIMEOUT), ["method"]), t_cdp, False),
    ("ego_screenshot", "Снимок вкладки в файл PNG: путь в рабочей папке программы или в папке дела.",
     _s(dict(LABEL, path=dict(S, description="куда сохранить; расширение .png добавляется")), ["path"]),
     t_screenshot, False),
    ("ego_finish", "Закрыть все вкладки программы (входы на сайты сохраняются в профиле ego); мост завершится "
                   "по простою. quit=true - остановить мост сразу.",
     _s({"quit": B}), t_finish, False),
]

EGO = Server(SERVER_NAME, "Браузер ego lite (EgoBrowserMCP)", INSTRUCTIONS, TOOLS)


def main():
    from .mcp_server import _log_state
    _log_state["name"] = "mcp-ego.log"        # журнал stdio-коннектора (HTTP - mcp-http-ego-browser.log, courtmon/mcp_http.py)
    return _main(EGO)


def main_http(port=None):
    from .mcp_http import main_http as _main_http
    return _main_http(EGO, port=port)
