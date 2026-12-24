"""Журнал действий и отчёты об ошибках.

Программа ведёт журнал последних действий: нажатые кнопки и пункты меню, переключение вкладок, открытые окна,
сочетания клавиш, начало и окончание проверок, смену оформления, сохранение настроек, ошибки в фоновых задачах.
Вводимый текст (в том числе пароли и токены) не записывается.

При ошибке создаётся отдельный текстовый файл в папке «Отчёты об ошибках»: время, версия программы, Windows,
оформление, описание ошибки с местом её возникновения и последние действия, которые ей предшествовали.
Если программа аварийно закрылась (без сообщения об ошибке), отчёт составляется при следующем запуске.
"""
import faulthandler
import os
import platform
import threading
import traceback
from collections import deque
from datetime import datetime
from pathlib import Path
from . import log_safety

KEEP_ACTIONS = 300          # действий в памяти (попадают в отчёт)
KEEP_REPORTS = 50           # отчётов в папке
LOG_LIMIT = 1024 * 1024     # размер файла журнала действий

_lock = threading.Lock()
_actions = deque(maxlen=KEEP_ACTIONS)
_state = {"dir": None, "log": None, "crash": None, "crash_file": None, "theme": ""}


def _scrub(text):
    try:
        from .tg_api import scrub
        return scrub(text)
    except Exception:  # noqa
        return str(text)


def setup(folder: Path):
    """Подготовка: папки, журнал действий на диске, перехват аварийного завершения. Возвращает текст
    отчёта о прошлом аварийном завершении (или пустую строку)."""
    folder = Path(folder)
    _state["dir"] = folder
    _state["log"] = folder / "Журнал действий.log"
    reports_dir().mkdir(parents=True, exist_ok=True)
    previous = _collect_previous_crash(folder)
    try:
        crash = folder / "аварийное завершение.tmp"
        _state["crash_file"] = crash
        _state["crash"] = open(crash, "w", encoding="utf-8")
        if log_safety.commercial():
            # No raw fault stack in a commercial support file. A nonempty
            # marker means only that the previous session did not finish normally.
            _state["crash"].write("commercial session pending\n")
            _state["crash"].flush()
        else:
            faulthandler.enable(_state["crash"], all_threads=True)
    except Exception:  # noqa
        pass
    threading.excepthook = _thread_hook
    record("Запуск программы" + _version_suffix())
    return previous


def reports_dir() -> Path:
    base = _state["dir"] or Path.cwd()
    return base / "Отчёты об ошибках"


def set_theme(name):
    _state["theme"] = name or ""


def record(text):
    """Запись действия (время — с точностью до секунды)."""
    safe = log_safety.action_label(text) if log_safety.commercial() else _scrub(text)
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {safe}"
    with _lock:
        if _actions and _actions[-1] == line:
            return          # одно и то же событие, полученное дважды (например, окном и полем ввода)
        _actions.append(line)
        p = _state["log"]
        if p is None:
            return
        try:
            if p.exists() and p.stat().st_size > LOG_LIMIT:
                old = p.with_name(p.name + ".1")
                if old.exists():
                    old.unlink()
                p.rename(old)
            with p.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass


def recent(n=KEEP_ACTIONS):
    with _lock:
        return list(_actions)[-n:]


def _version_suffix():
    try:
        from . import __version__
        return f" (версия {__version__})"
    except Exception:  # noqa
        return ""


def _header(title):
    from . import __version__
    try:
        from . import updater
        build = updater.current_build()
    except Exception:  # noqa
        build = ""
    if log_safety.commercial():
        title = log_safety.report_title(title)
        n = log_safety.build_number(build)
        return [title, "=" * len(title), f"Время: {datetime.now():%d.%m.%Y %H:%M:%S}",
                "Программа: Мониторинг судебных дел, версия " + log_safety.version(__version__) + (", сборка " + n if n else ""),
                "Система: " + log_safety.system_name(), "Оформление: " + log_safety.theme_name(_state["theme"]), ""]
    return [title, "=" * len(title),
            f"Время:        {datetime.now():%d.%m.%Y %H:%M:%S}",
            f"Программа:    Мониторинг судебных дел, версия {__version__}" + (f", сборка {build}" if build else ""),
            f"Система:      {platform.platform()}; Python {platform.python_version()}",
            f"Оформление:   {_state['theme'] or 'не определено'}",
            ""]


