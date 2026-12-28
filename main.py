"""Точка входа: Мониторинг судебных дел."""
import sys

from courtmon import layout as _layout

# новая раскладка (папка на версию): замок использования версии на всё время работы процесса - очистка не удалит
# папку версии, пока ею пользуется окно или сервер Claude Desktop (план 7.1 п. 5; вне раскладки ничего не делает)
_layout.hold_version()

if "--verify-commercial-setup" in sys.argv:
    # Called directly by the trusted installer before the first current pointer.
    # No account, case database, network call or user interface is opened.
    try:
        from courtmon import commercial_install as _ci, product_scope as _scope, __version__ as _ver
        from courtmon.updater import current_build as _build
        if not _scope.commercial() or not _layout.versioned() or len(sys.argv)!=2:
            sys.exit(2)
        _vid=_layout.vid_for(_ver,_build())
        if _layout.version_dir().name!=_vid:
            sys.exit(2)
        _ci.seed_initial(_layout.version_root(),_vid,_build())
    except Exception:
        sys.exit(3)
    sys.exit(0)

if "--after-install" in sys.argv or "--before-uninstall" in sys.argv:
    # вызывается установщиком (installer/CourtMonitor.iss) через запускатель: перевести существующие записи Claude
    # Desktop на запускатель или снять свои записи при удалении (рецензия W3-A2, С1 и Р5); окно не открывается
    from courtmon import claude_desktop as _cd
    _mode = "--after-install" if "--after-install" in sys.argv else "--before-uninstall"
    try:
        _cfg = [str(p) for p in _cd.config_paths()]
        _done = _cd.retarget() if _mode == "--after-install" else _cd.remove_pointing_to(_layout.launcher_path())
        _msg = f"файлы настроек {_cfg}; изменены {[str(p) for p in _done]}"
    except Exception as _ex:  # noqa - установка и удаление не должны падать из-за файла настроек Claude Desktop
        _msg = f"ошибка {type(_ex).__name__}: {_ex}"
    try:                                     # журнал шагов установщика рядом с запускателем
        import datetime as _dt
        _root = _layout.version_root() or _layout.default_root()
        with open(_root / "install.log", "a", encoding="utf-8") as _f:
            _f.write(f"{_dt.datetime.now():%Y-%m-%d %H:%M:%S} {_mode} запускатель {_layout.launcher_path()}: {_msg}\n")
    except Exception:  # noqa
        pass
    sys.exit(0)

if "--mcp-flash" in sys.argv:
    # отдельный коннектор Claude Desktop «consultant-flash» - КонсультантПлюс на флешке (офлайн)
    from courtmon.mcp_consultant import main_flash as _flash_main
    sys.exit(_flash_main())

if "--mcp-consultant" in sys.argv:
    # отдельный коннектор Claude Desktop «consultant» - СПС КонсультантПлюс онлайн через ego и API
    from courtmon.mcp_consultant import main as _cons_main
    sys.exit(_cons_main())

if "--mcp" in sys.argv:
    # запуск Claude Desktop как сервера инструментов (без окна программы)
    from courtmon.mcp_server import main as _mcp_main
    sys.exit(_mcp_main())

if "--demo" in sys.argv:
    # публичная демоверсия веб-версии: вымышленные данные, без базы, судов и кабинетов, без окна программы
    from courtmon import webdemo
    _args = [a for a in sys.argv[1:] if a != "--demo"]
    _port = int(_args[0]) if _args and _args[0].isdigit() else webdemo.DEFAULT_PORT
    webdemo.serve(port=_port)
    sys.exit(0)

import os
import sys
import traceback

from PySide6.QtGui import QFont
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from courtmon.db import Database
from courtmon.paths import app_dir, db_path
from courtmon.ui_main import MainWindow

from courtmon.appctl import PIPE_NAME as SERVER_NAME   # канал «уже запущена» и команды сервера инструментов


