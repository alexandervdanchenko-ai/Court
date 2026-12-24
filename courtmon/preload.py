"""Загрузка всех модулей программы при запуске.

Собранная программа (один файл CourtMonitor.exe) читает код модулей из самого exe по мере надобности. Обновление
подменяет файл CourtMonitor.exe, а копия программы, запущенная раньше (например, Claude Desktop держит запущенным
сервер инструментов), продолжает работать — и при первом обращении к ещё не загруженному модулю читала бы его из
нового файла с другим расположением данных («Error -3 while decompressing data»). Поэтому все модули загружаются
сразу при старте, пока файл программы ещё тот же."""
import importlib
import os
import pkgutil

import courtmon

# модули, которые не нужны без окна программы (сервер для Claude Desktop) и загружают графическую библиотеку;
# hotkeys - справочник горячих клавиш окна (QtGui), импортируется только из ui_* (проверяет tests/test_w2a_import_graph.py)
UI_PREFIXES = ("ui_",)
UI_MODULES = {"icons", "bp_icons", "cm_icons", "ph_icons", "theme", "actionlog", "hotkeys", "settings_layout"}

# библиотеки, которые программа загружает «лениво» (внутри функций); при принудительной загрузке - сразу
LIBRARIES = ("sqlite3", "json", "zipfile", "hashlib", "html", "concurrent.futures", "xml.etree.ElementTree",
             "email", "csv", "docx", "pypdf", "bs4", "lxml", "requests", "websocket", "openpyxl",
             "ctypes", "ctypes.wintypes", "grpc", "grpc_tools.protoc", "google.protobuf.json_format",
             "google.protobuf.descriptor_pool", "google.protobuf.message_factory", "google.protobuf.descriptor_pb2")


# Решение по K2 (план 7.1, 10 этап 6): True - в новой схеме (запуск запускателем из папки версии) код по умолчанию
# не загружается принудительно; False - отказ только по экспериментальной настройке no-preload (до решения K2).
DEFAULT_NO_PRELOAD = False

# Настройка отката «загружать весь код при запуске» (план 7.2 и 12.3, два выпуска после включения отказа): переменная
# окружения COURTMON_PRELOAD_ALL=1 или файл preload-all в корне установки (рядом с запускателем, не в OneDrive:
# действует на этом компьютере для окна и всех серверов MCP). Сильнее no-preload и DEFAULT_NO_PRELOAD.
# Контракт: docs/perf/wave-4-contracts.md, раздел 1.
PRELOAD_ALL_ENV = "COURTMON_PRELOAD_ALL"
PRELOAD_ALL_FLAG = "preload-all"


def full_requested() -> bool:
    """Настройка отката «загружать весь код при запуске» включена."""
    if os.environ.get(PRELOAD_ALL_ENV) == "1":
        return True
    try:
        from . import layout
        root = layout.version_root() if layout.versioned() else None
        return bool(root and (root / PRELOAD_ALL_FLAG).exists())
    except Exception:  # noqa - при любой неясности - не мешать решению required()
        return False


def required() -> bool:
    """Нужна ли принудительная загрузка. Отказ от неё возможен ТОЛЬКО в процессе, запущенном постоянным запускателем
    из папки версии: там обновление ставит новую версию в другую папку и файлы работающей версии не меняются. Отказ
    включается настройкой no-preload (COURTMON_NO_PRELOAD=1 или файл no-preload в корне установки; экспериментальная
    настройка K2) или по умолчанию после решения K2 (DEFAULT_NO_PRELOAD). Настройка отката preload-all возвращает
    загрузку всего кода. В старой схеме (одиночный exe), из исходников и при прямом запуске exe версии загрузка
    включается всегда (план 7.1, «Переходный выпуск», «Выключенный компьютер»). Контракты: docs/perf/wave-3-contracts.md,
    раздел 6; docs/perf/wave-4-contracts.md, раздел 1."""
    try:
        from . import layout
        if not layout.launched_by_launcher():
            return True
        if full_requested():
            return True
        return not (DEFAULT_NO_PRELOAD or layout.no_preload_requested())
    except Exception:  # noqa - при любой неясности - прежнее поведение
        return True


def preload(include_ui=True):
    """Загрузить все модули программы и библиотеки из LIBRARIES (старая схема и настройка отката). Без принудительной
    загрузки (required() == False) ничего не загружает: ни модулей программы, ни grpc, grpc_tools.protoc и
    google.protobuf - их загружают использующие функции (consultant: компилятор только при устаревшем кеше)."""
    if not required():
        return [], []
    loaded, failed = [], []
    for m in pkgutil.iter_modules(courtmon.__path__):
        if not include_ui and (m.name.startswith(UI_PREFIXES) or m.name in UI_MODULES):
            continue
        try:
            importlib.import_module(f"courtmon.{m.name}")
            loaded.append(m.name)
        except Exception as ex:  # noqa — модуль, который не загружается, не мешает запуску остальных
            failed.append((m.name, str(ex)))
    # стандартные модули, которые программа подгружает «лениво»
    for name in LIBRARIES:
        try:
            importlib.import_module(name)
        except Exception:  # noqa
            pass
    return loaded, failed
