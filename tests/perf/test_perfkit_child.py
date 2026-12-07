"""run_child (tools/perf/perfkit.py): срок действует при молчащем подпроцессе, обильный stderr не блокирует замер
(рецензия волн 1-2, A1)."""
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "perf"))
import perfkit as K  # noqa: E402


def _script(tmp_path, body):
    p = tmp_path / "child.py"
    p.write_text(body, encoding="utf-8")
    return str(p)                   # абсолютный путь: HERE / путь даёт сам путь


def test_silent_child_times_out(tmp_path):
    s = _script(tmp_path, "import sys, time\nsys.stderr.write('жду\\n'); sys.stderr.flush()\ntime.sleep(60)\n")
    t0 = time.monotonic()
    with pytest.raises(TimeoutError) as e:
        K.run_child(s, timeout=2)
    assert time.monotonic() - t0 < 20
    assert "жду" in str(e.value)               # хвост stderr в сообщении


def test_large_stderr_does_not_block(tmp_path):
    s = _script(tmp_path, "import sys\nsys.stderr.write('x' * 400000)\nsys.stderr.flush()\n"
                          "print('INFO {\"a\": 1}'); print('CHECK ready', flush=True)\n"
                          "sys.stdin.readline()\n")
    # подпроцесс ждёт ответа после точки замера: иначе он может завершиться раньше замера (гонка на Windows)
    r = K.run_child(s, timeout=60, uss=False, ack=True)
    assert r["info"] == {"a": 1} and "ready" in r


def test_early_exit_reports_stderr(tmp_path):
    s = _script(tmp_path, "import sys\nsys.stderr.write('ошибка импорта')\nsys.exit(3)\n")
    with pytest.raises(RuntimeError) as e:
        K.run_child(s, timeout=30)
    assert "ошибка импорта" in str(e.value)
