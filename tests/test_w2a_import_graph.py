"""W2-A, Н3: сервер MCP с принудительной загрузкой кода (preload(include_ui=False)) не загружает QtWidgets и QtGui.

QtCore пока допускается (service.py импортирует его на верхнем уровне, план 7.3 п. 2); после W4-C сервер не должен
загружать PySide6 вовсе - строгий вариант отмечен xfail."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# импорт как при запуске «CourtMonitor.exe --mcp»; для каждого загруженного модуля PySide6 запоминается модуль
# программы, при импорте которого он загрузился (для понятного сообщения об ошибке)
PROBE = r"""
import builtins, json, sys
sys.path.insert(0, sys.argv[1])
_orig, _stack, culprit = builtins.__import__, [], {}
def _imp(name, globals=None, locals=None, fromlist=(), level=0):
    caller = (globals or {}).get("__name__", "?")
    before = set(sys.modules)
    _stack.append(caller)
    try:
        return _orig(name, globals, locals, fromlist, level)
    finally:
        _stack.pop()
        for m in set(sys.modules) - before:
            if m.startswith("PySide6") and m not in culprit:
                culprit[m] = next((c for c in reversed(_stack + [caller]) if c.startswith("courtmon")), caller)
builtins.__import__ = _imp
import courtmon.mcp_server
from courtmon.preload import preload
loaded, failed = preload(include_ui=False)
mods = sorted(m for m in sys.modules if m.split(".")[0] == "PySide6")
print(json.dumps({"pyside": mods, "culprit": {m: culprit.get(m) for m in mods}, "loaded": loaded, "failed": failed}))
"""


@pytest.fixture(scope="module")
def graph(tmp_path_factory):
    env = dict(os.environ, COURTMON_HOME=str(tmp_path_factory.mktemp("home")), QT_QPA_PLATFORM="offscreen",
               PYTHONIOENCODING="utf-8")
    p = subprocess.run([sys.executable, "-c", PROBE, str(ROOT)], capture_output=True, env=env, timeout=300,
                       cwd=str(ROOT))
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")
    return json.loads(p.stdout.decode("utf-8").strip().splitlines()[-1])


def test_mcp_preload_has_no_qtwidgets_qtgui(graph):
    bad = {m: graph["culprit"][m] for m in graph["pyside"] if m.split(".")[1:2] in (["QtWidgets"], ["QtGui"])}
    assert not bad, f"модули Qt окна в сервере MCP (модуль -> кто загрузил): {bad}"


def test_mcp_skips_settings_layout(graph):
    assert "settings_layout" not in graph["loaded"]


def test_preload_still_loads_non_ui_modules(graph):
    assert {"mcp_server", "service", "db", "consultant_tools"} <= set(graph["loaded"])
    assert "hotkeys" not in graph["loaded"] and not any(m.startswith("ui_") for m in graph["loaded"])


@pytest.mark.xfail(strict=False, reason="до W4-C: QtCore загружается через service.py (план 7.3 п. 2)")
def test_mcp_preload_without_pyside6(graph):
    assert not graph["pyside"], {m: graph["culprit"][m] for m in graph["pyside"]}


def test_hotkeys_import_does_not_load_qt():
    """Справочник горячих клавиш загружает Qt только при вызове функций окна."""
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import courtmon.hotkeys as H; "
            "assert H.CASES and H.label_map(); print(any(m.startswith('PySide6') for m in sys.modules))")
    p = subprocess.run([sys.executable, "-c", code, str(ROOT)], capture_output=True, timeout=120, cwd=str(ROOT))
    assert p.returncode == 0, p.stderr
    assert p.stdout.decode().strip() == "False"
