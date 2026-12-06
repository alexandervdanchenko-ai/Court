"""W3-A2: постоянный путь программы (paths.launcher_path) у всех потребителей и обновление новой схемы.

Главное требование плана 7.1 («Пути к программе»): ни одна строка, записываемая во внешнюю конфигурацию (Claude
Desktop, автозапуск Windows, команда перезапуска и запуска после обновления), не содержит каталог версии.
Платформа Windows подменяется: sys.frozen, sys.executable в versions\\<vid>, sys.platform и модуль winreg."""
import hashlib
import json
import sys
import types
from pathlib import Path

import pytest

from courtmon import layout as L

VID = "0.69.0-b412"


@pytest.fixture
def versioned(tmp_path, monkeypatch):
    root = tmp_path / "Local" / "CourtMonitor"
    vdir = root / "versions" / VID
    vdir.mkdir(parents=True)
    exe = vdir / L.exe_name(VID)
    exe.write_bytes(b"MZ")
    (root / "CourtMonitor.exe").write_bytes(b"MZ")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    return types.SimpleNamespace(root=root, vdir=vdir, exe=exe, launcher=root / "CourtMonitor.exe")


def _no_version_dir(text, ns):
    t = str(text)
    return "versions" not in t.lower() and VID not in t and str(ns.vdir) not in t


def test_paths_launcher_path(versioned):
    from courtmon import paths
    assert paths.launcher_path() == versioned.launcher


def test_claude_desktop_entries_and_file(versioned, tmp_path):
    from courtmon import claude_desktop as CD
    cfg = tmp_path / "Claude" / "claude_desktop_config.json"
    CD.install([cfg])
    data = json.loads(cfg.read_text(encoding="utf-8"))
    servers = data["mcpServers"]
    assert {k: v["command"] for k, v in servers.items()} == {k: str(versioned.launcher) for k in CD.KEYS}
    assert [servers[k]["args"] for k in CD.KEYS] == [["--mcp"], ["--mcp-consultant"], ["--mcp-flash"]]
    assert _no_version_dir(cfg.read_text(encoding="utf-8"), versioned)
    assert CD.status([cfg]) == "ok"


def test_claude_desktop_rewrites_old_onefile_entry(versioned, tmp_path):
    """Запись прежней установки (одиночный exe) переписывается на запускатель (ui_main при запуске окна)."""
    from courtmon import claude_desktop as CD
    cfg = tmp_path / "claude_desktop_config.json"
    old = {"command": r"C:\Users\u\AppData\Local\Programs\CourtMonitor\CourtMonitor.exe", "args": ["--mcp"]}
    cfg.write_text(json.dumps({"mcpServers": {"court-monitor": old, "other": {"command": "x"}}}), encoding="utf-8")
    assert CD.status([cfg]) == "other"
    CD.install([cfg])
    servers = json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]
    assert servers["court-monitor"]["command"] == str(versioned.launcher) and servers["other"] == {"command": "x"}


def test_autostart_uses_launcher(versioned, monkeypatch):
    from courtmon import service
    store = {}

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    fake = types.SimpleNamespace(HKEY_CURRENT_USER=1, KEY_SET_VALUE=2, REG_SZ=1, OpenKey=lambda *a: Key(),
                                 SetValueEx=lambda k, name, r, t, v: store.__setitem__(name, v),
                                 DeleteValue=lambda k, name: store.pop(name))
    monkeypatch.setitem(sys.modules, "winreg", fake)
    monkeypatch.setattr(sys, "platform", "win32")
    service.set_autostart(True)
    assert store["CourtMonitor"] == f'"{versioned.launcher}" --minimized'
    assert _no_version_dir(store["CourtMonitor"], versioned)


