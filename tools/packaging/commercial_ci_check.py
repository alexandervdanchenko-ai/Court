"""Disposable Windows runner only. Never run on a real workstation."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from courtmon.commercial_package import verify_archive, verify_installed
from courtmon import commercial_install, signed_updates, updater, layout

def run(*args, expected=0, timeout=300):
    p = subprocess.run([str(x) for x in args], timeout=timeout)
    if p.returncode != expected:
        raise RuntimeError(f"Unexpected exit {p.returncode}, expected {expected}")
    return p

def verify_test_manifest_boundary(raw):
    """Check the actual artifact cannot be trusted under another key or update origin."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key,url=signed_updates.config()
    signed_updates.verify_manifest(raw,key,url,0)
    independent=Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo)
    for wrong_key,wrong_url in ((independent,url),(key,"https://stable.example.invalid/latest.json")):
        try:
            signed_updates.verify_manifest(raw,wrong_key,wrong_url,0)
        except signed_updates.SignedUpdateError:
            continue
        raise RuntimeError("Test package crossed an independent trust boundary")


def main():
    if (os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("GITHUB_REF") != "refs/heads/test/audit-commercial-windows-v4"):
        raise RuntimeError("Only exact test-only disposable Windows Actions runner")
    from courtmon import build_config
    if not (build_config.COMMERCIAL_BUILD is True
            and build_config.DEFAULT_SERVER == "https://license.example.invalid"
            and build_config.UPDATE_MANIFEST_URL == "https://updates.example.invalid/latest.json"
            and not build_config.PERSONAL_MOBILE_EXPERIMENT):
        raise RuntimeError("Synthetic commercial keys and fixed test-only endpoints required")
    vid = sys.argv[1]
    local = Path(os.environ["LOCALAPPDATA"])
    personal = local / "CourtMonitor"
    commercial = local / "CourtMonitor-commercial"
    assert not personal.exists() and not commercial.exists(), "Runner must be clean"
    personal.mkdir()
    sentinel = personal / "personal-sentinel.txt"
    sentinel.write_text("unchanged", encoding="utf-8")
    package = ROOT / "dist/package"
    raw=(package / "synthetic-manifest.json").read_bytes()
    verify_test_manifest_boundary(raw)
    verified = verify_archive(package / "CourtMonitor-win64.zip",raw,
                              0, historical=True)
    pointer = f"versions\\{vid}\\CourtMonitor-{vid}.exe"
    setup = ROOT / "installer_out/CourtMonitorCommercialSetup.exe"
    run(setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART")
    assert (commercial / "current").read_text().strip() == pointer
    verify_installed(commercial / "versions" / vid, verified)
    assert sentinel.read_text() == "unchanged"
    assert (commercial / "CourtMonitor.exe").read_bytes() == (ROOT / "dist/launcher/CourtMonitor.exe").read_bytes()
    run(sys.executable, ROOT / "tools/packaging/commercial_ci_smoke.py", commercial / "CourtMonitor.exe", "--timeout", "180", "--expect-license-lock", "--window", timeout=800)
    assert commercial_install.verify_active_history(commercial)==vid
    # Short lock-only process probe; never present it as active monitoring or 24h acceptance.
    run(sys.executable, ROOT/"tools/packaging/locked_resource_probe.py",commercial/"CourtMonitor.exe",
        "--out",ROOT/"locked-resource.json","--idle-seconds","10",timeout=800)
    # Actual second PyInstaller package: real signed activation, local test DB backup and rollback.
    next_vid=os.environ["NEXT_VID"]
    next_package=ROOT / "dist/next-package"
    verify_test_manifest_boundary((next_package/"synthetic-manifest.json").read_bytes())
    staged=signed_updates.staging_dir()/(next_vid+".zip")
    shutil.copyfile(next_package/"CourtMonitor-win64.zip",staged)
    shutil.copyfile(next_package/"synthetic-manifest.json",signed_updates._sidecar(staged))
    with tempfile.TemporaryDirectory() as test_home:
        os.environ["COURTMON_COMMERCIAL_HOME"]=test_home
        from courtmon.db import Database
        from courtmon.paths import db_path
        from courtmon import maintenance
        db=Database(db_path())
        test_number="SYNTHETIC-CI-CASE"
        case_id=db.save_case({"category":"Гражданское дело (ГПК РФ)","number":test_number,"monitored":0})
        from courtmon import backup
        backup_folder=backup.backup_dir(db)
        token=maintenance.acquire(db)
        maintenance.require(db.path, token)
        db.conn.close()
        checks=[updater.commercial_db_schema_check,updater.backup_before_switch]
        current_build=int(vid.rsplit("-b",1)[1])
        assert commercial_install.activate(staged,commercial,vid,current_build,checks)==next_vid
        assert commercial_install.verify_active_history(commercial)==next_vid
        assert layout.read_pointer(commercial)==next_vid
        run(sys.executable, ROOT/"tools/packaging/commercial_ci_smoke.py",commercial/"CourtMonitor.exe","--timeout","180","--expect-license-lock","--window",timeout=800)
        maintenance.require(db_path(), token)
        assert commercial_install.rollback(commercial,checks,expected=(next_vid,vid))==(next_vid,vid)
        assert commercial_install.verify_active_history(commercial)==vid
        assert layout.read_pointer(commercial)==vid
        maintenance.recover_gui_path(db_path())
        assert not maintenance.pending_path(db_path())
        db=Database(db_path())
        assert db.case(case_id)["number"]==test_number
        copies=backup.list_backups(backup_folder)
        assert len(copies)>=2 and all(not backup.check_backup(p) for p,_ in copies)
        db.conn.close()
        run(sys.executable, ROOT/"tools/packaging/commercial_ci_smoke.py",commercial/"CourtMonitor.exe","--timeout","180","--expect-license-lock","--window",timeout=800)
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