def excepthook(exc_type, exc, tb):
    from courtmon import actionlog, log_safety
    from courtmon.tg_api import scrub
    commercial_log = log_safety.commercial()
    visible_error = log_safety.exception_text(exc_type, tb) if commercial_log else f"{exc_type.__name__}: {scrub(exc)}"
    actionlog.record("ОШИБКА: " + visible_error)
    report = None
    try:
        report = actionlog.write_report(exc_type, exc, tb)
    except Exception:  # noqa
        pass
    from datetime import datetime
    from courtmon import __version__
    if commercial_log:
        text = f"{datetime.now():%Y-%m-%d %H:%M:%S} версия {log_safety.version(__version__)}\n" + visible_error
    else:
        text = f"{datetime.now():%Y-%m-%d %H:%M:%S} версия {__version__}\n" + \
            scrub("".join(traceback.format_exception(exc_type, exc, tb)))
    try:
        from courtmon.backup import rotate_log
        rotate_log(app_dir() / "error.log")
        (app_dir() / "error.log").open("a", encoding="utf-8").write(text + "\n")
    except Exception:
        pass
    where = ""
    if not commercial_log:
        try:
            last = traceback.extract_tb(tb)[-1]
            where = f"\nМесто: {os.path.basename(last.filename)}, строка {last.lineno} ({last.name})"
        except Exception:  # noqa
            pass
    if os.environ.get("COURTMON_NONINTERACTIVE") == "1":
        # проверки сборки (Packaging) и замеры: ошибка записана в error.log и отчёт; модальное окно не показывается,
        # иначе процесс без человека у экрана ждёт нажатия кнопки бесконечно
        return
    from courtmon.paths import CasesRootUnavailable
    if isinstance(exc, CasesRootUnavailable):
        body = str(CasesRootUnavailable())
    elif commercial_log:
        body = ("Произошла ошибка.\n\n" + visible_error + "\n\n"
                "Технические сведения сохранены локально. Для обращения в поддержку сформируйте "
                "структурированный отчёт в личном кабинете программы.")
    else:
        body = (f"Произошла ошибка.\n\n{visible_error}{where}\n\n"
                + (f"Отчёт об ошибке и действиях, которые ей предшествовали, сохранён в файл:\n{report}\n\n"
                   "Пришлите этот файл разработчику." if report else
                   f"Подробности записаны в файл error.log в папке {app_dir()}."))
    box = QMessageBox(QMessageBox.Critical, "Ошибка", body)
    if report:
        open_btn = box.addButton("Открыть отчёт", QMessageBox.ActionRole)
        folder_btn = box.addButton("Открыть папку отчётов", QMessageBox.ActionRole)
    box.addButton(QMessageBox.Close)
    box.exec()
    if report:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        if box.clickedButton() is open_btn:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(report)))
        elif box.clickedButton() is folder_btn:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(report.parent)))


def _ping(timeout=200):
    probe = QLocalSocket()
    probe.connectToServer(SERVER_NAME)
    ok = probe.waitForConnected(timeout)
    return probe if ok else None


def _send(sock, data, wait=1500):
    """Команда запущенной копии; ждём подтверждения, чтобы команда не потерялась при закрытии канала (Windows)."""
    sock.write(data)
    sock.flush()
    sock.waitForBytesWritten(500)
    sock.waitForReadyRead(wait)


def already_running() -> bool:
    """Если программа уже запущена, просим её показать окно и завершаемся (без второй копии).
    После обновления или перезапуска новая версия сообщает о себе прежней (та сразу завершается); если прежняя
    не завершилась за 10 с, новая просит её закрыться и через минуту запускается в любом случае."""
    import time
    if "--after-update" in sys.argv or "--restart" in sys.argv:
        for i in range(120):                       # до ~60 с
            probe = _ping()
            if probe is None:
                return False
            _send(probe, b"quit" if i >= 20 else b"ping", 300)   # через 10 с просим прежнюю копию закрыться
            probe.disconnectFromServer()
            time.sleep(0.5)
        return False                               # прежняя копия «зависла» — всё равно запускаемся
    sock = _ping(500)
    if sock is not None:
        _send(sock, b"show")
        sock.disconnectFromServer()
        return True
    return False


