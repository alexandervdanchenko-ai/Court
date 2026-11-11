"""Регистрация программы в Claude Desktop как локального MCP-сервера.

В файл настроек Claude Desktop (claude_desktop_config.json) добавляются две записи:
    "mcpServers": {"court-monitor": {"command": "<путь к CourtMonitor.exe>", "args": ["--mcp"]},
                   "consultant": {"command": "<путь к CourtMonitor.exe>", "args": ["--mcp-consultant"]}}
(«consultant» - отдельный коннектор СПС КонсультантПлюс, см. mcp_consultant.py).
Остальные настройки файла сохраняются. Claude Desktop нужно перезапустить (полностью — из значка в трее).
Версия Claude Desktop из Microsoft Store хранит настройки в папке пакета — запись делается и туда.
"""
import json
import os
import sys
from pathlib import Path

KEY = "court-monitor"
CONSULTANT_KEY = "consultant"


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


def entries(entry=None):
    """Записи обоих коннекторов: court-monitor (entry) и consultant (та же команда с ключом --mcp-consultant)."""
    entry = entry or server_entry()
    cons = dict(entry, args=["--mcp-consultant" if a == "--mcp" else a for a in entry.get("args") or []])
    return {KEY: entry, CONSULTANT_KEY: cons}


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


def uninstall(paths=None):
    done = []
    for path in paths or config_paths():
        data = _load(path)
        if any(k in (data.get("mcpServers") or {}) for k in (KEY, CONSULTANT_KEY)):
            for k in (KEY, CONSULTANT_KEY):
                data["mcpServers"].pop(k, None)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            done.append(path)
    return done


def status(paths=None):
    """'ok' — подключено к этой программе; 'other' — запись указывает на другой файл программы; 'none' — нет записи."""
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
