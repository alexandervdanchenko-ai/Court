"""Регистрация программы в Claude Desktop как локального MCP-сервера.

В файл настроек Claude Desktop (claude_desktop_config.json) добавляется запись
    "mcpServers": {"court-monitor": {"command": "<путь к CourtMonitor.exe>", "args": ["--mcp"]}}
Остальные настройки файла сохраняются. Claude Desktop нужно перезапустить (полностью — из значка в трее).
Версия Claude Desktop из Microsoft Store хранит настройки в папке пакета — запись делается и туда.
"""
import json
import os
import sys
from pathlib import Path

KEY = "court-monitor"


def config_paths():
    """Файлы настроек Claude Desktop на этом компьютере (существующие папки; если нет ни одной — обычная)."""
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
    """Команда запуска сервера: собранная программа — CourtMonitor.exe --mcp; из исходников — python main.py --mcp."""
    if getattr(sys, "frozen", False):
        return {"command": sys.executable, "args": ["--mcp"]}
    main = Path(__file__).resolve().parent.parent / "main.py"
    return {"command": sys.executable, "args": [str(main), "--mcp"]}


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
    entry = entry or server_entry()
    done = []
    for path in paths or config_paths():
        data = _load(path)
        servers = data.setdefault("mcpServers", {})
        if servers.get(KEY) == entry:
            done.append(path); continue
        servers[KEY] = entry
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            path.with_suffix(".json.bak").write_bytes(path.read_bytes())
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        done.append(path)
    return done


def uninstall(paths=None):
    done = []
    for path in paths or config_paths():
        data = _load(path)
        if KEY in (data.get("mcpServers") or {}):
            del data["mcpServers"][KEY]
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            done.append(path)
    return done


def status(paths=None):
    """'ok' — подключено к этой программе; 'other' — запись указывает на другой файл программы; 'none' — нет записи."""
    entry = server_entry()
    best = "none"
    for path in paths or config_paths():
        try:
            cur = (_load(path).get("mcpServers") or {}).get(KEY)
        except Exception:  # noqa
            continue
        if cur == entry:
            return "ok"
        if cur:
            best = "other"
    return best
