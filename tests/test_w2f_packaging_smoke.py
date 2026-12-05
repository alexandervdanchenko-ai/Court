"""W2-F: скрипт проверки собранной программы (tools/packaging/smoke.py) - на исходниках и на неисправном сервере."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SMOKE = ROOT / "tools" / "packaging" / "smoke.py"


def _run(*args, timeout=180):
    return subprocess.run([sys.executable, str(SMOKE), *args], capture_output=True, timeout=timeout,
                          encoding="utf-8", errors="replace")


def test_smoke_passes_on_sources():
    r = _run("--timeout", "60", "--", sys.executable, str(ROOT / "main.py"))
    assert r.returncode == 0, r.stdout + r.stderr
    for mode in ("--mcp", "--mcp-consultant", "--mcp-flash"):
        assert f"[OK] {mode}:" in r.stdout


def test_smoke_fails_on_empty_tools_and_hang(tmp_path):
    fake = tmp_path / "fake.py"
    fake.write_text(
        "import sys, json, time\n"
        "for raw in sys.stdin:\n"
        "    m = json.loads(raw)\n"
        "    if 'id' not in m: continue\n"
        "    if m['method'] == 'initialize':\n"
        "        r = {'protocolVersion': 'x', 'capabilities': {'tools': {}}, 'serverInfo': {'name': 'court-monitor'}}\n"
        "    else:\n"
        "        r = {'tools': []}\n"
        "    print(json.dumps({'jsonrpc': '2.0', 'id': m['id'], 'result': r}), flush=True)\n", encoding="utf-8")
    r = _run("--modes=--mcp", "--timeout", "10", "--", sys.executable, str(fake))
    assert r.returncode == 1 and "пустой список инструментов" in r.stdout
    hang = tmp_path / "hang.py"
    hang.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    r = _run("--modes=--mcp", "--timeout", "2", "--", sys.executable, str(hang))
    assert r.returncode == 1 and "нет ответа" in r.stdout
