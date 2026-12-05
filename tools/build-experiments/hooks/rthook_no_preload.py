# ЭКСПЕРИМЕНТ W3-A1 (только ветка perf/w3a1, в продукт не вливается).
#
# Runtime hook PyInstaller для экспериментальных сборок: при COURTMON_NO_PRELOAD=1 подменяет модуль
# courtmon.preload заглушкой, чтобы окно (main.py) и серверы MCP (mcp_server.main) запускались без принудительной
# загрузки всего кода. Нужен для честного сравнения вариантов сборки (план, раздел 7.1, K1) и для проверки подмены
# версии на ленивой загрузке (K2, пункт 1). Код продукта (main.py, courtmon/preload.py, courtmon/mcp_server.py)
# не меняется: заглушка ставится в sys.modules до первого импорта courtmon.preload. Без переменной окружения
# сборка ведёт себя как обычная.
import os
import sys
import types

if os.environ.get("COURTMON_NO_PRELOAD") == "1":
    _stub = types.ModuleType("courtmon.preload")
    _stub.__doc__ = "W3-A1: заглушка принудительной загрузки кода (COURTMON_NO_PRELOAD=1), только эксперимент"
    _stub.UI_PREFIXES = ("ui_",)
    _stub.UI_MODULES = set()

    def _preload(include_ui=True):
        return [], []

    _stub.preload = _preload
    _stub.W3A1_STUB = True
    sys.modules["courtmon.preload"] = _stub
