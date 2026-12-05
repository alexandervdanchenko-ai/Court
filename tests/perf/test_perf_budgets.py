"""Бюджеты памяти (план оптимизации, раздел 9.2).

(а) граф импортов сервера MCP - без допуска, на любой платформе (в том числе в задании build на Windows):
    без preload PySide6 не загружается совсем; с preload(include_ui=False), пока он действует, не загружаются
    QtWidgets и QtGui (QtCore допускается: service.py импортирует его на верхнем уровне); строгий вариант «с
    preload и без PySide6 вообще» ожидаемо не проходит до пакета W4-C;
(б) USS процесса после импорта сервера MCP без preload, (в) USS окна на пустой базе без preload и с preload,
(г) число потоков окна через 10 секунд - медиана пяти запусков в отдельных подпроцессах после прогрева не больше
бюджета из budgets.json. Проверки (б)-(г) выполняются только при COURTMON_PERF=1 и только на платформе и версии
Python, для которых откалиброван профиль бюджетов (иначе пропускаются: задание build на Windows их не выполняет);
(е) повторяемая нагрузка окна: 10 циклов прогрева, затем 50; наклон линии USS по последним 50 циклам не больше
порога калибровки - дополнительно только при COURTMON_PERF_SLOW=1 (в perf.yml - по расписанию и вручную).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "perf"))
import perfkit as K  # noqa: E402

BUDGETS = json.loads((Path(__file__).with_name("budgets.json")).read_text(encoding="utf-8"))
PROFILE = BUDGETS.get("profiles", {}).get(K.platform_key())

perf = pytest.mark.skipif(
    os.environ.get("COURTMON_PERF") != "1" or PROFILE is None,
    reason=f"бюджеты памяти: нужны COURTMON_PERF=1 и профиль {K.platform_key()} в tests/perf/budgets.json")


def _qt_modules(home, preload):
    """Модули PySide6, загруженные после импорта courtmon.mcp_server (и preload(include_ui=False))."""
    code = ("import sys, json, courtmon.mcp_server\n"
            + ("from courtmon.preload import preload; preload(include_ui=False)\n" if preload else "")
            + "print(json.dumps(sorted(m for m in sys.modules if m.split('.')[0] == 'PySide6')))")
    r = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), env=K.child_env(home),
                       capture_output=True, text=True, encoding="utf-8", timeout=180)
    assert r.returncode == 0, r.stderr[-2000:]
    return set(json.loads(r.stdout.strip().splitlines()[-1]))


def test_mcp_import_without_qt(tmp_path):
    """(а) Импорт courtmon.mcp_server без preload не загружает PySide6."""
    assert _qt_modules(tmp_path, preload=False) == set()


@pytest.mark.xfail(strict=False, reason="до W2-A: hotkeys.py загружает QtGui в сервер MCP (находка Н3)")
def test_mcp_preload_no_widgets(tmp_path):
    """(а) С preload(include_ui=False) не загружаются QtWidgets и QtGui (QtCore допускается)."""
    mods = _qt_modules(tmp_path, preload=True)
    assert not {"PySide6.QtWidgets", "PySide6.QtGui"} & mods, sorted(mods)


@pytest.mark.xfail(strict=False, reason="до W4-C: отказ от preload в серверах MCP")
def test_mcp_preload_no_pyside(tmp_path):
    """(а) Строгий вариант: с preload(include_ui=False) PySide6 не загружается совсем."""
    assert _qt_modules(tmp_path, preload=True) == set()


def _check(key, value):
    budget = PROFILE["budget"][key]
    shown = (f"{K.mb(value)} МБ, бюджет {K.mb(budget)} МБ" if key.endswith("_uss") else f"{value}, бюджет {budget}")
    assert value is not None, f"{key}: нет замера"
    assert value <= budget, f"{key}: медиана {shown} (профиль {K.platform_key()})"


slow = pytest.mark.skipif(
    os.environ.get("COURTMON_PERF") != "1" or os.environ.get("COURTMON_PERF_SLOW") != "1" or PROFILE is None
    or "window_cycle_slope" not in (PROFILE or {}).get("budget", {}),
    reason="повторяемая нагрузка: нужны COURTMON_PERF=1, COURTMON_PERF_SLOW=1 и порог наклона в профиле")


@pytest.fixture(scope="module")
def window_no_preload():
    return K.series("child_window.py", ["--at", "8,10"], ("8", "10"))


@perf
def test_mcp_uss_budget():
    """(б) USS сервера MCP без preload."""
    res = K.series("child_mcp.py", [], ("ready",))
    assert not any(r["info"].get("pyside6") for r in res)
    _check("mcp_no_preload_uss", K.median_of(res, "ready", "uss"))


@perf
def test_window_uss_budget_no_preload(window_no_preload):
    """(в) USS окна на пустой базе без preload (через 8 секунд после показа)."""
    _check("window_no_preload_uss", K.median_of(window_no_preload, "8", "uss"))


@perf
def test_window_uss_budget_preload():
    """(в) USS окна на пустой базе с preload (через 8 секунд после показа)."""
    res = K.series("child_window.py", ["--preload", "--at", "8"], ("8",))
    _check("window_preload_uss", K.median_of(res, "8", "uss"))


@perf
def test_window_threads_budget(window_no_preload):
    """(г) Число потоков окна через 10 секунд после показа."""
    _check("window_threads_10s", K.median_of(window_no_preload, "10", "threads"))


@slow
def test_window_cycle_slope():
    """(е) Повторяемая нагрузка окна: наклон USS по последним 50 циклам (байт на цикл) не больше порога."""
    value, vals, _info = K.cycle_slope()
    budget = PROFILE["budget"]["window_cycle_slope"]
    assert value <= budget, (f"наклон USS {value / 1024:.1f} КБ на цикл, порог {budget / 1024:.1f} КБ "
                             f"(USS от {K.mb(vals[0])} до {K.mb(vals[-1])} МБ)")
