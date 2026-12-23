"""КонсультантПлюс на флешке (локальная версия, без интернета): поиск, документы, статьи.

У локальной версии КонсультантПлюс нет программного интерфейса, поэтому программа работает с её окном так же, как
пользователь: вписывает запрос в строку «Быстрого поиска», выбирает раздел, нажимает «Найти», копирует список
результатов и текст открытого документа штатными командами «Выделить всё» и «Копировать» и разбирает скопированный
текст. Базы и внутренние механизмы КонсультантПлюс не затрагиваются. Буфер обмена после работы восстанавливается.

Как устроено окно (проверено на версии 4026 с флешки):
* главное окно — класс ConsultantPlusMainWnd, вкладки — дочерние окна MDI;
* строка быстрого поиска — ComboBox 341 с полем Edit 1063 и кнопкой «Найти» 271; на странице результатов то же
  поле служит «Поиском в списке» — там видно дерево разделов (окно 1016);
* вкладки разделов («Все», «Законодательство» …) нарисованы над строкой поиска — их положение отсчитывается от неё;
* список результатов копируется командами MFC без вывода окна на передний план; документ открывается и
  копируется клавишами — на несколько секунд окно КонсультантПлюс выходит на передний план.
"""
import os
import re
import sys
import time
from pathlib import Path

from .consultant import ConsultantError

MAIN_CLASS = "ConsultantPlusMainWnd"
SECTIONS = {"all": "Все", "law": "Законодательство", "admin": "Административная практика",
            "court": "Судебная практика", "consult": "Консультации", "forms": "Формы"}
SECTION_ORDER = ["all", "law", "admin", "court", "consult", "forms"]
# центры вкладок разделов относительно левого верхнего угла строки поиска (ComboBox 341), в точках экрана
TAB_DX = [20, 100, 253, 408, 523, 601]
TAB_DY = -11
TOOLBAR_QUICK = (190, 48)                 # кнопка «Быстрый поиск» на панели (от левого верхнего угла окна)
CODES = {
    "ТК": "Трудовой кодекс", "ГК": "Гражданский кодекс", "ГПК": "Гражданский процессуальный кодекс",
    "АПК": "Арбитражный процессуальный кодекс", "КАС": "Кодекс административного судопроизводства",
    "КоАП": "Кодекс Российской Федерации об административных правонарушениях", "УК": "Уголовный кодекс",
    "УПК": "Уголовно-процессуальный кодекс", "СК": "Семейный кодекс", "ЖК": "Жилищный кодекс",
    "НК": "Налоговый кодекс", "ЗК": "Земельный кодекс", "БК": "Бюджетный кодекс",
    "ГрК": "Градостроительный кодекс", "ЛК": "Лесной кодекс", "ВК": "Водный кодекс",
    "УИК": "Уголовно-исполнительный кодекс",
}


class LocalError(ConsultantError):
    pass


# ---------------------------------------------------------------- разбор скопированного текста
KIND_RE = re.compile(r"^(Готовое решение|Типовая ситуация|Вопрос|Статья|Обзор|Форма|Путеводитель[^\n]*|"
                     r"Энциклопедия[^\n]*|Перечень[^\n]*|Позиция[^\n]*|Подборка[^\n]*|Справочная информация|"
                     r"Аналитические материалы[^\n]*|Книга|Комментарий[^\n]*)[:.]$")
STATUS_RE = re.compile(r"^(Документ утратил силу или отменен|Документ не вступил в силу|Не вступил в силу|"
                       r"Документ отменен|Утратил силу)", re.I)
ANNOT_RE = re.compile(r"^([А-ЯЁ][А-Яа-яЁё ()/-]{2,45}): (.+)$")
EDITION_RE = re.compile(r"\(ред\. от (\d{2}\.\d{2}\.\d{4})\)")
UID_RE = re.compile(r"УИД\s+([0-9A-ZА-Я-]{10,})")


