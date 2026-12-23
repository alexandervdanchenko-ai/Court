"""Регистрация программы в Claude Desktop как локального MCP-сервера.

В файл настроек Claude Desktop (claude_desktop_config.json) добавляются три записи:
    "mcpServers": {"court-monitor": {"command": "<путь к CourtMonitor.exe>", "args": ["--mcp"]},
                   "consultant": {"command": "<путь к CourtMonitor.exe>", "args": ["--mcp-consultant"]},
                   "consultant-flash": {"command": "<путь к CourtMonitor.exe>", "args": ["--mcp-flash"]}}
(«consultant» - КонсультантПлюс онлайн и API, «consultant-flash» - КонсультантПлюс на флешке; см. mcp_consultant.py).
Остальные настройки файла сохраняются. Claude Desktop нужно перезапустить (полностью — из значка в трее).
Версия Claude Desktop из Microsoft Store хранит настройки в папке пакета — запись делается и туда.
"""
import json
import os
import sys
from pathlib import Path

from .product_scope import mcp_names
from .pilot_integrations import active as pilot_active, notice as pilot_notice
KEYS = mcp_names()
KEY, CONSULTANT_KEY, FLASH_KEY = KEYS


def config_paths():
    """Файлы настроек Claude Desktop на этом компьютере (существующие папки; если нет ни одной — обычная)."""
    if pilot_active():
        return []
    out = []
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            out.append(Path(appdata) / "Claude" / "claude_desktop_config.json")
        local = os.environ.get("LOCALAPPDATA")
        if local:
            pk = Path(local) / "Packages"
            if pk.exists():
                for p in pk.glob("Claude_*"):
                    out.append(p / "LocalCache" / "Roaming" / "Claude" / "claude_desktop_config.json")
    elif sys.platform == "darwin":
        out.append(Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json")
    else:
        out.append(Path.home() / ".config" / "Claude" / "claude_desktop_config.json")
    found = [p for p in out if p.parent.exists()]
    return found or out[:1]


def server_entry():
    """Команда запуска сервера: собранная программа — CourtMonitor.exe --mcp (в новой раскладке - постоянный
    запускатель, не exe версии: запись не должна меняться при обновлении); из исходников — python main.py --mcp."""
    if getattr(sys, "frozen", False):
        from .paths import external_path
        return {"command": str(external_path()), "args": ["--mcp"]}
    main = Path(__file__).resolve().parent.parent / "main.py"
    return {"command": sys.executable, "args": [str(main), "--mcp"]}


def entries(entry=None):
    """Записи коннекторов: court-monitor (entry), consultant и consultant-flash (та же команда с ключами
    --mcp-consultant и --mcp-flash)."""
    entry = entry or server_entry()

    def with_flag(flag):
        return dict(entry, args=[flag if a == "--mcp" else a for a in entry.get("args") or []])
    return {KEY: entry, CONSULTANT_KEY: with_flag("--mcp-consultant"), FLASH_KEY: with_flag("--mcp-flash")}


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


def install(paths=None, entry=None):
    """Добавить (обновить) запись о программе. Возвращает список изменённых файлов."""
    if pilot_active():
        raise RuntimeError(pilot_notice("Подключение MCP"))
    want = entries(entry)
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
        done.append(path)
    return done


def retarget(paths=None):
    """После установки новой раскладки: записи программы, которые уже есть (на прежний exe), переводятся на
    запускатель. Если записей нет (коннекторы не подключались), ничего не добавляется. Возвращает изменённые файлы."""
    if pilot_active():
        return []
    out = []
    for path in paths or config_paths():
        try:
            servers = _load(path).get("mcpServers") or {}
        except Exception:  # noqa - чужой или повреждённый файл не трогается
            continue
        if any(k in servers for k in KEYS):
            out += install([path])
    return out


def remove_pointing_to(command, paths=None):
    """При удалении программы: снять только свои записи, команда которых - этот файл (другие установки и чужие
    коннекторы не трогаются). Возвращает изменённые файлы."""
    if pilot_active():
        return []
    done = []
    target = os.path.normcase(os.path.abspath(str(command)))
    for path in paths or config_paths():
        try:
            data = _load(path)
        except Exception:  # noqa
            continue
        servers = data.get("mcpServers") or {}
        mine = [k for k in KEYS if isinstance(servers.get(k), dict) and
                os.path.normcase(os.path.abspath(str(servers[k].get("command") or ""))) == target]
        if mine:
            for k in mine:
                servers.pop(k, None)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            done.append(path)
    return done


def uninstall(paths=None):
    if pilot_active():
        raise RuntimeError(pilot_notice("Отключение MCP"))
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
    """'ok' — подключено к этой программе; 'other' — запись указывает на другой файл программы; 'none' — нет записи."""
    if pilot_active():
        return pilot_notice("Проверка MCP")
    want = entries()
    best = "none"
    for path in paths or config_paths():
        try:
            servers = _load(path).get("mcpServers") or {}
        except Exception:  # noqa
            continue
        if all(servers.get(k) == v for k, v in want.items()):
            return "ok"
        if servers.get(KEY):
            best = "other"
    return best


def check(repair=False):
    """Где лежат файлы настроек Claude Desktop и какие коннекторы программы в них записаны (без переменных
    окружения и других секретов). repair=True - дописать недостающие записи (нужен перезапуск Claude Desktop)."""
    if pilot_active():
        return {"status": "pilot", "files": [], "note": pilot_notice("Проверка MCP")}
    want = entries()
    files = []
    for path in config_paths():
        item = {"path": str(path), "exists": path.exists()}
        try:
            servers = _load(path).get("mcpServers") or {}
            item["servers"] = sorted(servers)
            item["connectors"] = {k: ("ok" if servers.get(k) == want[k] else
                                      "другая команда" if k in servers else "нет записи") for k in KEYS}
            item["commands"] = {k: {"command": (servers.get(k) or {}).get("command"),
                                    "args": (servers.get(k) or {}).get("args")} for k in KEYS if k in servers}
        except Exception as ex:  # noqa
            item["error"] = str(ex)
        files.append(item)
    res = {"expected_command": want[KEY]["command"], "files": files, "status": status()}
    if repair:
        res["repaired"] = [str(p) for p in install()]
        res["status"] = status()
        res["note"] = "записи обновлены; полностью перезапустите Claude Desktop (значок в трее → Выход)"
    return res