def write_report(exc_type=None, exc=None, tb=None, title="Отчёт об ошибке", details=""):
    """Отдельный текстовый файл: ошибка и предшествовавшие ей действия. Возвращает путь к файлу."""
    lines = _header(title)
    if log_safety.commercial():
        if exc_type is not None:
            lines += ["ОШИБКА", "------", log_safety.exception_text(exc_type, tb), ""]
        else:
            lines += ["Подробности события скрыты.", ""]
    elif exc_type is not None:
        where = ""
        try:
            last = traceback.extract_tb(tb)[-1]
            where = f"{os.path.basename(last.filename)}, строка {last.lineno} ({last.name})"
        except Exception:  # noqa
            pass
        lines += ["ОШИБКА", "------", f"{exc_type.__name__}: {_scrub(exc)}"]
        if where:
            lines.append(f"Место: {where}")
        lines += ["", "Подробности (для разработчика):",
                  _scrub("".join(traceback.format_exception(exc_type, exc, tb))).rstrip(), ""]
    if details and not log_safety.commercial():
        lines += [_scrub(details).rstrip(), ""]
    acts = log_safety.report_actions(recent()) if log_safety.commercial() else recent()
    lines += [f"ДЕЙСТВИЯ ПЕРЕД ОШИБКОЙ (последние {len(acts)}, новые — внизу)", "-" * 40] + (acts or ["(нет записей)"])
    folder = reports_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"Ошибка {datetime.now():%Y-%m-%d %H-%M-%S}.txt"
    n = 2
    while path.exists():
        path = folder / f"Ошибка {datetime.now():%Y-%m-%d %H-%M-%S} ({n}).txt"; n += 1
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _prune(folder)
    return path