def parse_list(text: str) -> list:
    """Список результатов КонсультантПлюс (скопированный текст) → документы:
    kind (вид: «Готовое решение», «Вопрос» …), title, source (строки в скобках: издание, «утв.», редакция),
    edition (дата редакции), status («утратил силу» и т.п.), annotation (поля аннотации практики:
    «Категория спора», «Требования», «Обстоятельства», «Решение» …), uid, snippet (фрагмент с найденными словами)."""
    out = []
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    for block in re.split(r"\n\s*\n", text):
        lines = [ln.rstrip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        item = {"kind": "", "title": "", "source": "", "edition": "", "status": "", "annotation": {},
                "uid": "", "snippet": ""}
        head, snippets = [], []
        for ln in lines:
            (snippets if ln.startswith("\t") else head).append(ln.strip())
        if head and STATUS_RE.match(head[0]):
            item["status"] = head.pop(0)
        if head and KIND_RE.match(head[0]) and len(head) > 1:
            item["kind"] = head.pop(0).rstrip(":.").strip()
        title, source = [], []
        for ln in head:
            m = ANNOT_RE.match(ln)
            if m and title and not ln.startswith(('"', "(")):
                item["annotation"][m.group(1)] = m.group(2)
            elif ln.startswith("(") and title:
                source.append(ln)
            elif not item["annotation"]:
                title.append(ln)
        item["title"] = " ".join(title).strip()
        item["source"] = " ".join(source).strip()
        m = EDITION_RE.search(item["title"] + " " + item["source"])
        item["edition"] = m.group(1) if m else ""
        m = UID_RE.search(item["title"])
        item["uid"] = m.group(1) if m else ""
        item["snippet"] = " ".join(s.strip() for s in snippets)
        if item["title"] or item["snippet"]:
            out.append(item)
    for i, it in enumerate(out, 1):
        it["index"] = i
    return out


def extract_article(text: str, number) -> str:
    """Статья кодекса (закона) из скопированного текста документа: от «Статья N.» до следующей статьи."""
    num = re.escape(str(number).strip().rstrip("."))
    text = (text or "").replace("\r\n", "\n")
    m = re.search(rf"(?ms)^Статья {num}\.(?!\d).*?(?=^Статья \d+(?:\.\d+)*\.|\Z)", text)
    return m.group(0).strip() if m else ""


def edition_of(title: str) -> str:
    m = EDITION_RE.search(title or "")
    return m.group(1) if m else ""


def code_name(code: str) -> str:
    c = (code or "").strip().replace(" РФ", "").replace("РФ", "").strip()
    for k, v in CODES.items():
        if c.lower() == k.lower():
            return v
    return code


# ---------------------------------------------------------------- установка и состояние
def find_dir(db=None) -> Path:
    """Папка КонсультантПлюс: из настроек или поиском Consultant\\CONS.exe на всех дисках (буква флешки меняется)."""
    from . import pilot_integrations as PI
    if PI.active():
        return None
    if db is not None:
        d = (db.get_setting("kplus_dir", "") or "").strip()
        if d and (Path(d) / "CONS.exe").is_file():
            return Path(d)
    if sys.platform != "win32":
        return None
    import string
    for letter in string.ascii_uppercase[2:] + "AB":
        p = Path(f"{letter}:\\Consultant")
        try:
            if (p / "CONS.exe").is_file():
                return p
        except OSError:
            continue
    return None


def last_update(folder: Path) -> str:
    """Дата последнего успешного пополнения через интернет (по журналу CONS_INET.TXT)."""
    from . import pilot_integrations as PI
    if PI.active():
        return ""
    f = Path(folder) / "CONS_INET.TXT" if folder else None
    if not f or not f.is_file():
        return ""
    try:
        data = f.read_bytes()[-200000:].decode("utf-8", errors="replace")
    except OSError:
        return ""
    hits = re.findall(r"(\d{2}\.\d{2}\.\d{4}) [\d:.]+ \S+ \[INFO\] Оповещение сервера об успешном обновлении", data)
    return hits[-1] if hits else ""


def status(db=None) -> dict:
    from . import pilot_integrations as PI
    if PI.active():
        return {"available": False, "folder": "", "last_update": "", "running": False, "simulated": True, "note": PI.NOTICE}
    d = find_dir(db)
    st = {"available": sys.platform == "win32", "folder": str(d) if d else "", "last_update": last_update(d)}
    if sys.platform == "win32":
        w = _W()
        h = w.find_main()
        st["running"] = bool(h)
        st["window"] = w.text(h) if h else ""
    return st


# ---------------------------------------------------------------- Windows
class _W:
    """Функции Windows (ctypes) для работы с окном КонсультантПлюс."""
    WM_SETTEXT, WM_GETTEXT, WM_GETTEXTLENGTH, WM_CLOSE = 0x000C, 0x000D, 0x000E, 0x0010
    WM_COMMAND, BM_CLICK, WM_MDIGETACTIVE, WM_MDIACTIVATE = 0x0111, 0x00F5, 0x0229, 0x0222
    ID_EDIT_SELECT_ALL, ID_EDIT_COPY = 0xE12A, 0xE122
    VK = {"tab": 0x09, "enter": 0x0D, "down": 0x28, "home": 0x24, "ctrl": 0x11, "alt": 0x12, "a": 0x41, "c": 0x43,
          "f24": 0x87}

    def __init__(self):
        from . import pilot_integrations as PI
        PI.require_real(LocalError)
        if sys.platform != "win32":
            raise LocalError("КонсультантПлюс на флешке доступен только в Windows.")
        import ctypes
        from ctypes import wintypes as wt
        self.c, self.wt = ctypes, wt
        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.u, self.k = u, k
        H, UINT, L, W = wt.HWND, wt.UINT, ctypes.c_ssize_t, ctypes.c_size_t
        self.ENUM = ctypes.WINFUNCTYPE(wt.BOOL, H, L)
        sig = {
            "FindWindowW": ([wt.LPCWSTR, wt.LPCWSTR], H), "EnumChildWindows": ([H, self.ENUM, L], wt.BOOL),
            "EnumWindows": ([self.ENUM, L], wt.BOOL),
            "GetClassNameW": ([H, wt.LPWSTR, ctypes.c_int], ctypes.c_int), "GetDlgCtrlID": ([H], ctypes.c_int),
            "IsWindowVisible": ([H], wt.BOOL), "IsWindow": ([H], wt.BOOL), "GetParent": ([H], H),
            "GetWindowRect": ([H, ctypes.POINTER(wt.RECT)], wt.BOOL),
            "ClientToScreen": ([H, ctypes.POINTER(wt.POINT)], wt.BOOL),
            "SendMessageTimeoutW": ([H, UINT, W, L, UINT, UINT, ctypes.POINTER(W)], L),
            "PostMessageW": ([H, UINT, W, L], wt.BOOL), "SetForegroundWindow": ([H], wt.BOOL),
            "GetForegroundWindow": ([], H), "GetWindowThreadProcessId": ([H, ctypes.POINTER(wt.DWORD)], wt.DWORD),
            "AttachThreadInput": ([wt.DWORD, wt.DWORD, wt.BOOL], wt.BOOL), "SetFocus": ([H], H),
            "ShowWindow": ([H, ctypes.c_int], wt.BOOL), "IsIconic": ([H], wt.BOOL),
            "keybd_event": ([wt.BYTE, wt.BYTE, wt.DWORD, ctypes.c_size_t], None),
            "mouse_event": ([wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_size_t], None),
            "SetCursorPos": ([ctypes.c_int, ctypes.c_int], wt.BOOL),
            "GetCursorPos": ([ctypes.POINTER(wt.POINT)], wt.BOOL),
            "GetClipboardSequenceNumber": ([], wt.DWORD), "OpenClipboard": ([H], wt.BOOL),
            "CloseClipboard": ([], wt.BOOL), "EmptyClipboard": ([], wt.BOOL),
            "GetClipboardData": ([UINT], wt.HANDLE), "SetClipboardData": ([UINT, wt.HANDLE], wt.HANDLE),
            "IsClipboardFormatAvailable": ([UINT], wt.BOOL),
        }
        for name, (args, res) in sig.items():
            f = getattr(u, name)
            f.argtypes, f.restype = args, res
        for name, args, res in (("GlobalLock", [wt.HGLOBAL], ctypes.c_void_p), ("GlobalUnlock", [wt.HGLOBAL], wt.BOOL),
                                ("GlobalAlloc", [UINT, W], wt.HGLOBAL), ("GetCurrentThreadId", [], wt.DWORD),
                                ("CreateMutexW", [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR], wt.HANDLE),
                                ("WaitForSingleObject", [wt.HANDLE, wt.DWORD], wt.DWORD),
                                ("ReleaseMutex", [wt.HANDLE], wt.BOOL), ("CloseHandle", [wt.HANDLE], wt.BOOL)):
            f = getattr(k, name)
            f.argtypes, f.restype = args, res

    # --- окна
    def find_main(self):
        return self.u.FindWindowW(MAIN_CLASS, None) or None

    def kids(self, h):
        out = []
        cb = self.ENUM(lambda w, _p: out.append(w) or True)
        self.u.EnumChildWindows(h, cb, 0)
        return out

    def cls(self, h):
        b = self.c.create_unicode_buffer(256)
        self.u.GetClassNameW(h, b, 256)
        return b.value

    def cid(self, h):
        return self.u.GetDlgCtrlID(h)

    def visible(self, h):
        return bool(self.u.IsWindowVisible(h))

    def alive(self, h):
        return bool(h) and bool(self.u.IsWindow(h))

    def _send(self, h, msg, wp=0, lp=0, timeout=3000):
        r = self.c.c_size_t(0)
        self.u.SendMessageTimeoutW(h, msg, wp, lp, 0x0002, timeout, self.c.byref(r))
        return r.value

    def text(self, h, limit=4000):
        n = min(self._send(h, self.WM_GETTEXTLENGTH), limit)
        if n <= 0:
            return ""
        b = self.c.create_unicode_buffer(n + 1)
        self._send(h, self.WM_GETTEXT, n + 1, self.c.addressof(b))
        return b.value

    def set_text(self, h, value):
        b = self.c.create_unicode_buffer(value)
        self._send(h, self.WM_SETTEXT, 0, self.c.addressof(b))

    def rect(self, h):
        r = self.wt.RECT()
        self.u.GetWindowRect(h, self.c.byref(r))
        return r.left, r.top, r.right, r.bottom

    def client_origin(self, h):
        p = self.wt.POINT(0, 0)
        self.u.ClientToScreen(h, self.c.byref(p))
        return p.x, p.y

    def post(self, h, msg, wp=0, lp=0):
        self.u.PostMessageW(h, msg, wp, lp)

    # --- передний план, клавиатура, мышь
    def front(self, h, focus=None):
        if not h:
            return False
        if self.u.IsIconic(h):
            self.u.ShowWindow(h, 9)
        me = self.k.GetCurrentThreadId()
        fg = self.u.GetWindowThreadProcessId(self.u.GetForegroundWindow(), None)
        tg = self.u.GetWindowThreadProcessId(h, None)
        # разрешение Windows на смену переднего окна — любой ввод с клавиатуры; F24 (не Alt: Alt раскрывает главное
        # меню КонсультантПлюс) — клавиши F24 на клавиатурах нет, программы её не обрабатывают
        self.key("f24")
        self.u.AttachThreadInput(me, fg, True)
        self.u.AttachThreadInput(me, tg, True)
        ok = bool(self.u.SetForegroundWindow(h))
        if focus:
            self.u.SetFocus(focus)
        self.u.AttachThreadInput(me, fg, False)
        self.u.AttachThreadInput(me, tg, False)
        return ok

    def key(self, name, ctrl=False):
        vk = self.VK[name]
        if ctrl:
            self.u.keybd_event(self.VK["ctrl"], 0, 0, 0)
        self.u.keybd_event(vk, 0, 0, 0)
        time.sleep(0.03)
        self.u.keybd_event(vk, 0, 2, 0)
        if ctrl:
            self.u.keybd_event(self.VK["ctrl"], 0, 2, 0)
        time.sleep(0.05)

    def click(self, x, y):
        p = self.wt.POINT()
        self.u.GetCursorPos(self.c.byref(p))
        self.u.SetCursorPos(int(x), int(y))
        time.sleep(0.05)
        self.u.mouse_event(0x0002, 0, 0, 0, 0)
        time.sleep(0.03)
        self.u.mouse_event(0x0004, 0, 0, 0, 0)
        time.sleep(0.05)
        self.u.SetCursorPos(p.x, p.y)

    # --- буфер обмена
    def clip_seq(self):
        return self.u.GetClipboardSequenceNumber()

    def _open_clip(self):
        for _ in range(40):
            if self.u.OpenClipboard(None):
                return True
            time.sleep(0.05)
        return False

    def clip_get(self):
        if not self._open_clip():
            return None
        try:
            if not self.u.IsClipboardFormatAvailable(13):
                return None
            h = self.u.GetClipboardData(13)
            if not h:
                return None
            p = self.k.GlobalLock(h)
            try:
                return self.c.wstring_at(p) if p else None
            finally:
                self.k.GlobalUnlock(h)
        finally:
            self.u.CloseClipboard()

    def clip_set(self, value):
        if not self._open_clip():
            return False
        try:
            self.u.EmptyClipboard()
            if value is None:
                return True
            data = (value + "\0").encode("utf-16-le")
            h = self.k.GlobalAlloc(0x0002, len(data))
            p = self.k.GlobalLock(h)
            self.c.memmove(p, data, len(data))
            self.k.GlobalUnlock(h)
            return bool(self.u.SetClipboardData(13, h))
        finally:
            self.u.CloseClipboard()


class _Mutex:
    """Одна операция с окном КонсультантПлюс одновременно — и в окне программы, и в сервере для Claude, и в боте."""

    def __init__(self, w, timeout=180):
        self.w, self.timeout, self.h = w, timeout, None

    def __enter__(self):
        self.h = self.w.k.CreateMutexW(None, False, "Local\\CourtMonitor-KPlus")
        r = self.w.k.WaitForSingleObject(self.h, int(self.timeout * 1000))
        if r not in (0, 0x80):
            self.w.k.CloseHandle(self.h)
            raise LocalError("КонсультантПлюс занят другим запросом программы — повторите позже.")
        return self

    def __exit__(self, *exc):
        self.w.k.ReleaseMutex(self.h)
        self.w.k.CloseHandle(self.h)


def _log(text):
    try:
        from .paths import app_dir
        with (app_dir() / "kplus.log").open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    except Exception:  # noqa
        pass


# ---------------------------------------------------------------- стартовое окно комплекта на флешке
# При запуске CONS.exe комплект спрашивает, что открыть: «Перейти в онлайн-версию» (открывает онлайн-версию в
# браузере по умолчанию с доступом по ключу флешки, без логина и пароля), «Перейти в локальную версию»,
# «Обновить локальную версию через интернет». Кнопки нарисованы в окне; их центры - в долях размера окна
# (проверено 11.11.2026: окно около 594 x 404 точек).
LAUNCHER_BUTTONS = {"online": ("Перейти в онлайн-версию", 0.50, 0.38),
                    "local": ("Перейти в локальную версию", 0.50, 0.58),
                    "update": ("Обновить локальную версию через интернет", 0.50, 0.79)}


def start_cons(folder: Path):
    """Запуск CONS.exe с рабочей папкой комплекта. Без неё (os.startfile из процесса, запущенного Claude Desktop,
    рабочая папка - C:\\Windows\\system32) КонсультантПлюс сообщает «Невозможно создать директорию
    C:\\WINDOWS\\system32\\CONS.CFG» и не открывает локальную версию."""
    from . import pilot_integrations as PI
    PI.require_real(LocalError)
    import subprocess
    subprocess.Popen([str(Path(folder) / "CONS.exe")], cwd=str(folder), close_fds=True,
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) |
                     getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


def _pid_exe(w, h):
    pid = w.wt.DWORD(0)
    w.u.GetWindowThreadProcessId(h, w.c.byref(pid))
    try:
        import psutil
        return (psutil.Process(pid.value).exe() or "").lower()
    except Exception:  # noqa
        return ""


# Сообщения при запуске, которые ждут ответа и останавливают работу (проверено 11.11.2026):
# «Доступ к рабочей директории … ограничен (код ошибки: 3331)» - ОК; «Поиск в системе теперь доступен из MS Word» -
# снять «Добавить поиск в MS Word» (иначе КонсультантПлюс встраивает панель в Word) и ОК; «Панель Быстрого поиска
# успешно установлена» - ОК.
POPUPS = (("3331", None), ("доступен из MS Word", "Добавить поиск в MS Word"), ("Панель Быстрого поиска", None))


def dismiss_popups(w, folder: Path) -> int:
    """Закрыть известные сообщения КонсультантПлюс при запуске. Возвращает число закрытых."""
    root = str(Path(folder)).lower().rstrip("\\") + "\\"
    dialogs = []

    def cb(h, _p):
        if w.visible(h) and w.cls(h) == "#32770" and _pid_exe(w, h).startswith(root):
            dialogs.append(h)
        return True
    w.u.EnumWindows(w.ENUM(cb), 0)
    done = 0
    for h in dialogs:
        kids = w.kids(h)
        text = " ".join([w.text(h)] + [w.text(k) for k in kids])
        for marker, uncheck in POPUPS:
            if marker not in text:
                continue
            if uncheck:
                for k in kids:
                    if w.cls(k) == "Button" and uncheck in w.text(k):
                        w._send(k, 0x00F1, 0)                      # BM_SETCHECK: снять галочку
            ok = next((k for k in kids if w.cls(k) == "Button" and w.text(k).strip().upper() in ("OK", "ОК")), None)
            if ok:
                w.post(ok, w.BM_CLICK)
            else:
                w.post(h, w.WM_CLOSE)
            _log(f"закрыто сообщение КонсультантПлюс: {marker}")
            done += 1
            break
    return done


def find_launcher(w, folder: Path):
    """Видимое верхнее окно процесса CONS.exe с флешки (стартовое окно выбора версии) или None."""
    root = str(Path(folder)).lower().rstrip("\\") + "\\"
    found = []

    def cb(h, _p):
        if w.visible(h) and w.cls(h) != MAIN_CLASS and _pid_exe(w, h).startswith(root):
            l, t, r, b = w.rect(h)
            if r - l > 200 and b - t > 150:
                found.append(h)
        return True
    w.u.EnumWindows(w.ENUM(cb), 0)
    return found[0] if found else None


def launcher_choose(which="online", db=None, timeout=40) -> bool:
    """Запустить CONS.exe с флешки и нажать в стартовом окне кнопку (online | local | update).
    Возвращает True, если кнопка нажата."""
    from . import pilot_integrations as PI
    PI.require_real(LocalError)
    if sys.platform != "win32":
        raise LocalError("КонсультантПлюс на флешке доступен только в Windows.")
    d = find_dir(db)
    if not d:
        raise LocalError("КонсультантПлюс не найден: вставьте флешку с папкой Consultant.")
    text, fx, fy = LAUNCHER_BUTTONS[which]
    w = _W()
    h = find_launcher(w, d)
    if not h:
        _log(f"запуск {d}\\CONS.exe ({which})")
        start_cons(d)
        t0 = time.time()
        while time.time() - t0 < timeout and not h:
            time.sleep(0.5)
            h = find_launcher(w, d)
        if not h:
            return False
        time.sleep(1.0)
    w.front(h)
    time.sleep(0.3)
    for k in w.kids(h):                               # если кнопка - настоящий элемент окна, нажимаем её
        if w.visible(k) and w.text(k).strip() == text:
            w.post(k, w.BM_CLICK)
            _log(f"стартовое окно: «{text}» (кнопка)")
            return True
    l, t, r, b = w.rect(h)
    w.click(l + (r - l) * fx, t + (b - t) * fy)
    _log(f"стартовое окно: «{text}»")
    return True


# ---------------------------------------------------------------- работа с окном
class KPlus:
    """Сеанс работы с локальной версией КонсультантПлюс. Методы потокобезопасны между процессами программы."""
    _last = {}                                         # последний поиск: окно вкладки, запрос, результаты

    def __init__(self, db=None, launch=True):
        from . import pilot_integrations as PI
        PI.require_real(LocalError)
        self.db, self.launch = db, launch
        self.w = _W()

    # --- окно программы
    def ensure(self, timeout=180):
        from . import pilot_integrations as PI
        PI.require_real(LocalError)
        h = self.w.find_main()
        if h:
            return h
        if not self.launch:
            raise LocalError("КонсультантПлюс не запущен.")
        d = find_dir(self.db)
        if not d:
            raise LocalError("КонсультантПлюс не найден: вставьте флешку с папкой Consultant "
                             "(или укажите папку в настройках программы).")
        running = False
        try:
            import psutil
            for p in psutil.process_iter(["exe"]):
                exe = (p.info.get("exe") or "").lower()
                if exe.startswith(str(d).lower()) and exe.endswith(".res"):
                    running = True
                    break
        except Exception:  # noqa
            pass
        if not running:
            _log(f"запуск {d}\\CONS.exe")
            start_cons(d)
        t0 = time.time()
        chosen = False
        while time.time() - t0 < timeout:
            time.sleep(0.5)
            dismiss_popups(self.w, d)
            h = self.w.find_main()
            if h:
                for _ in range(8):                   # окна, всплывающие сразу после открытия
                    time.sleep(0.5)
                    dismiss_popups(self.w, d)
                return h
            if not chosen and time.time() - t0 > 2 and find_launcher(self.w, d):
                chosen = launcher_choose("local", self.db, timeout=5)
        raise LocalError("Окно КонсультантПлюс не открылось. Если КонсультантПлюс спрашивает, какую версию открыть, "
                         "выберите «Перейти в локальную версию» и повторите запрос.")

    def _mdi(self, main):
        for k in self.w.kids(main):
            if self.w.cls(k) == "MDIClient":
                return k
        return None

    def _active(self, main):
        mdi = self._mdi(main)
        return self.w._send(mdi, self.w.WM_MDIGETACTIVE) if mdi else 0

    def _quick(self, child):
        """Строка быстрого поиска во вкладке: {'combo','edit','button','tree'} или None.
        tree — видно ли дерево разделов (на странице результатов строка служит «Поиском в списке»)."""
        if not child:
            return None
        found = {"combo": None, "edit": None, "button": None, "tree": False, "start": False}
        for k in self.w.kids(child):
            c, i = self.w.cls(k), self.w.cid(k)
            if c == "ComboBox" and i == 341 and self.w.visible(k):
                found["combo"] = k
            elif c == "Button" and i in (271, 1) and self.w.visible(k) and self.w.text(k).strip() == "Найти":
                found["button"] = k
                found["start"] = i == 1
            elif i == 1016 and c.startswith("AfxWnd") and self.w.visible(k):
                found["tree"] = True
        if found["combo"]:
            for k in self.w.kids(found["combo"]):
                if self.w.cls(k) == "Edit":
                    found["edit"] = k
        return found if found["combo"] and found["edit"] and found["button"] else None

    def _open_quick_page(self, main):
        before = self._active(main)
        ox, oy = self.w.client_origin(main)
        self.w.front(main)
        time.sleep(0.2)
        self.w.click(ox + TOOLBAR_QUICK[0], oy + TOOLBAR_QUICK[1])
        for _ in range(40):
            time.sleep(0.25)
            a = self._active(main)
            q = self._quick(a)
            if a and a != before and q and not q["tree"] and not q["start"]:
                return a, q
        raise LocalError("Не удалось открыть «Быстрый поиск» в окне КонсультантПлюс.")

    def _copy(self, main, child, keyboard=False, view=None, wait=30):
        """Копирование содержимого вкладки: команды MFC (в фоне), иначе Ctrl+A, Ctrl+C в окне просмотра."""
        w = self.w
        if not keyboard:
            for target in (child, main):
                seq = w.clip_seq()
                w.post(target, w.WM_COMMAND, w.ID_EDIT_SELECT_ALL)
                time.sleep(0.25)
                w.post(target, w.WM_COMMAND, w.ID_EDIT_COPY)
                for _ in range(20):
                    time.sleep(0.1)
                    if w.clip_seq() != seq:
                        txt = w.clip_get()
                        if txt:
                            return txt
        view = view or self._view(child)
        seq = w.clip_seq()
        w.front(main, view)
        time.sleep(0.3)
        w.key("a", ctrl=True)
        time.sleep(0.3)
        w.key("c", ctrl=True)
        t0 = time.time()
        while time.time() - t0 < wait:
            time.sleep(0.2)
            if w.clip_seq() != seq:
                # Номер буфера может измениться до того, как КонсультантПлюс подготовит CF_UNICODETEXT.
                # Для больших документов это особенно заметно: нельзя считать временное отсутствие текста ошибкой копирования.
                txt = w.clip_get()
                if txt:
                    return txt
        return ""

    def _view(self, child):
        best, area = None, 0
        for k in self.w.kids(child):
            c = self.w.cls(k)
            if not self.w.visible(k) or c in ("ComboBox", "Edit", "Button", "Static", "#32770", "ToolbarWindow32"):
                continue
            l, t, r, b = self.w.rect(k)
            a = max(0, r - l) * max(0, b - t)
            if a > area:
                best, area = k, a
        return best

    def _guard(self):
        """Сохранение и восстановление буфера обмена и переднего окна вокруг операции."""
        kp = self

        class G:
            def __enter__(self):
                self.clip = kp.w.clip_get()
                self.fg = kp.w.u.GetForegroundWindow()
                return self

            def __exit__(self, *exc):
                try:
                    if self.clip is not None:        # не текст (картинка, файлы) — буфер не трогаем
                        kp.w.clip_set(self.clip)
                except Exception:  # noqa
                    pass
                try:
                    if self.fg and self.fg != kp.w.find_main():
                        kp.w.front(self.fg)
                except Exception:  # noqa
                    pass
        return G()

    def _close(self, h):
        if h and self.w.alive(h):
            self.w.post(h, self.w.WM_CLOSE)

    # --- поиск
    def search(self, query, section="all", limit=20):
        query = (query or "").strip()
        if not query:
            raise LocalError("Пустой запрос.")
        sec = section if section in SECTIONS else "all"
        with _Mutex(self.w), self._guard():
            t0 = time.time()
            main = self.ensure()
            old = KPlus._last.get("child")
            child = self._active(main)
            q = self._quick(child)
            if not q or q["tree"] or q["start"]:
                child, q = self._open_quick_page(main)
                if old and old != child and KPlus._last.get("own"):
                    self._close(old)
                own = True
            else:
                own = KPlus._last.get("own", False) and child == old
                self.w.front(main)
            l, t, _r, _b = self.w.rect(q["combo"])
            self.w.click(l + TAB_DX[SECTION_ORDER.index(sec)], t + TAB_DY)
            time.sleep(0.4)
            self.w.set_text(q["edit"], query)
            time.sleep(0.2)
            if self.w.text(q["edit"]).strip() != query:
                raise LocalError("Не удалось ввести запрос в строку поиска КонсультантПлюс.")
            before = self.w.text(child)
            self.w.post(q["button"], self.w.BM_CLICK)
            want = f"Поиск: {query}"
            for _ in range(120):
                time.sleep(0.25)
                ttl = self.w.text(child)
                if ttl.startswith(want[:60]) or (ttl != before and ttl.startswith("Поиск:")):
                    break
            time.sleep(1.0)
            text, items = "", []
            for _ in range(10):
                text = self._copy(main, child)
                items = parse_list(text)
                if items and "Поиск документов" not in text:
                    break
                time.sleep(1.0)
            KPlus._last = {"child": child, "query": query, "section": sec, "items": items, "own": own}
            _log(f"поиск [{SECTIONS[sec]}] «{query}»: {len(items)} док., {time.time() - t0:.1f} с")
            return items[:max(1, int(limit or 20))]

    @staticmethod
    def _key(title):
        """Ключ для сверки названия документа: «от ДД.ММ.ГГГГ N номер», иначе начало названия без кавычек."""
        t = re.sub(r"\s+", " ", (title or "").replace('"', "").replace("«", "").replace("»", "")).strip().lower()
        m = re.search(r"от \d{2}\.\d{2}\.\d{4} n [^\s,()]+", t)
        return m.group(0) if m else t[:45]

    def _which(self, title, items):
        """Номер документа списка, совпадающего с открытым (по названию), или None."""
        key = self._key(title)
        for it in items:
            k = self._key(it["title"])
            if key and k and (key == k or key.startswith(k) or k.startswith(key)):
                return it["index"]
        return None

    def open_result(self, index=1, expect=None, keep_open=False):
        """Открыть документ № index из последнего списка результатов и скопировать его текст.
        В окне КонсультантПлюс часть материалов сгруппирована в блоки, поэтому номер в скопированном списке может не
        совпадать с числом шагов «вниз»: открытый документ сверяется со списком по названию, при несовпадении
        вычисляется сдвиг, документ открывается заново, а сдвиг запоминается для этого списка."""
        index = max(1, int(index or 1))
        items = KPlus._last.get("items") or []
        want = next((it for it in items if it["index"] == index), None)
        expect = expect or (want["title"] if want else None)
        res = None
        for _attempt in range(3):
            shift = KPlus._last.get("shift", 0)
            res = self._open_once(max(1, index + shift), expect, keep_open=True)
            got = self._which(res["title"], items) if items else None
            if want is None or got is None or got == index:
                break
            KPlus._last["shift"] = shift + (index - got)
            _log(f"сдвиг нумерации: открыт №{got} вместо №{index}, поправка {KPlus._last['shift']:+d}")
            self._close_doc(res)
        if res and not keep_open:
            self._close_doc(res)
        if res and want is not None and items and self._which(res["title"], items) == index:
            res.pop("warning", None)
        res.pop("_doc", None)
        return res

    def _close_doc(self, res):
        doc = res.get("_doc")
        if doc and self.w.alive(doc):
            main = self.w.find_main()
            self._close(doc)
            time.sleep(0.5)
            child = KPlus._last.get("child")
            mdi = self._mdi(main) if main else None
            if mdi and child:
                self.w.post(mdi, self.w.WM_MDIACTIVATE, child)
                time.sleep(0.4)

    def _open_once(self, index=1, expect=None, keep_open=False):
        """Открыть документ № index из последнего списка результатов и скопировать его текст.
        expect — часть названия документа для сверки (если открылся другой — сообщается)."""
        last = KPlus._last
        if not last.get("child"):
            raise LocalError("Сначала выполните поиск.")
        index = max(1, int(index or 1))
        with _Mutex(self.w), self._guard():
            main = self.ensure()
            child = last["child"]
            if not self.w.alive(child):
                raise LocalError("Вкладка с результатами поиска закрыта — повторите поиск.")
            mdi = self._mdi(main)
            self.w.post(mdi, self.w.WM_MDIACTIVATE, child)
            time.sleep(0.4)
            list_title = self.w.text(child)
            # проверенный путь: фокус в окне списка, Tab — первый документ, «вниз» — следующие, Enter — открыть
            self.w.front(main, self._view(child))
            time.sleep(0.3)
            self.w.key("tab")
            time.sleep(0.3)
            for _ in range(index - 1):
                self.w.key("down")
                time.sleep(0.12)
            self.w.key("enter")
            doc = None
            for _ in range(80):
                time.sleep(0.25)
                a = self._active(main)
                if a and a != child:
                    doc = a
                    break
            if not doc:
                raise LocalError("Документ не открылся — повторите или откройте его в КонсультантПлюс вручную.")
            time.sleep(1.5)
            title = self.w.text(doc)
            text = self._copy(main, doc, wait=40)
            _log(f"документ №{index} из «{last['query']}»: {title} ({len(text)} знаков)")
            res = {"index": index, "title": title, "edition": edition_of(title), "text": text,
                   "list_title": list_title, "_doc": doc}
            if expect and expect.lower()[:40] not in (title + " " + text[:3000]).lower():
                res["warning"] = f"открылся документ «{title}», а ожидался «{expect}»"
            if not keep_open:
                self._close(doc)
                self.w.post(mdi, self.w.WM_MDIACTIVATE, child)
            return res

    def article(self, code, number, keep_open=False):
        """Статья кодекса: поиск «ст N <кодекс>» в законодательстве, открытие кодекса, выделение статьи."""
        name = code_name(code)
        items = self.search(f"ст {number} {code}", "law", 15)
        idx = next((it["index"] for it in items if name.lower() in it["title"].lower()), None)
        if idx is None:
            idx = 1
        doc = self.open_result(idx, keep_open=keep_open)
        art = extract_article(doc["text"], number)
        return {"code": code, "article": str(number), "document": doc["title"], "edition": doc["edition"],
                "text": art, "found": bool(art), "warning": doc.get("warning", "") or
                ("" if art else f"в документе «{doc['title']}» не найдена статья {number}")}
