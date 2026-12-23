"""Disposable Windows Actions runner or explicitly marked isolated VM only."""
import argparse
import json
import ntpath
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


TEST_REF="refs/heads/test/audit-commercial-windows-v4"
VM_MARKER="COURTMON DISPOSABLE WINDOWS VM"


def require_runner_context(vm_marker, *, platform=None, environ=None):
    """Return local-VM status. No fake GitHub environment accepted as VM opt-in."""
    platform=os.name if platform is None else platform
    environ=os.environ if environ is None else environ
    if platform!="nt":
        raise RuntimeError("Requires disposable Windows")
    if environ.get("GITHUB_ACTIONS")=="true":
        if vm_marker is not None or environ.get("GITHUB_REF")!=TEST_REF:
            raise RuntimeError("Only exact test-only disposable Windows Actions runner")
        return False
    if (vm_marker is None
            or vm_marker.read_text(encoding="utf-8").strip()!=VM_MARKER):
        raise RuntimeError("Requires explicit disposable Windows VM marker")
    return True


def verify_public_metadata(license_path,update_path,config):
    """Exportable metadata must be exactly the canonical public key bytes, no appended data."""
    from tools.packaging.generate_build_config import validate_public_key
    lic=license_path.read_bytes()
    upd=update_path.read_bytes()
    if (lic!=config.SERVER_PUBLIC_KEY_PEM or upd!=config.UPDATE_PUBLIC_KEY_PEM
            or lic!=validate_public_key(lic,commercial=True)
            or upd!=validate_public_key(upd,commercial=True) or lic==upd):
        raise RuntimeError("Public verification metadata mismatch")


def require_clean_profile(local,documents,environ):
    candidates=(local/"CourtMonitor",local/"CourtMonitor-commercial",
                documents/"Мониторинг дел",documents/"Мониторинг дел (CourtMonitor Commercial)")
    if any(os.path.lexists(path) for path in candidates):
        raise RuntimeError("Disposable runner must have no personal or commercial installation or data")
    if any(environ.get(name) for name in ("COURTMON_HOME","COURTMON_COMMERCIAL_HOME")):
        raise RuntimeError("Inherited CourtMonitor home overrides are not allowed")


APP_NAME="CourtMonitor — коммерческая версия"
APP_USER_MODEL_ID="Danchenko.CourtMonitor.Commercial"
COMMERCIAL_APP_ID_TOKEN="COURTMONCOMM01"