def _prune(folder):
    files = sorted(folder.glob("Ошибка *.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
    for f in files[KEEP_REPORTS:]:
        try:
            f.unlink()
        except OSError:
            pass


def _thread_hook(args):
    """Ошибка в фоновой задаче: запись в журнал и отчёт (окно не показывается — задача работает в фоне)."""
    if args.exc_type is SystemExit:
        return
    record(f"ОШИБКА в фоновой задаче «{getattr(args.thread, 'name', '')}»: {args.exc_type.__name__}: {args.exc_value}")
    try:
        write_report(args.exc_type, args.exc_value, args.exc_traceback, title="Отчёт об ошибке в фоновой задаче")
    except Exception:  # noqa
        pass


def shutdown():
    """Нормальное завершение: файл аварийного завершения не нужен."""
    record("Выход из программы")
    try:
        faulthandler.disable()
        if _state["crash"]:
            _state["crash"].close()
        if _state["crash_file"] and _state["crash_file"].exists():
            _state["crash_file"].unlink()
    except Exception:  # noqa
        pass


def _collect_previous_crash(folder):
    """Если прошлый запуск завершился аварийно (файл не удалён), составить отчёт по сохранённому журналу действий."""
    crash = folder / "аварийное завершение.tmp"
    if not crash.exists():
        return ""
    if log_safety.commercial():
        # Never import a previous version's free-text crash dump or log tail.
        try:
            pending = crash.stat().st_size > 0
            crash.unlink()
        except OSError:
            return ""
        return str(write_report(title="Отчёт об аварийном завершении программы")) if pending else ""
    try:
        dump = crash.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        dump = ""
    try:
        crash.unlink()
    except OSError:
        pass
    if not dump:
        return ""          # программа была закрыта принудительно (например, при выключении компьютера) — не ошибка
    tail = []
    log = folder / "Журнал действий.log"
    try:
        tail = log.read_text(encoding="utf-8", errors="replace").splitlines()[-KEEP_ACTIONS:]
    except OSError:
        pass
    with _lock:
        _actions.extend(tail)
    path = write_report(title="Отчёт об аварийном завершении программы",
                        details="ПРОГРАММА АВАРИЙНО ЗАВЕРШИЛАСЬ ПРИ ПРОШЛОМ ЗАПУСКЕ\n"
                                "Состояние программы в момент сбоя (для разработчика):\n" + dump)
    return str(path)


# ---------- перехват действий в окне программы ----------
def install_qt(app):
    """Фильтр событий приложения: записывает нажатия кнопок, пункты меню, вкладки, открытые окна, сочетания клавиш."""
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QComboBox, QDialog, QMenu, QTabBar,
                                   QLineEdit, QTextEdit, QPlainTextEdit)

    def label(w):
        parts = []
        win = w.window()
        if win is not None and win.windowTitle():
            parts.append(f"[{win.windowTitle()}]")
        return " ".join(parts)

    class Filter(QObject):
        def eventFilter(self, obj, ev):
            try:
                t = ev.type()
                if t == QEvent.MouseButtonRelease:
                    self._click(obj, ev)
                elif t == QEvent.KeyPress:
                    self._key(obj, ev)
                elif t == QEvent.Show and isinstance(obj, QDialog):
                    record(f"Открыто окно: {obj.windowTitle() or type(obj).__name__}")
            except Exception:  # noqa — журнал не должен мешать работе
                pass
            return False

        def _click(self, obj, ev):
            if isinstance(obj, QMenu):
                a = obj.actionAt(ev.position().toPoint())
                if a is not None and a.text():
                    record(f"Меню: {a.text().replace('&', '')}")
            elif isinstance(obj, QTabBar):
                i = obj.tabAt(ev.position().toPoint())
                if i >= 0:
                    record(f"Вкладка: {obj.tabText(i)}")
            elif isinstance(obj, QAbstractButton):
                text = obj.text() or obj.toolTip() or type(obj).__name__
                state = ""
                if obj.isCheckable():
                    state = " — включено" if not obj.isChecked() else " — выключено"
                record(f"Кнопка: «{text.replace('&', '')}»{state} {label(obj)}".rstrip())
            elif isinstance(obj, QComboBox):
                record(f"Список: «{obj.currentText()}» {label(obj)}".rstrip())
            elif obj.objectName() == "qt_scrollarea_viewport" and isinstance(obj.parent(), QAbstractItemView):
                view = obj.parent()
                idx = view.indexAt(ev.position().toPoint())
                if idx.isValid():
                    if type(view).__name__ == "QComboBoxListView":        # выбор в раскрывающемся списке
                        record(f"Выбрано в списке: «{idx.data()}»")
                    else:          # содержимое ячеек (сведения о делах) в журнал не попадает
                        record(f"Таблица/список: строка {idx.row() + 1}, столбец {idx.column() + 1} {label(view)}".rstrip())

        def _key(self, obj, ev):
            from PySide6.QtCore import Qt
            mods = ev.modifiers()
            key = ev.key()
            named = {Qt.Key_F5: "F5", Qt.Key_Delete: "Delete", Qt.Key_Escape: "Esc", Qt.Key_Return: "Enter",
                     Qt.Key_Enter: "Enter", Qt.Key_F1: "F1"}
            if isinstance(obj, (QLineEdit, QTextEdit, QPlainTextEdit)) and not (mods & (Qt.ControlModifier | Qt.AltModifier)) \
                    and key not in named:
                return          # набираемый текст не записывается
            if mods & (Qt.ControlModifier | Qt.AltModifier) and Qt.Key_A <= key <= Qt.Key_Z:
                combo = ("Ctrl+" if mods & Qt.ControlModifier else "") + ("Alt+" if mods & Qt.AltModifier else "") + chr(key)
                record(f"Клавиши: {combo}")
            elif key in named:
                record(f"Клавиша: {named[key]}")

    f = Filter(app)
    app.installEventFilter(f)
    app._action_filter = f
    _wrap_messages()
    return f


def _wrap_messages():
    """Сообщения программы об ошибках и предупреждения тоже попадают в журнал; сообщение «Ошибка»
    (критическое) дополнительно сохраняется отдельным отчётом."""
    from PySide6.QtWidgets import QMessageBox
    if getattr(QMessageBox, "_cm_wrapped", False):
        return
    orig_w, orig_c = QMessageBox.warning, QMessageBox.critical

    def warning(parent, title, text, *a, **k):
        record(f"Предупреждение «{title}»: {str(text)[:300]}")
        return orig_w(parent, title, text, *a, **k)

    def critical(parent, title, text, *a, **k):
        record(f"Сообщение об ошибке «{title}»: {str(text)[:300]}")
        if not getattr(critical, "_busy", False):
            critical._busy = True
            try:
                write_report(title=f"Отчёт: сообщение «{title}»", details=f"Текст сообщения:\n{text}")
            except Exception:  # noqa
                pass
            finally:
                critical._busy = False
        return orig_c(parent, title, text, *a, **k)
    QMessageBox.warning = staticmethod(warning)
    QMessageBox.critical = staticmethod(critical)
    QMessageBox._cm_wrapped = True
