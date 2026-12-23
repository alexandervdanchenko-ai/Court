"""Disposable Windows runner only. Never run on a real workstation."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from courtmon.commercial_package import verify_archive, verify_installed

def run(*args, expected=0, timeout=300):
    p = subprocess.run([str(x) for x in args], timeout=timeout)
    if p.returncode != expected:
        raise RuntimeError(f"Unexpected exit {p.returncode}, expected {expected}")
    return p

def main():
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Only disposable Windows Actions runner")
    vid = sys.argv[1]
    local = Path(os.environ["LOCALAPPDATA"])
    personal = local / "CourtMonitor"
    commercial = local / "CourtMonitor-commercial"
    assert not personal.exists() and not commercial.exists(), "Runner must be clean"
    personal.mkdir()
    sentinel = personal / "personal-sentinel.txt"
    sentinel.write_text("unchanged", encoding="utf-8")
    package = ROOT / "dist/package"
    verified = verify_archive(package / "CourtMonitor-win64.zip",
                              (package / "synthetic-manifest.json").read_bytes(),
                              0, historical=True)
    pointer = f"versions\\{vid}\\CourtMonitor-{vid}.exe"
    setup = ROOT / "installer_out/CourtMonitorCommercialSetup.exe"
    run(setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART")
    assert (commercial / "current").read_text().strip() == pointer
    verify_installed(commercial / "versions" / vid, verified)
    assert sentinel.read_text() == "unchanged"
    assert (commercial / "CourtMonitor.exe").read_bytes() == (ROOT / "dist/launcher/CourtMonitor.exe").read_bytes()
    run(sys.executable, ROOT / "tools/packaging/smoke.py", commercial / "CourtMonitor.exe", "--timeout", "180", "--expect-license-lock", timeout=800)
    # Broken current must not trigger unsigned previous fallback. Use isolated fixture.
    with tempfile.TemporaryDirectory() as d:
        fixture = Path(d)
        launcher = fixture / "CourtMonitor.exe"
        shutil.copyfile(commercial / "CourtMonitor.exe", launcher)
        probe_dest = fixture / "versions" / vid / f"CourtMonitor-{vid}.exe"
        probe_dest.parent.mkdir(parents=True)
        shutil.copyfile(ROOT / "dist/launcher/probe.exe", probe_dest)
        (fixture / "previous").write_text(pointer, encoding="utf-8")
        (fixture / "current").write_text("invalid", encoding="utf-8")
        p = subprocess.run([str(launcher)], timeout=30)
        assert p.returncode != 0
        assert "no legacy fallback" in (fixture / "launcher.log").read_text(errors="replace")
    # Data persists outside the version directory; no personal cleanup.
    data = commercial / "synthetic-user-files"
    data.mkdir()
    (data / "sample.txt").write_text("keep")
    run(commercial / "unins000.exe", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART")
    assert sentinel.read_text() == "unchanged"
    assert (data / "sample.txt").read_text() == "keep"
    assert not (commercial / "current").exists()
    print("Commercial signed package, install / MCP lock / no fallback / isolated uninstall OK")

if __name__ == "__main__":
    main()
