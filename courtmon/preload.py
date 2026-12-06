"""Загрузка всех модулей программы при запуске.

Собранная программа (один файл CourtMonitor.exe) читает код модулей из самого exe по мере надобности. Обновление
подменяет файл CourtMonitor.exe, а копия программы, запущенная раньше (например, Claude Desktop держит запущенным
сервер инструментов), продолжает работать — и при первом обращении к ещё не загруженному модулю читала бы его из
нового файла с другим расположением данных («Error -3 while decompressing data»). Поэтому все модули загружаются
сразу при старте, пока файл программы ещё тот же."""
import importlib
import pkgutil

import courtmon

# модули, которые не нужны без окна программы (сервер для Claude Desktop) и загружают графическую библиотеку;
# hotkeys - справочник горячих клавиш окна (QtGui), импортируется только из ui_* (проверяет tests/test_w2a_import_graph.py)
UI_PREFIXES = ("ui_",)
UI_MODULES = {"icons", "bp_icons", "cm_icons", "ph_icons", "theme", "actionlog", "hotkeys"}


def required() -> bool:
    """Нужна ли принудительная загрузка. Отключается (экспериментальная настройка для K2: COURTMON_NO_PRELOAD=1
    или файл no-preload в корне установки) ТОЛЬКО в процессе, запущенном постоянным запускателем из папки версии:
    там обновление ставит новую версию в другую папку и файлы работающей версии не меняются. В старой схеме
    (одиночный exe), из исходников и при прямом запуске exe версии загрузка включается всегда (план 7.1,
    «Переходный выпуск», «Выключенный компьютер»). Контракт: docs/perf/wave-3-contracts.md, раздел 6."""
    try:
        from . import layout
        return not (layout.launched_by_launcher() and layout.no_preload_requested())
    except Exception:  # noqa - при любой неясности - прежнее поведение
        return True


def preload(include_ui=True):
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
    for name in ("sqlite3", "json", "zipfile", "hashlib", "html", "concurrent.futures", "xml.etree.ElementTree",
                 "email", "csv", "docx", "pypdf", "bs4", "lxml", "requests", "websocket",
                 "ctypes", "ctypes.wintypes", "grpc", "grpc_tools.protoc", "google.protobuf.json_format", "google.protobuf.descriptor_pool",
                 "google.protobuf.message_factory", "google.protobuf.descriptor_pb2"):
        try:
            importlib.import_module(name)
        except Exception:  # noqa
            pass
    return loaded, failed
