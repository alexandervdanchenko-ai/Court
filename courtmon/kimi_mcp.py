"""Подключение программы к Kimi (Kimi Work, Kimi Code) через файл настроек MCP.

Kimi Code и десктопный Kimi Work читают файл mcp.json: пользовательский уровень - $KIMI_CODE_HOME/mcp.json
или ~/.kimi-code/mcp.json. Сюда записываются два HTTP-коннектора программы (court-monitor, ego-browser),
запущенные одним процессом «CourtMonitor.exe --mcp-http-all» на 127.0.0.1 (фиксированные порта 8765/8766,
courtmon/mcp_http.py); ключ доступа - заголовок Authorization: Bearer (токен из файла mcp-http.json
рабочей папки программы). После записи перезапустите Kimi Work или начните новый сеанс Kimi Code;
статус подключения в Kimi Code - команда «/mcp».

Транспорт HTTP, а не stdio: у Kimi на Windows были сбои stdio-подключений MCP, а локальный HTTP
надёжнее и не требует, чтобы Kimi запускал процессы программы.
"""
import json
import os
from pathlib import Path

from . import mcp_http as _http

KEY = "court-monitor"
EGO_KEY = "ego-browser"
KEYS = (KEY, EGO_KEY)


def config_paths():
    """Файл настроек MCP Kimi на этом компьютере (пользовательский уровень)."""
    home = (os.environ.get("KIMI_CODE_HOME") or "").strip()
    if home:
        return [Path(home) / "mcp.json"]
    return [Path.home() / ".kimi-code" / "mcp.json"]


def _ports():
    servers = (_http._load_state().get("servers") or {})
    pc = (servers.get(KEY) or {}).get("port") or _http.DEFAULT_PORT
    pe = (servers.get(EGO_KEY) or {}).get("port") or _http.DEFAULT_EGO_PORT
    return int(pc), int(pe)


def entries():
    """Записи серверов программы: HTTP на 127.0.0.1, ключ - заголовок Authorization: Bearer."""
    token = _http.http_token()
    pc, pe = _ports()

    def entry(port):
        return {"url": "http://127.0.0.1:%d/mcp" % port,
                "headers": {"Authorization": "Bearer " + token}}
    return {KEY: entry(pc), EGO_KEY: entry(pe)}


def _load(path: Path):
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8-sig").strip()
    if not text:
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: неожиданный формат файла настроек")
    return data


def install(paths=None):
    """Добавить (обновить) записи о программе. Возвращает список изменённых файлов."""
    want = entries()
    done = []
    for path in paths or config_paths():
        data = _load(path)
        servers = data.setdefault("mcpServers", {})
        if all(servers.get(k) == v for k, v in want.items()):
            done.append(path); continue
        servers.update(want)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            path.with_suffix(".json.bak").write_bytes(path.read_bytes())
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        done.append(path)
    return done


def uninstall(paths=None):
    """Снять только свои записи (чужие серверы не трогаются). Возвращает изменённые файлы."""
    done = []
    for path in paths or config_paths():
        data = _load(path)
        if any(k in (data.get("mcpServers") or {}) for k in KEYS):
            for k in KEYS:
                data["mcpServers"].pop(k, None)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            done.append(path)
    return done


def status(paths=None):
    """'ok' - записи указывают на эту программу; 'other' - записи есть, но другие; 'none' - нет записи."""
    want = entries()
    best = "none"
    for path in paths or config_paths():
        try:
            servers = _load(path).get("mcpServers") or {}
        except Exception:  # noqa - чужой или повреждённый файл не трогается
            continue
        if all(servers.get(k) == v for k, v in want.items()):
            return "ok"
        if KEY in servers or EGO_KEY in servers:
            best = "other"
    return best


def check(repair=False):
    """Где лежит файл настроек MCP Kimi и в каком состоянии записи программы. repair=True - дописать
    недостающее (нужен перезапуск Kimi Work или новый сеанс Kimi Code)."""
    want = entries()
    files = []
    for path in config_paths():
        item = {"path": str(path), "exists": path.exists()}
        try:
            servers = _load(path).get("mcpServers") or {}
            item["connectors"] = {k: ("ok" if servers.get(k) == want[k] else
                                      "другая запись" if k in servers else "нет записи") for k in KEYS}
        except Exception as ex:  # noqa
            item["error"] = str(ex)
        files.append(item)
    res = {"files": files, "status": status(),
           "note": "записи указывают на 127.0.0.1; перед работой запустите CourtMonitor.exe --mcp-http-all"}
    if repair:
        res["repaired"] = [str(p) for p in install()]
        res["status"] = status()
        res["note"] = ("записи обновлены; перезапустите Kimi Work или начните новый сеанс Kimi Code; "
                       "коннекторы программы запускаются ключом --mcp-http-all")
    return res