_INSTALL_IDENTITY_PS=r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$root = $env:CM_COMMERCIAL_ROOT.TrimEnd('\') + '\'
$w = New-Object -ComObject WScript.Shell
$sh = New-Object -ComObject Shell.Application
$programs = [string]$w.SpecialFolders.Item('Programs')
if (-not $programs) { throw 'User Programs folder unavailable' }
$expected = Join-Path $programs ($env:CM_COMMERCIAL_NAME + '.lnk')
$links = @(
    if (Test-Path -LiteralPath $programs -PathType Container) {
    Get-ChildItem -LiteralPath $programs -Filter '*.lnk' -File -Recurse | ForEach-Object {
        $lnk = $w.CreateShortcut($_.FullName)
        if ($_.FullName -eq $expected -or ($lnk.TargetPath -and $lnk.TargetPath.StartsWith($root, [StringComparison]::OrdinalIgnoreCase))) {
            $folder = $sh.NameSpace($_.DirectoryName)
            $item = $folder.ParseName($_.Name)
            [ordered]@{path=$_.FullName; target=[string]$lnk.TargetPath; arguments=[string]$lnk.Arguments;
                       app_id=[string]$item.ExtendedProperty('System.AppUserModel.ID')}
        }
    }
    }
)
$registrations = @(
    foreach ($base in @('HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall',
                         'HKCU:\Software\Wow6432Node\Microsoft\Windows\CurrentVersion\Uninstall')) {
        if (Test-Path $base) {
            Get-ChildItem $base | ForEach-Object {
                $v = Get-ItemProperty -LiteralPath $_.PSPath
                if ($v.DisplayName -eq $env:CM_COMMERCIAL_NAME -or $_.PSChildName -like '*COURTMONCOMM01*') {
                    [ordered]@{key=$_.PSChildName; name=[string]$v.DisplayName;
                               location=[string]$v.InstallLocation; uninstall=[string]$v.UninstallString}
                }
            }
        }
    }
)
[ordered]@{expected=$expected; links=$links; registrations=$registrations} | ConvertTo-Json -Depth 5 -Compress
"""


def read_install_identity(root):
    """Read actual per-user Start-menu links and uninstall registration without changing them."""
    env=dict(os.environ,CM_COMMERCIAL_ROOT=str(root),CM_COMMERCIAL_NAME=APP_NAME)
    result=subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",_INSTALL_IDENTITY_PS],
                          env=env,capture_output=True,encoding="utf-8",timeout=60,check=True)
    return json.loads(result.stdout)


def _windows_path(value):
    return ntpath.normcase(ntpath.normpath(str(value)))


def validate_install_identity(state,root,*,uninstalled=False):
    """Return stable identity for equality across setup, update and rollback."""
    links,rows=state["links"],state["registrations"]
    if uninstalled:
        if links or rows:
            raise RuntimeError("Commercial shortcut or registration remains after uninstall")
        return None
    if len(links)!=1 or len(rows)!=1:
        raise RuntimeError("Expected exactly one commercial Start-menu shortcut and uninstall registration")
    link,row=links[0],rows[0]
    target=_windows_path(ntpath.join(str(root),"CourtMonitor.exe"))
    if (_windows_path(link["path"])!=_windows_path(state["expected"])
            or _windows_path(link["target"])!=target
            or link["arguments"] or link["app_id"]!=APP_USER_MODEL_ID):
        raise RuntimeError("Commercial Start-menu shortcut must use the fixed launcher and AppUserModelID")
    if (COMMERCIAL_APP_ID_TOKEN not in row["key"].upper() or not row["key"].lower().endswith("_is1")
            or row["name"]!=APP_NAME or _windows_path(row["location"])!=_windows_path(root)
            or _windows_path(row["uninstall"].strip('"'))!=_windows_path(ntpath.join(str(root),"unins000.exe"))):
        raise RuntimeError("Commercial uninstall registration is not the fixed app identity")
    return (_windows_path(link["path"]),target,link["app_id"],row["key"].lower(),
            _windows_path(row["location"]),_windows_path(row["uninstall"].strip('"')))


def verify_commercial_icon(version_directory):
    # The PE icon is selected at build time; Qt also requires the exact ICO
    # as a runtime data file in the PyInstaller version's signed file tree.
    expected=(ROOT/"assets/app_commercial.ico").read_bytes()
    actual=version_directory/"_internal"/"assets"/"app_commercial.ico"
    if not actual.is_file() or actual.read_bytes()!=expected:
        raise RuntimeError("Installed runtime commercial ICO is missing or differs from the approved asset")


def main(argv=None):
    if not __debug__:
        raise RuntimeError("Smoke assertions must be enabled")
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("vid")
    ap.add_argument("--next-vid")
    ap.add_argument("--vm-marker",type=Path)
    args=ap.parse_args(argv)
    local_vm=require_runner_context(args.vm_marker)
    # Actions supplies NEXT_VID from the exact workflow; local VM must be explicit.
    next_vid=args.next_vid if local_vm else os.environ.get("NEXT_VID")
    if (local_vm and not args.next_vid) or (not local_vm and args.next_vid is not None):
        raise RuntimeError("Local VM requires --next-vid; Actions uses NEXT_VID")
    vid=args.vid
    if not layout.valid_vid(vid) or not layout.valid_vid(next_vid) or vid==next_vid:
        raise RuntimeError("Invalid distinct test version IDs")
    from courtmon import build_config
    if not (build_config.COMMERCIAL_BUILD is True
            and build_config.DEFAULT_SERVER == "https://license.example.invalid"
            and build_config.UPDATE_MANIFEST_URL == "https://updates.example.invalid/latest.json"
            and not build_config.PERSONAL_MOBILE_EXPERIMENT):
        raise RuntimeError("Synthetic commercial keys and fixed test-only endpoints required")
    verify_public_metadata(ROOT/"synthetic-public.pem",ROOT/"synthetic-update-public.pem",build_config)
    local = Path(os.environ["LOCALAPPDATA"])
    personal = local / "CourtMonitor"
    commercial = local / "CourtMonitor-commercial"
    from courtmon.paths import documents_dir
    docs=documents_dir()
    require_clean_profile(local,docs,os.environ)
    stable_docs=docs/"Мониторинг дел"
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
    # No stale commercial shortcut or registration, even if installation files are absent.
    validate_install_identity(read_install_identity(commercial),commercial,uninstalled=True)
    run(setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART")
    install_identity=validate_install_identity(read_install_identity(commercial),commercial)
    assert (commercial / "current").read_text().strip() == pointer
    verify_installed(commercial / "versions" / vid, verified)
    verify_commercial_icon(commercial / "versions" / vid)
    assert sentinel.read_text() == "unchanged"
    assert not os.path.lexists(stable_docs), "Test installer created stable data directory"
    assert (commercial / "CourtMonitor.exe").read_bytes() == (ROOT / "dist/launcher/CourtMonitor.exe").read_bytes()
    run(sys.executable, ROOT / "tools/packaging/commercial_ci_smoke.py", commercial / "CourtMonitor.exe", "--timeout", "180", "--expect-license-lock", "--window", timeout=800)
    assert commercial_install.verify_active_history(commercial)==vid
    # Short lock-only process probe; never present it as active monitoring or 24h acceptance.
    probe_args=[]
    if local_vm:
        # The probe itself forbids an existing personal directory. Remove only
        # our known sentinel and empty directory; never delete a real profile.
        if list(personal.iterdir())!=[sentinel] or sentinel.read_text()!="unchanged":
            raise RuntimeError("Unexpected content in synthetic personal directory")
        sentinel.unlink()
        personal.rmdir()
        probe_args=["--vm-marker",args.vm_marker.resolve()]
    run(sys.executable, ROOT/"tools/packaging/locked_resource_probe.py",commercial/"CourtMonitor.exe",
        "--out",ROOT/"locked-resource.json","--idle-seconds","10",*probe_args,timeout=800)
    if local_vm:
        personal.mkdir()
        sentinel.write_text("unchanged", encoding="utf-8")
    # Actual second PyInstaller package: real signed activation, local test DB backup and rollback.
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
        verify_commercial_icon(commercial / "versions" / next_vid)
        assert validate_install_identity(read_install_identity(commercial),commercial)==install_identity
        run(sys.executable, ROOT/"tools/packaging/commercial_ci_smoke.py",commercial/"CourtMonitor.exe","--timeout","180","--expect-license-lock","--window",timeout=800)
        maintenance.require(db_path(), token)
        assert commercial_install.rollback(commercial,checks,expected=(next_vid,vid))==(next_vid,vid)
        assert commercial_install.verify_active_history(commercial)==vid
        assert layout.read_pointer(commercial)==vid
        verify_commercial_icon(commercial / "versions" / vid)
        assert validate_install_identity(read_install_identity(commercial),commercial)==install_identity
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
    assert not os.path.lexists(stable_docs), "Commercial smoke affected stable data directory"
    assert not (commercial / "current").exists()
    validate_install_identity(read_install_identity(commercial),commercial,uninstalled=True)
    print("Commercial signed package, fixed Start-menu identity / MCP lock / rollback / isolated uninstall OK")

if __name__ == "__main__":
    main()

