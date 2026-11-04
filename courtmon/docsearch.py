"""«Поиск по документам» - локальный поиск по содержимому материалов дел (index_osr, форк Kensaku).

Комплект ставится установщиком в папку «index_osr» рядом с CourtMonitor.exe:
  kensaku.exe       - окно поиска и индексатор: работает в трее, следит за папками дел, распознаёт сканы (OCR);
  kensaku-cli.exe   - доступ программы к индексу (MCP по stdin/stdout): поиск и полный текст документов;
  tesseract\\, models\\ - распознавание (rus+eng) и многоязычная модель смысла.

Индекс и настройки индексатора хранятся в %LOCALAPPDATA%\\CourtMonitor\\Поиск по документам - вне OneDrive
(в индексе полный текст документов, синхронизировать его нельзя). Папки для индексации задаёт программа:
«Папка для дел», «Корни папок дел» и папки всех дел. В интернет индексатор не обращается.

Если комплекта нет (переносная сборка, старая установка), программа работает как прежде: поиск по материалам
идёт по собственному индексу (fileindex.py).
"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

BUNDLE_DIR = "index_osr"
GUI_EXE = "kensaku.exe" if os.name == "nt" else "kensaku"
CLI_EXE = "kensaku-cli.exe" if os.name == "nt" else "kensaku-cli"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0                      # CREATE_NO_WINDOW
DETACHED = (0x00000008 | 0x00000200) if os.name == "nt" else 0       # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
# Процесс MCP открывает индекс на чтение; новые файлы он видит сразу, но снимок имён и векторов обновляется
# только при новом запуске - поэтому процесс периодически перезапускается.
MCP_MAX_AGE = 600
MCP_TIMEOUT = 60


# ---------------------------------------------------------------- расположение
# Комплект - выпуск открытого репозитория index_osr, собранный GitHub Actions. Он скачивается программой по
# согласию пользователя (кнопка «Поиск по документам») и проверяется по SHA-256, закреплённой здесь: файл с
# другой суммой не устанавливается.
BUNDLE_RELEASE = "osr-build-5"
BUNDLE_ASSET = "index_osr-windows-x64.zip"
BUNDLE_SHA256 = "0627b559499e0a4a098dede367f033f5487c697a8b127a0263e1edbc733ea1d8"
BUNDLE_URL = (f"https://github.com/alexandervdanchenko-ai/index_osr/releases/download/{BUNDLE_RELEASE}/"
              f"{BUNDLE_ASSET}")
BUNDLE_SIZE_MB = 520


def _local_root() -> Path:
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "CourtMonitor"
    return Path.home() / ".local" / "share" / "CourtMonitor"


def install_dir() -> Path:
    """Куда программа ставит комплект: %LOCALAPPDATA%\\CourtMonitor\\index_osr (доступно на запись, вне OneDrive)."""
    return _local_root() / BUNDLE_DIR


def bundle_dir() -> Path:
    if os.environ.get("COURTMON_INDEX_OSR"):
        return Path(os.environ["COURTMON_INDEX_OSR"])
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / BUNDLE_DIR)   # положен установщиком рядом с exe
    else:
        candidates.append(Path(__file__).resolve().parent.parent / BUNDLE_DIR)
    candidates.append(install_dir())
    for c in candidates:
        if (c / GUI_EXE).is_file():
            return c
    return candidates[-1]


def _exe(name) -> Path:
    return bundle_dir() / name


def available() -> bool:
    """Комплект «Поиск по документам» установлен."""
    return _exe(GUI_EXE).is_file() and _exe(CLI_EXE).is_file()


RELEASE_MARK = "release.txt"


def installed_release() -> str:
    """Выпуск установленного компонента (файл release.txt пишется при установке; у ранних установок его нет)."""
    try:
        return (bundle_dir() / RELEASE_MARK).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def outdated() -> bool:
    """Установлен компонент другого выпуска, чем закреплён в этой версии программы."""
    return available() and installable() and installed_release() != BUNDLE_RELEASE


def installable() -> bool:
    """Комплект можно скачать: Windows и закреплённый выпуск."""
    return os.name == "nt" and bool(BUNDLE_SHA256)


def install(progress=lambda done, total: None, url=None, sha256=None, target=None):
    """Скачать комплект, проверить SHA-256 и распаковать в install_dir(). Возвращает папку комплекта.
    Старый комплект заменяется только после успешной проверки и распаковки нового."""
    import hashlib
    import shutil
    import zipfile
    import requests
    url = url or BUNDLE_URL
    sha256 = (sha256 or BUNDLE_SHA256).lower()
    if not sha256:
        raise RuntimeError("выпуск компонента «Поиск по документам» не закреплён в этой версии программы")
    target = Path(target or install_dir())
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.parent / (BUNDLE_ASSET + ".part")
    digest = hashlib.sha256()
    with requests.get(url, stream=True, timeout=60, headers={"User-Agent": "CourtMonitor"}) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        with open(part, "wb") as f:
            for chunk in r.iter_content(1024 * 1024):
                f.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                progress(done, total)
    if digest.hexdigest() != sha256:
        part.unlink(missing_ok=True)
        raise RuntimeError("контрольная сумма скачанного компонента не совпала - файл не установлен")
    fresh = target.parent / (BUNDLE_DIR + ".new")
    shutil.rmtree(fresh, ignore_errors=True)
    with zipfile.ZipFile(part) as z:
        for name in z.namelist():                 # без выхода за пределы папки комплекта
            dest = (fresh / name).resolve()
            if not str(dest).startswith(str(fresh.resolve())):
                raise RuntimeError("архив компонента повреждён")
        z.extractall(fresh)
    part.unlink(missing_ok=True)
    if not (fresh / GUI_EXE).is_file() or not (fresh / CLI_EXE).is_file():
        shutil.rmtree(fresh, ignore_errors=True)
        raise RuntimeError("в архиве компонента нет программ поиска")
    if target.exists():
        _stop_gui()
        shutil.rmtree(target, ignore_errors=True)
    (fresh / RELEASE_MARK).write_text(BUNDLE_RELEASE if url == BUNDLE_URL else "custom", encoding="utf-8")
    fresh.rename(target)
    return target


def data_dir() -> Path:
    """Индекс и настройки индексатора: %LOCALAPPDATA%\\CourtMonitor\\Поиск по документам (не в OneDrive)."""
    if os.environ.get("COURTMON_INDEX_DATA"):
        p = Path(os.environ["COURTMON_INDEX_DATA"])
    elif os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        p = Path(os.environ["LOCALAPPDATA"]) / "CourtMonitor" / "Поиск по документам"
    else:
        p = Path.home() / ".local" / "share" / "CourtMonitor" / "index_osr"
    p.mkdir(parents=True, exist_ok=True)
    return p


def child_env():
    """Окружение процессов комплекта: своя папка данных, без признаков распаковки PyInstaller."""
    from .selfproc import child_env as base
    env = base()
    env.pop("PYINSTALLER_RESET_ENVIRONMENT", None)
    env["KENSAKU_DATA_DIR"] = str(data_dir())
    return env


# ---------------------------------------------------------------- папки
def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def index_roots(db):
    """Папки для индексации: «Папка для дел», «Корни папок дел» и папки всех дел; вложенные отбрасываются."""
    from .folders import case_roots
    from .paths import cases_root
    cand = [str(cases_root())] + list(case_roots(db))
    for r in db.conn.execute("SELECT path FROM case_folders WHERE COALESCE(path, '') != '' "
                             "UNION SELECT folder FROM cases WHERE COALESCE(folder, '') != ''"):
        cand.append(r[0])
    resolved = []
    for c in cand:
        try:
            p = Path(c).resolve()
        except OSError:
            continue
        if p.is_dir() and p not in resolved:
            resolved.append(p)
    resolved.sort(key=lambda p: len(p.parts))
    out = []
    for p in resolved:
        if not any(_inside(p, q) for q in out):
            out.append(p)
    return [str(p) for p in out]


def _run_cli(args, timeout=60):
    return subprocess.run([str(_exe(CLI_EXE)), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, env=child_env(), creationflags=NO_WINDOW)


def configure(db):
    """Передать индексатору папки дел. True - список папок изменился (индексатор нужно перезапустить)."""
    roots = index_roots(db)
    if not roots:
        return False
    args = ["setup", "--json"]
    for r in roots:
        args += ["--root", r]
    res = _run_cli(args)
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout or "kensaku-cli setup").strip()[-500:])
    try:
        return bool(json.loads(res.stdout.strip().splitlines()[-1]).get("changed"))
    except (ValueError, IndexError):
        return False


# ---------------------------------------------------------------- индексатор (окно поиска в трее)
_gui = None
_gui_lock = threading.Lock()


def _gui_running():
    """Работает ли окно поиска (запущенное программой или вручную)."""
    if _gui is not None and _gui.poll() is None:
        return True
    try:
        import psutil
        target = str(_exe(GUI_EXE)).lower()
        for p in psutil.process_iter(["exe"]):
            if (p.info.get("exe") or "").lower() == target:
                return True
    except Exception:
        pass
    return False


def _stop_gui():
    try:
        import psutil
        target = str(_exe(GUI_EXE)).lower()
        procs = [p for p in psutil.process_iter(["exe"]) if (p.info.get("exe") or "").lower() == target]
        for p in procs:
            p.terminate()
        psutil.wait_procs(procs, timeout=10)
    except Exception:
        pass


def start(db=None, restart=False):
    """Запустить индексатор в фоне (трей). С db - сначала обновить папки; при их изменении перезапустить."""
    global _gui
    if not available():
        return False
    with _gui_lock:
        changed = False
        if db is not None:
            try:
                changed = configure(db)
            except Exception:
                changed = False
        running = _gui_running()
        if running and (restart or changed):
            _stop_gui()
            running = False
        if not running:
            _gui = subprocess.Popen([str(_exe(GUI_EXE))], cwd=str(bundle_dir()), env=child_env(),
                                    close_fds=True, creationflags=DETACHED, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True


def open_window(db=None):
    """Показать окно «Поиск по документам» (запустив индексатор, если он не работает)."""
    if not available():
        raise RuntimeError("компонент «Поиск по документам» не установлен - переустановите программу")
    if not _gui_running():
        start(db)
        time.sleep(1.5)                     # дать окну подняться: --toggle передаётся уже работающей копии
    subprocess.Popen([str(_exe(GUI_EXE)), "--toggle"], cwd=str(bundle_dir()), env=child_env(),
                     close_fds=True, creationflags=DETACHED, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------- MCP-клиент к kensaku-cli
class _Mcp:
    def __init__(self):
        self.proc = None
        self.started = 0.0
        self.seq = 0
        self.lock = threading.Lock()

    def _spawn(self):
        self.close()
        self.proc = subprocess.Popen([str(_exe(CLI_EXE)), "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                                     env=child_env(), creationflags=NO_WINDOW, bufsize=1)
        self.started = time.time()
        self._rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "CourtMonitor", "version": "1"}})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def close(self):
        if self.proc is not None:
            try:
                self.proc.kill()
            except Exception:
                pass
        self.proc = None

    def _send(self, msg):
        self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def _readline(self):
        box = {}
        t = threading.Thread(target=lambda: box.setdefault("line", self.proc.stdout.readline()), daemon=True)
        t.start()
        t.join(MCP_TIMEOUT)
        if "line" not in box:
            self.close()
            raise TimeoutError("поиск по документам не ответил вовремя")
        if not box["line"]:
            self.close()
            raise RuntimeError("служба поиска по документам завершилась")
        return box["line"]

    def _rpc(self, method, params):
        self.seq += 1
        rid = self.seq
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        while True:
            msg = json.loads(self._readline())
            if msg.get("id") == rid:
                return msg

    def call(self, tool, args):
        with self.lock:
            for attempt in (1, 2):
                try:
                    if self.proc is None or self.proc.poll() is not None or time.time() - self.started > MCP_MAX_AGE:
                        self._spawn()
                    msg = self._rpc("tools/call", {"name": tool, "arguments": args})
                    break
                except (OSError, ValueError, RuntimeError, TimeoutError):
                    self.close()
                    if attempt == 2:
                        raise
            if "error" in msg:
                raise ValueError(msg["error"].get("message") or "ошибка поиска по документам")
            res = msg.get("result") or {}
            text = ((res.get("content") or [{}])[0]).get("text") or ""
            if res.get("isError"):
                raise ValueError(text or "ошибка поиска по документам")
            return json.loads(text) if text else {}


_mcp = _Mcp()


def _call(tool, args):
    if not available():
        raise RuntimeError("компонент «Поиск по документам» не установлен")
    return _mcp.call(tool, args)


def ready():
    """Индекс уже собран хотя бы частично (иначе поиск идёт по собственному индексу программы)."""
    if not available():
        return False
    try:
        st = _call("index_state", {})
        return bool(st.get("content_docs"))
    except Exception:
        return False


def state():
    return _call("index_state", {})


def search(query, folders=None, limit=20):
    """Поиск по содержимому: [{file, folder, snippet, source}]. folders - ограничить папками."""
    folders = [str(f) for f in (folders or [])] or [None]
    seen, out = set(), []
    for folder in folders:
        args = {"query": query, "limit": max(1, min(int(limit), 50))}
        if folder:
            args["path"] = folder
        res = _call("search", args)
        for r in res.get("results") or []:
            path = r.get("path") or ""
            if not path or path in seen or Path(path).is_dir():
                continue
            seen.add(path)
            out.append({"file": path, "folder": folder or str(Path(path).parent),
                        "snippet": " ".join((r.get("snippet") or r.get("name") or "").split()),
                        "source": "Поиск по документам"})
    return out[:limit]


def read_document(path, offset=0, max_chars=30000):
    """Полный текст документа из индекса (с распознанным текстом сканов), постранично."""
    return _call("read_document", {"path": str(path), "offset": int(offset or 0),
                                   "max_chars": max(1000, min(int(max_chars or 30000), 100000))})


def outline(path, max_level=3):
    """Оглавление документа из индекса: разделы судебных актов, главы и статьи, пункты, страницы."""
    return _call("document_outline", {"path": str(path), "max_level": max(1, min(int(max_level or 3), 3))})


def read_section(path, section, offset=0, max_chars=30000):
    """Текст одного раздела документа (по id из оглавления), постранично."""
    return _call("read_section", {"path": str(path), "section": str(section), "offset": int(offset or 0),
                                  "max_chars": max(1000, min(int(max_chars or 30000), 100000))})


def search_all(db, query, folders=None, limit=20, time_budget=60):
    """Поиск по материалам дел: «Поиск по документам» (содержимое, распознанные сканы, словоформы, смысл) плюс
    собственный индекс программы (описи дел: вид документа, краткое содержание, ключевые слова). Совпадения
    объединяются; при отсутствии комплекта или пустом индексе работает только собственный индекс."""
    from . import fileindex
    hits, engine = [], "fileindex"
    if setting_on(db) and ready():
        try:
            hits = search(query, folders, limit)
            engine = "index_osr+fileindex"
        except Exception:
            hits = []
    upd = fileindex.refresh(db, time_budget=time_budget) if time_budget else None
    seen = {os.path.normcase(h["file"]) for h in hits}
    for h in fileindex.search(query, folders, limit):
        if os.path.normcase(h["file"]) not in seen:
            seen.add(os.path.normcase(h["file"]))
            hits.append(dict(h, source="опись и индекс программы"))
    return hits[:limit], engine, upd


def setting_on(db):
    """Настройка «Поиск по документам» (по умолчанию включён)."""
    try:
        return (db.get_setting("docsearch", "1") or "1") == "1"
    except Exception:
        return True


def stop():
    """Закрыть канал к индексу (при выходе из программы). Индексатор в трее продолжает работать."""
    with _mcp.lock:
        _mcp.close()