def test_restart_and_update_launch_via_launcher(versioned, monkeypatch):
    from courtmon import selfproc, updater
    got = []
    monkeypatch.setattr(selfproc.subprocess, "Popen", lambda args, **k: got.append((args, k["env"])))
    monkeypatch.setenv("COURTMON_LAUNCHER", str(versioned.launcher))
    selfproc.spawn(selfproc.self_args(["--restart"]))
    updater.launch_new(["--minimized"])
    assert got[0][0] == [str(versioned.launcher), "--restart"]
    assert got[1][0] == [str(versioned.launcher), "--after-update", "--minimized"]
    assert all(_no_version_dir(" ".join(a), versioned) for a, _ in got)
    assert all("COURTMON_LAUNCHER" not in env for _, env in got)       # признак ставит только запускатель


def test_legacy_paths_unchanged(tmp_path, monkeypatch):
    """Старая схема (одиночный exe): всё по-прежнему указывает на sys.executable."""
    from courtmon import claude_desktop as CD, selfproc
    exe = tmp_path / "OneDrive" / "CourtMonitor.exe"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    assert CD.server_entry() == {"command": str(exe), "args": ["--mcp"]}
    assert selfproc.self_args(["--restart"]) == [str(exe), "--restart"]


def test_docsearch_bundle_next_to_launcher(versioned, monkeypatch):
    from courtmon import docsearch
    monkeypatch.delenv("COURTMON_INDEX_OSR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(versioned.root.parent.parent / "elsewhere"))
    b = versioned.root / "index_osr"
    b.mkdir()
    (b / docsearch.GUI_EXE).write_bytes(b"")
    assert docsearch.bundle_dir() == b


def test_appctl_status_reports_launcher(versioned, monkeypatch):
    from courtmon import appctl
    monkeypatch.setattr(appctl, "send", lambda *a, **k: None)
    monkeypatch.setattr(appctl, "browser_status", lambda: {})
    st = appctl.status(check_latest=False)
    assert st["tools_server"]["launcher"] == str(versioned.launcher)
    assert st["tools_server"]["file"] == str(versioned.exe)


def test_unpack_dir_onedir_vs_onefile(versioned, monkeypatch, tmp_path):
    from courtmon import selfproc
    monkeypatch.setattr(sys, "_MEIPASS", str(versioned.vdir / "_internal"), raising=False)
    assert selfproc.unpack_dir() is None                 # --onedir: распаковки нет, наблюдение не нужно
    tmpd = tmp_path / "Temp" / "_MEI123"
    tmpd.mkdir(parents=True)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmpd), raising=False)
    assert selfproc.unpack_dir() == tmpd


def test_resources_counts_launcher_in_program(versioned):
    from courtmon import resources as R
    procs = {
        10: {"ppid": 1, "name": "CourtMonitor.exe", "exe": str(versioned.launcher), "cmdline": [str(versioned.launcher)],
             "create_time": 100},
        11: {"ppid": 10, "name": L.exe_name(VID), "exe": str(versioned.exe), "cmdline": [str(versioned.exe)],
             "create_time": 101},
        20: {"ppid": 1, "name": "CourtMonitor.exe", "exe": str(versioned.launcher),
             "cmdline": [str(versioned.launcher), "--mcp"], "create_time": 102},
        21: {"ppid": 20, "name": L.exe_name(VID), "exe": str(versioned.exe), "cmdline": [str(versioned.exe), "--mcp"],
             "create_time": 103},
    }
    ctx = {"profile": "", "index_dirs": [], "tunnel_exe": None, "tunnel_pid": 0, "app_home": None,
           "launcher": str(versioned.launcher), "frozen": True}
    g = R.assign_groups(procs, 11, ctx)
    assert g[R.G_APP] == {10, 11} and g[R.G_MCP] == {20, 21}


