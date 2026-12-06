"""W3-A3 (контракт W4-A): запуск окна (updater.cleanup_old) не загружает сетевой стек requests."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_cleanup_old_does_not_import_requests(tmp_path):
    code = ("import sys, json; sys.path.insert(0, %r)\n"
            "from courtmon import updater\nupdater.cleanup_old()\n"
            "print(json.dumps({'requests': 'requests' in sys.modules, 'urllib3': 'urllib3' in sys.modules}))"
            % str(ROOT))
    import os
    env = dict(os.environ, COURTMON_HOME=str(tmp_path), LOCALAPPDATA=str(tmp_path / "local"))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, env=env)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout.strip().splitlines()[-1]) == {"requests": False, "urllib3": False}


def test_requests_attribute_still_available():
    from courtmon import updater
    import requests
    assert updater.requests is requests