def commercial_gui_lock(wait_ms=0):
    """Exclusive commercial GUI lock, independently of the notification pipe.

    No fallback after timeout, no forced exit of a live previous GUI. Qt may
    remove a lock only when its owner process is gone (not merely because old).
    """
    from PySide6.QtCore import QLockFile
    from courtmon.product_scope import local_root, is_own_root
    root = local_root()
    if not is_own_root(root):
        return None
    root.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(root / ".commercial-gui.lock"))
    lock.setStaleLockTime(0)
    return lock if lock.tryLock(wait_ms) else None


from courtmon.product_scope import app_user_model_id, home_env, commercial, display_name
APP_USER_MODEL_ID = app_user_model_id()           # совпадает с ярлыками своей редакции


def set_app_id():
    """Постоянный AppUserModelID окна: панель задач связывает окно с ярлыком (на запускатель), а не с exe версии,
    путь которого меняется при каждом обновлении; закреплённый значок продолжает работать после обновления."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:  # noqa
        pass


SMOKE_EXIT = "--smoke-exit"
SMOKE_SECONDS = 5
_COMMERCIAL_GUI_LOCK = None   # keep through process teardown


def _recover_commercial_startup(path):
    """Exclusive GUI owner only: prove restore authority, recover gate first."""
    from courtmon import backup, maintenance, updater
    marker = app_dir() / backup.MARKER

    def in_progress():
        if not marker.exists():
            return False
        with marker.open("rb") as stream:
            return stream.read(len(b"IN_PROGRESS")) == b"IN_PROGRESS"

    if in_progress():
        raise maintenance.MaintenanceBusy("Прежнее восстановление базы не завершено.")
    authorized = None
    if maintenance.pending_path(path):
        if updater.is_frozen():
            from courtmon import commercial_install, layout
            commercial_install.verify_active_history(layout.version_root())
        # This checks the exact token and source before recover_gui_path
        # removes the gate. The backup layer then independently proves
        # exclusive database access; never restore over still-active work.
        if marker.exists():
            authorized = maintenance.authorized_restore_record(path)
        maintenance.recover_gui_path(path)
    if not marker.exists():
        return ""
    if not authorized:
        return ("Восстановление не выполнено: заявка не связана с подтверждённым завершением программы. "
                "Текущая база сохранена. Повторите восстановление в настройках.")
    try:
        restored = backup.apply_pending_restore(expected_source=authorized["source"])
    finally:
        maintenance.retire_restore_owner(authorized)
    if in_progress():
        raise maintenance.MaintenanceBusy("Восстановление базы не завершено.")
    if marker.exists():
        restored += " Для новой попытки снова подтвердите восстановление в настройках."
    return restored


def main():
    global _COMMERCIAL_GUI_LOCK
    # --smoke-exit: проверочный запуск окна (задание Packaging, замеры): окно закрывается через 5 с после показа;
    # без проверки второго экземпляра, переноса рабочей папки, канала команд, очистки версий и модальных окон
    smoke = SMOKE_EXIT in sys.argv
    if smoke:
        if not os.environ.get(home_env()):
            # проверочный запуск - только на временной рабочей папке: на рабочих данных он был бы вторым экземпляром
            # рядом с работающей программой (бот, веб-версия, база пользователя; рецензия W4-A, С1)
            try:
                sys.stderr.write(f"{SMOKE_EXIT}: задайте временную рабочую папку в переменной {home_env()}; "
                                 "на рабочих данных проверочный запуск не выполняется\n")
            except Exception:  # noqa - у собранной программы (--windowed) stderr может отсутствовать
                pass
            return 2
        os.environ["COURTMON_NONINTERACTIVE"] = "1"
    import time
    t_start = time.perf_counter()
    sys.excepthook = excepthook
    set_app_id()
    app = QApplication(sys.argv)
    # Keep Qt's technical app name (QSettings/QStandardPaths identity) unchanged.
    app.setApplicationName("Мониторинг судебных дел (Commercial)" if commercial() else "Мониторинг судебных дел")
    if commercial():
        app.setApplicationDisplayName(display_name())
    app.setFont(QFont("Segoe UI", 10))
    from courtmon import icons
    app.setWindowIcon(icons.app_icon())
    gui_lock = None
    if not smoke:
        if commercial():
            # The successor waits for the old GUI to leave voluntarily.
            # It must never ask it to force-quit or start alongside it.
            restart = "--after-update" in sys.argv or "--restart" in sys.argv
            try:
                gui_lock = commercial_gui_lock(60_000 if restart else 0)
            except OSError:
                return 2
            if gui_lock is None:
                if not restart:
                    probe = _ping(500)
                    if probe is not None:
                        _send(probe, b"show")
                        probe.disconnectFromServer()
                return 0
            _COMMERCIAL_GUI_LOCK = gui_lock
            from courtmon import updater
            if updater.is_frozen() and not updater.commercial_current_matches():
                QMessageBox.warning(None, "CourtMonitor", "Запустите активную коммерческую версию через штатный ярлык.")
                return 2
        elif already_running():
            return 0
    if commercial():
        # Validate before any log, migration, restore or pending move opens a file.
        from courtmon.paths import ProfilePathError
        from courtmon.commercial_profile_selection import (
            ProfileSelectionError, choose_existing_profile, resolve_home, prepare_gui_database, finish_gui_database,
        )
        try:
            if os.environ.get(home_env()):
                app_dir()
            else:
                selected_home = resolve_home(gui_start=True)
        except ProfileSelectionError:
            if smoke or os.environ.get(home_env()) or not choose_existing_profile():
                return 2
            try:
                selected_home = app_dir()
            except (ProfilePathError, OSError):
                QMessageBox.warning(None, "CourtMonitor", "Рабочую папку не удалось подтвердить. Данные не изменены.")
                return 2
        except (ProfilePathError, OSError):
            QMessageBox.warning(None, "CourtMonitor", "Коммерческая рабочая папка недоступна или не изолирована "
                                "от личной версии. Укажите отдельную папку; данные не изменены.")
            return 2
    from courtmon import datamove
    moved = datamove.apply_pending() if not (smoke or os.environ.get(home_env())) else ""   # до открытия базы и журналов
    from courtmon import actionlog
    previous_crash = actionlog.setup(app_dir())
    report_exit_fault(app_dir())
    actionlog.install_qt(app)
    app.aboutToQuit.connect(actionlog.shutdown)
    from courtmon import docsearch
    app.aboutToQuit.connect(docsearch.stop)     # канал к индексу; сам индексатор продолжает работать в трее
    server = QLocalServer()
    if not smoke:                            # проверочный запуск не занимает канал работающей копии
        QLocalServer.removeServer(SERVER_NAME)   # коммерческий режим уже владеет эксклюзивным GUI lock
        if commercial():
            server.setSocketOptions(QLocalServer.UserAccessOption)
        listening = server.listen(SERVER_NAME)
        if commercial() and not listening:
            return 2

        from courtmon import updater
        updater.cleanup_old()
    from courtmon import selfproc
    selfproc.persist_certs()                     # сертификаты — не из временной папки (см. courtmon/selfproc.py)
    from courtmon.preload import preload
    preload()            # весь код сразу - кроме запуска запускателем без принудительной загрузки (courtmon/preload.py)
    from courtmon import backup
    restored = ""
    if commercial() and not smoke:
        try:
            restored = _recover_commercial_startup(db_path())
        except Exception:
            QMessageBox.warning(None, "CourtMonitor", "Не удалось подтвердить безопасное завершение предыдущей версии "
                                "или восстановления базы. Данные не изменяйте; обратитесь в поддержку.")
            return 2
    elif not smoke:
        restored = backup.apply_pending_restore()  # legacy: до открытия базы
    if commercial() and not os.environ.get(home_env()):
        try:
            selected_db_path = db_path()
            if selected_db_path.parent != selected_home:
                raise ProfileSelectionError()
            new_profile = prepare_gui_database(selected_db_path)
        except (ProfilePathError, OSError):
            QMessageBox.warning(None, "CourtMonitor", "Создание или выбор рабочей базы не подтверждены. "
                                "Повторное создание заблокировано. Обратитесь в поддержку.")
            return 2
        db = Database(selected_db_path, require_existing=True)
    else:
        selected_db_path = db_path()
        new_profile = not selected_db_path.exists()
        db = Database(selected_db_path)
    if commercial() and not os.environ.get(home_env()):
        # Recheck the durable selection after the initial DB is created.
        # A later missing database must not be treated as a fresh profile.
        try:
            finish_gui_database(selected_db_path)
        except (ProfilePathError, OSError):
            db.conn.close()
            QMessageBox.warning(None, "CourtMonitor", "Рабочую папку не удалось подтвердить. Обратитесь в поддержку.")
            return 2
    from courtmon import theme
    from courtmon.service import setting
    # 0.65.0: основное оформление — «Бордо с графитом» (палитра 4); прежние основные («Фирменное» до 0.58.0,
    # «синий с золотом» до 0.65.0) один раз заменяются на новое (вернуть прежнее можно в меню «Оформление»)
    from courtmon.ui_theme_startup import initialize_startup_theme
    initialize_startup_theme(db, commercial_profile=commercial(), new_profile=new_profile)
    # 0.67.2: основной браузер - ego lite (решение от 05.11.2026): один раз переключаются и работа с сайтами,
    # и открытие ссылок; вернуть окно Chrome можно в настройках («Работа с сайтами»)
    if not db.get_setting("ego_switched", ""):
        from courtmon import ego
        if ego.available():
            db.set_setting("browser_engine", "ego")
            if ego.exe_path():
                db.set_setting("browser", "ego")
            db.set_setting("ego_switched", "1")
    theme.apply(app, setting(db, "theme"))
    actionlog.set_theme(setting(db, "theme"))
    app.setQuitOnLastWindowClosed(False)  # программа продолжает работать в трее
    if smoke:
        smoke_guard()
    from courtmon import license as LIC
    if LIC.COMMERCIAL_BUILD:
        # Не строим основной интерфейс и не запускаем Service до успешной лицензии.
        # При недоступности сервера сохранённое подписанное разрешение действует до собственного срока.
        if not smoke and LIC._secure_account_token(db):
            LIC.refresh(db)
        if LIC.hard_locked(db):
            from courtmon.ui_license import LockDialog
            from PySide6.QtCore import QTimer
            login_dialog = LockDialog(db)
            login_dialog.showFullScreen()
            if smoke:
                actionlog.record("SMOKE LICENSE LOCK: full-screen account gate")
                QTimer.singleShot(SMOKE_SECONDS * 1000, login_dialog.reject)
            login_dialog.exec()
            if LIC.hard_locked(db):
                actionlog.shutdown()
                return 0
    w = MainWindow(db)

    from courtmon.appctl import local_message, local_disconnected

    def on_message(c, data):
        local_message(w, c, data, commercial_mode=commercial())

    def attach(c):
        c.readyRead.connect(lambda: on_message(c, bytes(c.readAll())))
        c.disconnected.connect(lambda: local_disconnected(w, c, commercial_mode=commercial()))
        if c.bytesAvailable():                   # команда пришла раньше, чем подключён обработчик
            on_message(c, bytes(c.readAll()))

    def on_connect():
        # все ожидающие соединения, а не одно: канал слушается с начала запуска, а обработчик подключается после
        # создания окна - соединения, пришедшие в этот промежуток, иначе оставались в очереди, и каждый следующий
        # запрос получал ответ, предназначенный прежнему (окно «не отвечало» на status; Packaging W3-A2)
        while server.hasPendingConnections():
            c = server.nextPendingConnection()
            if c:
                attach(c)
    server.newConnection.connect(on_connect)
    on_connect()

    if smoke or "--after-update" in sys.argv or "--restart" in sys.argv or "--minimized" not in sys.argv:
        # после обновления окно программы всегда открывается — видно, что программа работает в новой версии
        w.show_normal()
    if smoke:
        return smoke_exit(app, w, db, time.perf_counter() - t_start)
    if restored:
        QMessageBox.information(w, "Восстановление базы", restored)
    if moved:
        actionlog.record(moved)
        QMessageBox.information(w, "Рабочая папка программы", moved)
    if previous_crash:
        if commercial():
            QMessageBox.information(w, "Предыдущий сеанс",
                                    "Предыдущий сеанс завершился без штатной отметки. "
                                    "Технические сведения сохранены локально. "
                                    "Для поддержки сформируйте структурированный отчёт.")
        else:
            QMessageBox.information(w, "Программа была аварийно завершена",
                                    "При прошлом запуске программа аварийно завершилась. Отчёт о сбое и действиях, "
                                    f"которые ему предшествовали, сохранён в файл:\n{previous_crash}\n\nПришлите этот файл разработчику.")
    if "--after-update" in sys.argv:
        from PySide6.QtCore import QTimer
        from courtmon import __version__
        QTimer.singleShot(2500, lambda: w._toast("Программа обновлена",
                                                 f"Установлена версия {__version__}. Данные и настройки сохранены."))
        w.statusBar().showMessage(f"Программа обновлена до версии {__version__}")
    code = app.exec()
    if getattr(w, "_hard_exit", False):
        # передача работы новой копии: не ждать фоновых операций (опрос Telegram, браузер) — иначе новая версия
        # ждёт завершения этой; журналы к этому моменту уже закрыты (aboutToQuit)
        handover_exit(w, db, code)
    return code


def smoke_guard():
    """Проверочный запуск ничего не делает вовне (рецензия W4-A, С1): не запускает Telegram-бота и веб-версию, не
    выполняет плановые задачи службы (проверка дел, порталы, синхронизация, обновления), не переписывает записи
    Claude Desktop и автозапуск. Меняется только этот процесс, который через 5 с завершается."""
    from courtmon import claude_desktop, service
    noop = lambda *a, **k: None  # noqa: E731
    for name in ("start_bot", "web_apply", "tick", "run_check", "check_update_background"):
        setattr(service.Service, name, noop)
    service.set_autostart = noop
    for name in ("install", "retarget", "remove_pointing_to"):
        setattr(claude_desktop, name, lambda *a, **k: [])


def smoke_exit(app, w, db, ready):
    """Проверочный запуск: через SMOKE_SECONDS после показа окна - запись в журнал действий и строка «SMOKE» в
    stdout (если он есть), затем завершение с кодом 0 тем же путём, что и при передаче работы (handover_exit: без
    ожидания фоновых потоков и без сбоев деструкторов Qt). Ошибка запуска до этого места - код не 0 (excepthook)."""
    import json
    from PySide6.QtCore import QTimer
    from courtmon import __version__, actionlog
    info = {"version": __version__, "ready_s": round(ready, 3), "visible": w.isVisible(), "modules": len(sys.modules)}

    def done():
        info["modules_at_exit"] = len(sys.modules)
        actionlog.record(f"Проверочный запуск {SMOKE_EXIT}: окно показано за {info['ready_s']} с, завершение")
        try:
            print("SMOKE " + json.dumps(info, ensure_ascii=False), flush=True)
        except Exception:  # noqa - у собранной программы (--windowed) stdout может отсутствовать
            pass
        app.exit(0)
    QTimer.singleShot(SMOKE_SECONDS * 1000, done)
    code = app.exec()                    # журнал действий закрыт по aboutToQuit (actionlog.shutdown)
    handover_exit(w, db, code)
    return code


EXIT_FAULT_LOG = "сбой при выходе.log"


def handover_exit(w, db, code):
    """Завершение копии, уступающей место новой (обновление, перезапуск), без ожидания фоновых потоков.

    Прежде здесь был os._exit: это ExitProcess при живых потоках Python и Qt, после которого выполняются
    DLL_PROCESS_DETACH и деструкторы глобальных объектов Qt, обращающиеся к состоянию оборванных потоков; около 40%
    таких выходов завершались сбоем 0xC0000005 (рецензия W3-A1, С2), запускали отчёт об ошибках Windows и
    задерживали новую копию. Теперь: остановка таймеров окна, фиксация и закрытие базы, затем TerminateProcess
    своего процесса (без DLL_PROCESS_DETACH); os._exit - только если TerminateProcess недоступен. На время
    этих шагов faulthandler пишет в «сбой при выходе.log» рабочей папки (actionlog.shutdown его уже отключил);
    при следующем запуске непустой файл попадает в журнал действий."""
    import faulthandler
    log = None
    try:
        log = open(app_dir() / EXIT_FAULT_LOG, "a", encoding="utf-8")
        faulthandler.enable(log, all_threads=True)
    except Exception:  # noqa
        pass
    try:
        from PySide6.QtCore import QTimer
        for t in w.findChildren(QTimer):
            t.stop()
    except Exception:  # noqa
        pass
    try:
        # фоновые потоки (проверка дел, синхронизация, бот) пишут в базу своими соединениями: не дольше 2 с ждём
        # конца их текущей записи (рецензия W3-A2, Р6; незавершённая транзакция при выходе откатится целиком)
        from courtmon.db import wait_writes
        left = wait_writes(2.0, exclude=db.conn)
        if left:
            from courtmon import actionlog
            actionlog.record(f"Выход с передачей работы: {left} запись(ей) в базу не завершилась за 2 с - откатится")
    except Exception:  # noqa
        pass
    try:
        db.conn.commit()
        db.conn.close()
    except Exception:  # noqa
        pass
    for s in (sys.stdout, sys.stderr):
        try:
            s.flush()
        except Exception:  # noqa
            pass
    if os.name == "nt":
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            k32.TerminateProcess.argtypes = (ctypes.c_void_p, ctypes.c_uint)
            if log is not None:
                faulthandler.disable()
                log.close()
            k32.TerminateProcess(k32.GetCurrentProcess(), int(code) & 0xFFFFFFFF)
        except Exception:  # noqa
            pass
    os._exit(code)


def report_exit_fault(folder):
    """Сбой при прошлом завершении с передачей работы: запись в журнал действий; пустой файл удаляется."""
    from courtmon import log_safety
    p = folder / EXIT_FAULT_LOG
    try:
        if not p.exists():
            return ""
        if log_safety.commercial():
            if p.stat().st_size == 0:
                p.unlink()
                return ""
            os.replace(p, p.with_name(p.name + ".1"))
            from courtmon import actionlog
            actionlog.record("Сбой при прошлом завершении")
            return "Предыдущий сеанс завершился без штатной отметки."
        text = p.read_text(encoding="utf-8", errors="replace").strip()
        if not text:
            p.unlink()
            return ""
        os.replace(p, p.with_name(p.name + ".1"))
    except OSError:
        return ""
    from courtmon import actionlog
    actionlog.record("Сбой при прошлом завершении с передачей работы новой копии: " + text.splitlines()[0][:200])
    return text


if __name__ == "__main__":
    sys.exit(main())