# ---------------------------------------------------------------- обновление новой схемы
class _Resp:
    def __init__(self, body):
        self.body = body
        self.status_code = 200
        self.headers = {"Content-Length": str(len(body))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_content(self, n):
        for i in range(0, len(self.body), n):
            yield self.body[i:i + n]


def test_latest_reports_package(monkeypatch):
    from courtmon import updater as U
    bot = {"login": U.PUBLISHER}
    rel = {"tag_name": "v0.69.0-build412", "body": "", "assets": [
        {"name": "CourtMonitor.exe", "url": "u1", "browser_download_url": "d1", "size": 5, "uploader": bot,
         "digest": "sha256:" + "a" * 64},
        {"name": "CourtMonitor-win64.zip", "url": "u2", "browser_download_url": "d2", "size": 7, "uploader": bot,
         "digest": "sha256:" + "b" * 64}]}
    monkeypatch.setattr(U.requests, "get", lambda *a, **k: types.SimpleNamespace(status_code=200, json=lambda: rel))
    info = U.latest()
    assert info["asset_url"] == "u1" and info["package"] == {"asset_url": "u2", "download_url": "d2", "size": 7,
                                                             "sha256": "b" * 64}
    rel["assets"][1]["uploader"] = {"login": "someone"}          # пакет, загруженный не сборкой, не принимается
    assert U.latest()["package"] is None


def test_download_package_in_versioned_mode(versioned, monkeypatch, tmp_path):
    from courtmon import updater as U
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    body = b"PK" + b"\0" * 1_500_000
    seen = []
    monkeypatch.setattr(U.requests, "get", lambda url, **k: seen.append(url) or _Resp(body))
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("файл читается целиком"))
    info = {"build": 413, "download_url": "exe-url", "size": 10, "sha256": "x",
            "package": {"asset_url": "a", "download_url": "zip-url", "size": len(body),
                        "sha256": hashlib.sha256(body).hexdigest()}}
    p = U.download(info)
    assert seen == ["zip-url"] and p.suffix == ".zip" and p.stat().st_size == len(body)
    with pytest.raises(U.UpdateError, match="пакета"):
        U.download(dict(info, package=None))


def test_download_rejects_wrong_signature(versioned, monkeypatch, tmp_path):
    from courtmon import updater as U
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    body = b"MZ" + b"\0" * 1_500_000                       # exe вместо пакета
    monkeypatch.setattr(U.requests, "get", lambda url, **k: _Resp(body))
    info = {"build": 413, "package": {"asset_url": "a", "download_url": "z", "size": len(body),
                                      "sha256": hashlib.sha256(body).hexdigest()}}
    with pytest.raises(U.UpdateError, match="повреждён"):
        U.download(info)


def test_install_and_restart_versioned(versioned, monkeypatch, tmp_path):
    from courtmon import selfproc, updater as U
    calls, started = [], []
    monkeypatch.setattr(L, "install_package", lambda z, root, checks=(): calls.append((Path(z), root, checks)) or "0.70.0-b413")
    monkeypatch.setattr(selfproc.subprocess, "Popen", lambda args, **k: started.append(args))
    z = tmp_path / "p.zip"
    z.write_bytes(b"PK")
    assert U.install_and_restart(z) == "0.70.0-b413"
    assert calls[0][1] == versioned.root and calls[0][2] is U.PRE_SWITCH_CHECKS
    assert started == [[str(versioned.launcher), "--after-update"]] and not z.exists()

    def bad(*a, **k):
        raise L.LayoutError("не прошёл проверку")
    monkeypatch.setattr(L, "install_package", bad)
    with pytest.raises(U.UpdateError, match="не прошёл"):
        U.install_and_restart(z, launch=False)


def test_cleanup_old_prunes_in_versioned_mode(versioned, monkeypatch):
    from courtmon import updater as U
    called = []
    monkeypatch.setattr(L, "prune", lambda *a, **k: called.append(1) or [])
    U.cleanup_old()
    assert called == [1]


def test_check_writable_versioned(versioned):
    from courtmon import updater as U
    (versioned.root / "versions").mkdir(exist_ok=True)
    U.check_writable()                                   # корень установки доступен на запись - без ошибки


