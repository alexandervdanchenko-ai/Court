"""Общие фикстуры проверок."""
import shutil
import os
import socket
from pathlib import Path

import pytest


def chrome_exe():
    from courtmon.browser import find
    for p in (find("chrome"), shutil.which("chromium"), shutil.which("google-chrome"), "/opt/pw-browsers/chromium"):
        if p and Path(p).exists():
            return p
    return None


@pytest.fixture()
def browser(tmp_path):
    """Chrome без окна с отдельным профилем (как окно браузера программы); без Chrome проверка пропускается."""
    exe = chrome_exe()
    if not exe:
        pytest.skip("Chrome не установлен")
    from courtmon.cdp import Chrome
    from courtmon.cdp import CdpError
    for attempt in range(3):          # на сервере сборки Chrome иногда запускается дольше обычного
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        args=["--headless=new","--no-sandbox","--disable-gpu"]
        if os.environ.get("COURTMON_ACCEPTANCE_OFFLINE")=="1":
            args += ["--disable-background-networking","--disable-component-update","--no-proxy-server",
                     "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1"]
        ch = Chrome(tmp_path / f"profile{attempt}", port, exe=exe, extra_args=args)
        try:
            ch.launch("about:blank", wait=45)
            break
        except CdpError:
            if attempt == 2:
                raise
    yield ch
    try:
        import requests
        from courtmon.cdp import Tab
        ws = requests.get(ch.base + "/json/version", timeout=5).json()["webSocketDebuggerUrl"]
        Tab(ws).call("Browser.close", timeout=5)
    except Exception:  # noqa
        pass
