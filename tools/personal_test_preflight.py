"""Read-only preflight for a future PERSONAL test installer.

This is a diagnostic gate, not a build script or an isolation implementation.
The current tree has stable-edition consumers; no result authorizes building
or installing a test executable. No environment changes or user data reads.
Run from an explicit source checkout: python tools/personal_test_preflight.py --source-root .
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import sys

TEST_APP_ID = "{7EC5A194-9AE1-4B5D-B753-AF7C4AAD3939}"
TEST_AUMID = "Danchenko.CourtMonitor.PersonalTest"
TEST_LABEL = "CourtMonitor — персональная тестовая версия"
TEST_NAMESPACE = "CourtMonitor-PersonalTest-v1"
TEST_LAUNCHER = "CourtMonitorPersonalTest.exe"
TEST_DIRECTORY = "CourtMonitor-personal-test"
MAX_SOURCE_BYTES = 2 * 1024 * 1024
_SID = re.compile(r"S-1-[0-9]+(?:-[0-9]+){1,14}", re.ASCII)


@dataclass(frozen=True)
class PersonalTestIdentity:
    """Proposed identity only. Native integration must consume it everywhere."""
    app_id: str
    aumid: str
    start_label: str
    launcher: str
    install_root: PureWindowsPath
    data_root: PureWindowsPath
    browser_profile: PureWindowsPath
    browser_state: PureWindowsPath
    cases_root: PureWindowsPath
    ipc_name: str
    ego_space: str
    # Deliberately never opt in via this preflight.
    auto_update: bool = False
    auto_start: bool = False
    external_sync: bool = False
    external_notifications: bool = False
    mcp_registration: bool = False
    web_server: bool = False
    stable_home_migration: bool = False
    commercial_license_required: bool = False


def proposed_identity(localappdata: str, user_sid: str) -> PersonalTestIdentity:
    """Pure Windows path calculation, without creating directories or IPC."""
    if not isinstance(localappdata, str) or not re.match(r"^[A-Za-z]:[\\/]", localappdata):
        raise ValueError("LOCALAPPDATA must be an absolute local-drive path")
    # Reject UNC/device namespace, traversal, ADS, Win32 normalization ambiguity.
    tail = localappdata[3:].replace("/", "\\")
    parts = tail.split("\\")
    if not tail or any(
        not part or part in (".", "..") or part.endswith((".", " "))
        or any(ord(c) < 32 or c in '<>:"|?*' for c in part)
        or part.split(".")[0].upper() in {
            "CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))
        }
        for part in parts
    ):
        raise ValueError("Invalid local profile path")
    if not isinstance(user_sid, str) or len(user_sid) > 184 or not _SID.fullmatch(user_sid):
        raise ValueError("Expected Windows SID, not a user name")
    base = PureWindowsPath(localappdata)
    root = base / TEST_DIRECTORY
    # Same-user test namespace distinct from stable name. Actual runtime must also
    # check endpoint ownership and deny if occupied, never remove a foreign pipe.
    ipc = TEST_NAMESPACE + "-" + hashlib.sha256(user_sid.encode("ascii")).hexdigest()[:16]
    data = root / "data"
    return PersonalTestIdentity(
        TEST_APP_ID, TEST_AUMID, TEST_LABEL, TEST_LAUNCHER, root / "app", data,
        data / "browser-profile", data / "browser-state", data / "Дела", ipc, TEST_NAMESPACE,
    )


# Known stable-edition evidence, diagnostic only (absence is not proof of isolation).
# Exact fixed application source files only; never scan user profiles/dbs.
_RULES = {
    "installer/CourtMonitor.iss": (
        ("stable-installer-id", "B7E3B2B4-7B4E-4C2E-9E3B-COURTMON54000"),
        ("stable-install-root", "DefaultDirName={localappdata}\\CourtMonitor"),
        ("stable-taskbar-id", '"Danchenko.CourtMonitor"'),
        ("stable-autostart-retarget", "RetargetAutostart"),
        ("installer-external-hooks", "--after-install"),
        ("installer-uninstall-hook", "--before-uninstall"),
    ),
    "main.py": (
        ("stable-main-taskbar-id", 'APP_USER_MODEL_ID = "Danchenko.CourtMonitor"'),
        ("global-claude-retarget", "_cd.retarget()"),
        ("stable-home-migration", "datamove.apply_pending()"),
        ("stable-update-cleanup", "updater.cleanup_old()"),
    ),
    "courtmon/layout.py": (("stable-layout-root", 'return Path(base) / "CourtMonitor"'),),
    "courtmon/datamove.py": (("stable-home-pointer", 'return config_dir() / "home.txt"'),),
    "courtmon/paths.py": (
        ("stable-home-fallback", 'custom_home() or documents_dir()'),
        ("custom-case-path", 'Path(custom) if custom else'),
    ),
    "courtmon/appctl.py": (
        ("stable-ipc", 'PIPE_NAME = f"CourtMonitor-{getpass.getuser()}"'),
        ("broad-process-image-query", "IMAGENAME eq CourtMonitor*"),
    ),
    "courtmon/service.py": (
        ("stable-run-value", 'winreg.SetValueEx(k, "CourtMonitor"'),
        ("stable-run-delete", 'winreg.DeleteValue(k, "CourtMonitor")'),
    ),
    "courtmon/updater.py": (
        ("legacy-process-scan", "CourtMonitor*.exe"),
        ("legacy-update-token", '_migration_package(_setting("gh_token"'),
    ),
    "courtmon/ego.py": (("shared-ego-space", 'SPACE = "CourtMonitor"'),),
    "courtmon/cdp.py": (
        ("shared-cdp-port", "DEFAULT_PORT = 9223"),
        ("shared-browser-state", 'Path(tempfile.gettempdir()) / "CourtMonitor-browser"'),
    ),
    "courtmon/gas.py": (
        ("gas-profile-consumer", "def profile_dir("),
        ("gas-port-consumer", "def port_of("),
    ),
    "courtmon/claude_desktop.py": (("global-mcp-retarget", "def retarget("),),
    "launcher/launcher.c": (("stable-launcher-version-prefix", 'L"CourtMonitor-"'),),
    ".github/workflows/build.yml": (("stable-packaging-output", "--name CourtMonitor main.py"),),
}


@dataclass(frozen=True)
class Finding:
    path: str
    code: str


@dataclass(frozen=True)
class Preflight:
    findings: tuple[Finding, ...]
    build_allowed: bool = False
    status: str = "BLOCKED: personal test edition not integrated or natively verified"


REQUIRED_ACCEPTANCE = (
    "Compile-time personal-test mode; cannot fall back to personal stable or commercial",
    "Separate installer and launcher identity, fixed app/data roots; uninstall preserves data and stable keys",
    "Resolve Windows LocalAppData and SID, verify owner-only root and no reparse/junction/alias escape",
    "No stable home.txt/custom_home/move requests, Documents or OneDrive fallback or old database import",
    "Separate version pointers/manifest, unique Start menu/AUMID, no stable Run or Claude/MCP retarget",
    "Separate IPC endpoint and process ownership checks; never stop/attach stable or user browser",
    "Separate browser profile/state and Ego space; assigned loopback ports; no reuse of stable endpoints",
    "No stable updater/legacy cleanup/auto-update/autorun; separate eventual signed test updater only",
    "External sync, calendar publishing, Telegram, web/tunnel, remote MCP disabled; no inherited credentials",
    "Synthetic empty personal database by default; no commercial license or account gate",
    "Native ordinary-user install/start/close/uninstall/rollback and stable process/settings invariants verified",
)


def _read_known_source(root: Path, relative: str) -> str:
    path = root
    for part in Path(relative).parts:
        path = path / part
        # Reject symlinks before opening a file. On Windows the future native
        # runner must additionally reject junctions and any reparse point.
        if path.is_symlink():
            raise ValueError("source symlink")
    if not path.is_file() or path.stat().st_size > MAX_SOURCE_BYTES:
        raise ValueError("missing or oversized source")
    with path.open("rb") as stream:
        raw = stream.read(MAX_SOURCE_BYTES + 1)
    if len(raw) > MAX_SOURCE_BYTES:
        raise ValueError("oversized source")
    return raw.decode("utf-8-sig")


def inspect_source(root: Path) -> Preflight:
    """Source-only diagnostics. No passing/override state until actual implementation."""
    root = Path(root)
    if not root.is_dir() or root.is_symlink():
        return Preflight((Finding(".", "invalid-source-root"),))
    found = []
    for relative, checks in _RULES.items():
        try:
            content = _read_known_source(root, relative)
        except (OSError, UnicodeError, ValueError):
            found.append(Finding(relative, "source-unavailable-or-unsafe"))
            continue
        for code, marker in checks:
            if marker in content:
                found.append(Finding(relative, code))
    # Even an empty finding list is not proof: this gate has no native evidence.
    found.append(Finding(".", "runtime-integration-and-native-acceptance-required"))
    return Preflight(tuple(found))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", required=True, type=Path)
    args = parser.parse_args(argv)
    result = inspect_source(args.source_root)
    # Only fixed codes/relative source paths and static requirements; no source text,
    # credentials, actual username or actual LOCALAPPDATA path in diagnostics.
    print(json.dumps({
        "build_allowed": result.build_allowed, "status": result.status,
        "proposed": {
            "app_id": TEST_APP_ID, "aumid": TEST_AUMID, "start_label": TEST_LABEL,
            "install_root": "%LOCALAPPDATA%\\CourtMonitor-personal-test\\app",
            "data_root": "%LOCALAPPDATA%\\CourtMonitor-personal-test\\data",
            "launcher": TEST_LAUNCHER, "ipc_prefix": TEST_NAMESPACE, "ego_space": TEST_NAMESPACE,
        },
        "findings": [{"path": item.path, "code": item.code} for item in result.findings],
        "required_acceptance": REQUIRED_ACCEPTANCE,
    }, ensure_ascii=False, indent=2))
    return 2  # No --force or fake enablement.


if __name__ == "__main__":
    sys.exit(main())