def test_no_external_string_contains_version_dir(versioned, tmp_path, monkeypatch):
    """Сводная проверка: всё, что уходит во внешнюю конфигурацию, указывает на запускатель."""
    from courtmon import claude_desktop as CD, paths, selfproc
    strings = [json.dumps(CD.entries(), ensure_ascii=False), str(paths.launcher_path()),
               " ".join(selfproc.self_args(["--restart"]))]
    assert all(_no_version_dir(s, versioned) for s in strings), strings


# ---------------------------------------------------------------- рецензия W3-A2: С1, С3, Р5
def test_external_path_legacy_prefers_new_layout(tmp_path, monkeypatch):
    """Одиночный exe старой схемы пишет во внешние записи запускатель, если новая раскладка уже установлена;
    перезапуск старой копии по-прежнему идёт через её собственный файл."""
    from courtmon import claude_desktop as CD, paths, selfproc
    old = tmp_path / "Programs" / "CourtMonitor" / "CourtMonitor.exe"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(old))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    assert paths.external_path() == old                              # новой раскладки нет
    root = tmp_path / "Local" / "CourtMonitor"
    (root / "versions" / VID).mkdir(parents=True)
    (root / "versions" / VID / L.exe_name(VID)).write_bytes(b"MZ")
    (root / "CourtMonitor.exe").write_bytes(b"MZ")
    assert paths.external_path() == old                              # указателя нет - раскладка не готова
    L.switch(root, VID)
    assert paths.external_path() == root / "CourtMonitor.exe"
    assert CD.server_entry()["command"] == str(root / "CourtMonitor.exe")
    assert selfproc.self_args(["--restart"]) == [str(old), "--restart"]


def test_retarget_and_remove_claude_entries(versioned, tmp_path):
    from courtmon import claude_desktop as CD
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps({"mcpServers": {"court-monitor": {"command": "C:/old/CourtMonitor.exe", "args": ["--mcp"]},
                                            "x": {"command": "x"}}}), encoding="utf-8")
    b.write_text(json.dumps({"mcpServers": {"x": {"command": "x"}}}), encoding="utf-8")
    assert CD.retarget([a, b]) == [a]                                # без записей программы - не добавляется
    sa = json.loads(a.read_text(encoding="utf-8"))["mcpServers"]
    assert {sa[k]["command"] for k in CD.KEYS} == {str(versioned.launcher)} and sa["x"] == {"command": "x"}
    assert "court-monitor" not in json.loads(b.read_text(encoding="utf-8"))["mcpServers"]
    other = dict(sa, consultant={"command": "C:/другая/CourtMonitor.exe", "args": ["--mcp-consultant"]})
    a.write_text(json.dumps({"mcpServers": other}), encoding="utf-8")
    assert CD.remove_pointing_to(versioned.launcher, [a, b]) == [a]
    left = json.loads(a.read_text(encoding="utf-8"))["mcpServers"]
    assert set(left) == {"x", "consultant"}                          # чужая установка и чужой коннектор остались


def test_install_package_bad_zip_is_update_error(versioned, tmp_path):
    from courtmon import updater as U
    z = tmp_path / "broken.zip"
    z.write_bytes(b"PK\x03\x04 not a zip")
    with pytest.raises(U.UpdateError, match="повреждён"):
        U.install_and_restart(z, launch=False)
    assert L.read_pointer(versioned.root) is None


def test_install_async_runs_in_background(monkeypatch):
    import os
    import threading
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from courtmon import ui_update, updater as U
    main_thread, seen, done = threading.get_ident(), [], []

    def fake(path, launch=True):
        seen.append(threading.get_ident())
        if path == "bad":
            raise ValueError("сбой")
    monkeypatch.setattr(U, "install_and_restart", fake)
    ui_update.install_async("ok", done.append)
    ui_update.install_async("bad", done.append)
    import time
    for _ in range(200):
        QCoreApplication.processEvents()
        if len(done) == 2:
            break
        time.sleep(0.01)
    assert sorted(done) == ["", "ValueError: сбой"] and main_thread not in seen
    assert app is not None
