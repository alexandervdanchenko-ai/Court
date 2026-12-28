"""Offline-only reproducible commercial Windows package builder.

Default is read-only preflight; --compile creates a NEW separate build root.
No installation, launcher execution, server deployment or production keys.
"""
from __future__ import annotations

import argparse
import dis
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import struct
import subprocess
import sys
import types
import zipfile

SERVER = "https://license.example.invalid"
MANIFEST_URL = "https://updates.example.invalid/latest.json"
COMMIT = re.compile(r"[0-9a-f]{40}\Z")
DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.I)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def git_blob(data):
    return hashlib.sha1(("blob " + str(len(data)) + "\0").encode() + data).hexdigest()


def safe_name(name):
    if (not isinstance(name, str) or not name or "\\" in name or ":" in name or
            name.startswith("/") or "\0" in name or any(c in name for c in '*?"<>|') or len(name) > 1024):
        raise ValueError("Invalid archive path")
    parts = name.split("/")
    if any(not p or p in (".", "..") or p.endswith((" ", ".")) or
           DEVICE.match(p) or any(ord(c) < 32 for c in p) for p in parts):
        raise ValueError("Invalid Windows archive path")
    return PurePosixPath(*parts)


def normalized_blob(data, expected):
    if git_blob(data) == expected:
        return data
    lf = data.replace(b"\r\n", b"\n")
    if git_blob(lf) == expected:
        return lf
    raise ValueError("Source blob mismatch")


def parse_tree(raw):
    """Parse only ordinary tracked Git blobs, rejecting ambiguous Windows names."""
    result, seen, inventory_entries = {}, set(), []
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        meta, name = entry.split(b"\t", 1)
        mode, kind, sha, size = meta.decode("ascii").split()
        path = safe_name(name.decode("utf-8", "strict")).as_posix()
        if (mode not in {"100644", "100755"} or kind != "blob" or
                not COMMIT.fullmatch(sha) or not size.isdecimal() or path.casefold() in seen):
            raise ValueError("Non-ordinary or ambiguous source blob")
        seen.add(path.casefold())
        result[path] = (sha, int(size))
        inventory_entries.append((path, mode, sha, int(size)))
    if not result:
        raise ValueError("Empty tracked source tree")
    git_tree_sha(inventory_entries)
    return result

MAX_INVENTORY_BYTES = 16 * 1024 * 1024


def git_tree_sha(entries):
    """Reconstruct exact Git root tree object, including modes and byte sort."""
    trie = {}
    seen = set()
    for path, mode, sha, size in entries:
        name = safe_name(path).as_posix()
        if (not isinstance(mode, str) or mode not in {"100644", "100755"} or
                not isinstance(sha, str) or not COMMIT.fullmatch(sha) or type(size) is not int or size < 0 or name in seen):
            raise ValueError("Invalid/duplicate inventory entry")
        seen.add(name)
        node = trie
        parts = name.split("/")
        for pos, part in enumerate(parts):
            folded = part.casefold()
            last = pos == len(parts) - 1
            if folded in node:
                old_name, value = node[folded]
                if old_name != part or last or not isinstance(value, dict):
                    raise ValueError("Windows path collision or file/directory conflict")
                node = value
            elif last:
                node[folded] = (part, (mode, sha))
            else:
                child = {}
                node[folded] = (part, child)
                node = child
    if not trie:
        raise ValueError("Empty inventory")
    def digest(node):
        encoded = []
        for name, value in node.values():
            directory = isinstance(value, dict)
            mode, sha = ("40000", digest(value)) if directory else value
            n = name.encode("utf-8", "strict")
            encoded.append((n + (b"/" if directory else b""),
                            mode.encode("ascii") + b" " + n + b"\0" + bytes.fromhex(sha)))
        body = b"".join(v for _, v in sorted(encoded, key=lambda a: a[0]))
        return hashlib.sha1(("tree " + str(len(body)) + "\0").encode() + body).hexdigest()
    return digest(trie)


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate inventory JSON field")
        result[key] = value
    return result


def read_inventory(path, expected_commit, expected_tree):
    """Trust commit/tree association only from independently verified GitHub metadata."""
    path = Path(path)
    if not (COMMIT.fullmatch(expected_commit) and COMMIT.fullmatch(expected_tree)):
        raise ValueError("Exact trusted commit and root tree IDs required")
    assert_no_reparse(path)
    if not path.is_file() or path.stat().st_size > MAX_INVENTORY_BYTES:
        raise ValueError("Invalid inventory file")
    obj = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_pairs)
    if (not isinstance(obj, dict) or set(obj) != {"commit", "tree", "files"} or
            obj["commit"] != expected_commit or obj["tree"] != expected_tree or
            not isinstance(obj["files"], list)):
        raise ValueError("Inventory association mismatch")
    entries = []
    for row in obj["files"]:
        if not isinstance(row, dict) or set(row) != {"path", "mode", "sha", "size"}:
            raise ValueError("Invalid inventory record")
        entries.append((row["path"], row["mode"], row["sha"], row["size"]))
    if git_tree_sha(entries) != expected_tree:
        raise ValueError("Inventory does not reconstruct trusted Git root tree")
    return {path: (sha, size) for path, _, sha, size in entries}


def strict_source_inventory(root, tree):
    """No extra files OR directories, reparse points, or missing blobs in export."""
    expected_dirs = {str(parent) for name in tree
                     for parent in PurePosixPath(name).parents if str(parent) != "."}
    observed = set()
    assert_no_reparse(root)
    def walk_error(ex):
        raise ex
    for folder, dirs, files in os.walk(root, topdown=True, followlinks=False, onerror=walk_error):
        for d in dirs:
            p = Path(folder) / d
            assert_no_reparse(p)
            rel = p.relative_to(root).as_posix()
            if rel not in expected_dirs or not p.is_dir():
                raise ValueError("Unexpected export directory")
        for f in files:
            p = Path(folder) / f
            assert_no_reparse(p)
            rel = p.relative_to(root).as_posix()
            if rel not in tree or rel in observed or not p.is_file():
                raise ValueError("Unexpected export file")
            observed.add(rel)
    if observed != set(tree):
        raise ValueError("Incomplete export inventory")
    checked_source(root, tree)


def copy_verified_export(root, destination, tree):
    """Recheck entire source before copying; normalize only exact Git blob bytes."""
    strict_source_inventory(root, tree)
    if destination.exists():
        raise ValueError("Snapshot destination exists")
    assert_no_reparse(destination.parent)
    destination.mkdir()
    for name, (sha, size) in tree.items():
        p = root.joinpath(*safe_name(name).parts)
        assert_no_reparse(p)
        if not p.is_file():
            raise ValueError("Missing export blob")
        data = normalized_blob(p.read_bytes(), sha)
        if len(data) != size:
            raise ValueError("Export blob size mismatch")
        q = destination.joinpath(*safe_name(name).parts)
        q.parent.mkdir(parents=True, exist_ok=True)
        with q.open("xb") as f:
            f.write(data)
    # Detect a newly inserted/removed/mutated source path during copy.
    strict_source_inventory(root, tree)
    return len(tree)


def _reparse(path):
    if path.is_symlink():
        return True
    flags = getattr(path.stat(follow_symlinks=False), "st_file_attributes", 0)
    return bool(flags & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def assert_no_reparse(path):
    """Reject any existing reparse component, not only the leaf."""
    path = Path(path).absolute()
    for item in (path, *path.parents):
        if item.exists() or item.is_symlink():
            if _reparse(item):
                raise ValueError("Reparse path refused")


def git_command(root, *args):
    # Scoped ownership exception for the explicitly selected source checkout only;
    # no global git config, hooks, external diff, fetch, or checkout mutation.
    return ["git", "--no-optional-locks", "-c", "safe.directory=" + root.as_posix(),
            "-c", "core.fsmonitor=false", "-C", str(root), *args]


def tracked_tree(root, expected_commit):
    if not COMMIT.fullmatch(expected_commit):
        raise ValueError("Expected exact lowercase 40-hex commit")
    head = subprocess.check_output(git_command(root, "rev-parse", "HEAD")).decode().strip()
    if head != expected_commit:
        raise ValueError("Source HEAD mismatch")
    state = subprocess.check_output(git_command(root, "status", "--porcelain", "--untracked-files=no"))
    if state:
        raise ValueError("Tracked source checkout is not clean")
    raw = subprocess.check_output(git_command(root, "ls-tree", "-r", "-l", "-z", expected_commit))
    return parse_tree(raw)


def checked_source(root, tree):
    for name, (sha, size) in tree.items():
        p = root.joinpath(*safe_name(name).parts)
        assert_no_reparse(p)
        if not p.is_file():
            raise ValueError("Missing source blob: " + name)
        try:
            data = normalized_blob(p.read_bytes(), sha)
            if len(data) != size:
                raise ValueError("Source blob size mismatch")
        except ValueError as ex:
            raise ValueError("Source SHA mismatch: " + name) from ex


def export_snapshot(archive_path, destination, tree):
    """Extract Git archive only after validating exact inventory and hashes."""
    destination = Path(destination)
    if destination.exists():
        raise ValueError("Snapshot destination exists")
    assert_no_reparse(destination.parent)
    destination.mkdir()
    with zipfile.ZipFile(archive_path) as z:
        seen = set()
        for item in z.infolist():
            name = safe_name(item.filename.rstrip("/") if item.is_dir() else item.filename).as_posix()
            if item.is_dir():
                if not any(n.startswith(name + "/") for n in tree):
                    raise ValueError("Unexpected archive directory")
                continue
            if name not in tree or name in seen:
                raise ValueError("Unexpected or duplicate archive file")
            expected, size = tree[name]
            if item.file_size > size + size // 2 + 4096:
                raise ValueError("Archive size exceeds tracked blob")
            mode = (item.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                raise ValueError("Archive symlink forbidden")
            data = normalized_blob(z.read(item), expected)
            if len(data) != size:
                raise ValueError("Tracked blob size mismatch")
            output = destination.joinpath(*safe_name(name).parts)
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("xb") as f:
                f.write(data)
            seen.add(name)
        if seen != set(tree):
            raise ValueError("Incomplete tracked archive")
    return len(seen)


def isolated_env(runtime, base_env=None):
    """Only for compiler subprocesses; never change real user settings."""
    env = dict(os.environ if base_env is None else base_env)
    for k in ("PYTHONPATH", "PYTHONHOME"):
        env.pop(k, None)
    for key in ("TEMP", "TMP", "HOME", "APPDATA", "LOCALAPPDATA", "USERPROFILE",
                "PYINSTALLER_CONFIG_DIR", "COURTMON_HOME"):
        d = runtime / key
        d.mkdir(exist_ok=True)
        env[key] = str(d)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1",
               PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1",
               QT_QPA_PLATFORM="offscreen")
    return env


def verify_constants(code, license_public, update_public, build_number, *,
                     expected_stream=None, manifest_url=MANIFEST_URL):
    if not isinstance(code, types.CodeType):
        raise ValueError("Missing compiled configuration")
    assignments = {}
    pending = None
    loaded = False
    # The generated file is only literal assignments (and docstring).
    # Decode safe bytecode, never execute embedded code or import the EXE.
    for instruction in dis.get_instructions(code):
        op = instruction.opname
        if op in ("RESUME", "NOP", "CACHE"):
            continue
        if op == "LOAD_CONST":
            if loaded:
                raise ValueError("Unexpected frozen configuration bytecode")
            pending, loaded = instruction.argval, True
        elif op == "STORE_NAME":
            if not loaded or instruction.argval in assignments:
                raise ValueError("Unexpected frozen configuration assignment")
            assignments[instruction.argval] = pending
            pending, loaded = None, False
        elif op == "RETURN_CONST":
            if loaded or instruction.argval is not None:
                raise ValueError("Unexpected frozen configuration return")
        elif op == "RETURN_VALUE":
            if not loaded or pending is not None:
                raise ValueError("Unexpected frozen configuration return")
            pending, loaded = None, False
        else:
            raise ValueError("Unexpected frozen configuration instruction")
    expected = {"SERVER_PUBLIC_KEY_PEM": license_public, "UPDATE_PUBLIC_KEY_PEM": update_public,
                "DEFAULT_SERVER": SERVER, "UPDATE_MANIFEST_URL": manifest_url,
                "COMMERCIAL_BUILD": True, "PERSONAL_MOBILE_EXPERIMENT": False, "BUILD": build_number}
    if expected_stream is not None:
        expected["UPDATE_EXPECTED_STREAM"] = expected_stream
    if (loaded or license_public == update_public or
            set(assignments) - set(expected) - {"__doc__"} or
            any(assignments.get(k) != v or type(assignments.get(k)) is not type(v)
                for k, v in expected.items()) or
            any(isinstance(v, bytes) and b"PRIVATE KEY-----" in v for v in code.co_consts)):
        raise ValueError("Frozen build configuration mismatch")


def verify_client_artifact_names(names):
    """Reject server/lab material even when the bytes are compressed in PYZ."""
    for name in names:
        if not isinstance(name, str) or not name:
            raise ValueError("Invalid client artifact inventory")
        n = name.replace("\\", "/").casefold()
        parts = n.strip("/").split("/")
        # Whole directory names, not arbitrary name substrings from vendor modules.
        if ("admincenter" in parts or
                any(tuple(parts[i:i+2]) in (("server", "admincenter"), ("server", "tests"), ("server", "keys"))
                    for i in range(len(parts)-1)) or
                any(p == "admincenter" or p.startswith(("admincenter.", "server.admincenter.",
                                                         "server.tests.", "server.keys."))
                    or p in ("server.admincenter", "server.tests", "server.keys") for p in parts) or
                parts[-1] in ("phone_lab", "phone_lab.py", "phone_lab.pyc", "tests.phone_lab",
                              "mobile_status", "test_phone_lab", "test_phone_lab.py", "test_phone_lab.pyc",
                              "tests.test_phone_lab", "test_mobile_status.py", "test_mobile_status.pyc",
                              "tests.test_mobile_status", "test_mobile_reader_authority_boundary.py",
                              "test_mobile_reader_authority_boundary.pyc", "tests.test_mobile_reader_authority_boundary",
                              "mobile_authority_wire_boundary.json") or
                any(marker in n for marker in ("private.pem", "dev_ed25519", "/server/keys/",
                                               "synthetic-update-private", "synthetic-license-private",
                                               "/build-runtime/")) or n.endswith(".env")):
            raise ValueError("Server, lab or private material in client artifact")


def verify_client_pyz(archive):
    # Actual PyInstaller 6.11.1 CArchive entries carry their typecode in the
    # final TOC position. Do not select merely by a filename extension.
    verify_client_artifact_names(archive.toc)
    pyz_names = [name for name, entry in archive.toc.items() if entry[-1] == "z"]
    if len(pyz_names) != 1 or not pyz_names[0].lower().endswith(".pyz"):
        raise ValueError("Unexpected client PYZ inventory")
    pyz = archive.open_embedded_archive(pyz_names[0])
    verify_client_artifact_names(pyz.toc)
    if "courtmon._build" not in pyz.toc:
        raise ValueError("Missing compiled client configuration")
    return pyz


def verify_compiled_archive(exe, package, envelope, license_public, update_public, build_number, *, package_only=False):
    """Run in FRESH Python after generated config exists. Never execute EXE."""
    from PyInstaller.archive.readers import CArchiveReader
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from courtmon import build_config as cfg, signed_updates as signed
    from courtmon.commercial_package import verify_archive
    lp, up = Path(license_public).read_bytes(), Path(update_public).read_bytes()
    if not (cfg.COMMERCIAL_BUILD and cfg.DEFAULT_SERVER == SERVER and
            cfg.UPDATE_MANIFEST_URL == MANIFEST_URL and not cfg.PERSONAL_MOBILE_EXPERIMENT and
            cfg.SERVER_PUBLIC_KEY_PEM == lp and cfg.UPDATE_PUBLIC_KEY_PEM == up):
        raise ValueError("Generated fresh-process configuration mismatch")
    archive = CArchiveReader(str(exe))
    co = verify_client_pyz(archive).extract("courtmon._build")
    verify_constants(co, lp, up, build_number)
    raw = Path(envelope).read_bytes()
    payload = signed.verify_manifest(raw, up, MANIFEST_URL, 0)
    if type(package_only) is not bool:
        raise ValueError("Invalid expected synthetic manifest mode")
    expected = signed.PACKAGE_ONLY_FORMAT if package_only else signed.FORMAT
    if payload["format"] != expected or payload["build"] != build_number:
        raise ValueError("Wrong synthetic signed manifest format/build")
    independent = Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    for key, url in ((independent, MANIFEST_URL), (up, "https://other.invalid/latest.json")):
        try:
            signed.verify_manifest(raw, key, url, 0)
        except signed.SignedUpdateError:
            continue
        raise ValueError("Synthetic package crossed trust boundary")
    verified = verify_archive(package, raw, 0)
    if package_only:
        verify_built_exe(exe, verified.manifest)
    with zipfile.ZipFile(package) as z:
        verify_client_artifact_names(z.namelist())
    print("Frozen public config, synthetic signature and archive verified")


def check_dependencies(root):
    if os.name != "nt" or sys.version_info[:2] != (3, 12) or struct.calcsize("P") != 8:
        raise ValueError("Windows x64 Python 3.12 required")
    matched = {}
    for line in (root / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, version = line.split("==")
        name = name.split("[")[0]
        if importlib.metadata.version(name) != version:
            raise ValueError("Pinned dependency mismatch: " + name)
        matched[name] = version
    if importlib.metadata.version("PyInstaller") != "6.11.1":
        raise ValueError("Pinned PyInstaller 6.11.1 required")
    # Read known vendor files, do not download or alter any installed library.
    from tools.packaging.check_secrets import ARTIFACT_VENDOR_RULES
    from importlib.util import find_spec
    qt = Path(find_spec("PySide6").origin).parent
    for name, (_, expected) in ARTIFACT_VENDOR_RULES.items():
        path = qt / name.split("/PySide6/", 1)[1]
        if sha_file(path) != expected:
            raise ValueError("Vendor DLL SHA mismatch: " + name)
    subprocess.run([sys.executable, "-B", "-m", "pip", "check"],
                   env={**os.environ, "PIP_NO_INDEX": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1"},
                   check=True, timeout=60)
    return matched


def sha_file(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_built_exe(exe, manifest):
    """Match the locally inspected EXE to its signed ZIP member, not a loose asset."""
    path = Path(exe)
    assert_no_reparse(path)
    name = manifest["exe"]
    if path.name != name or not path.is_file() or path.is_symlink():
        raise ValueError("Compiled EXE does not match signed package member")
    size, digest = manifest["files"][name]
    if path.stat().st_size != size or sha_file(path) != digest:
        raise ValueError("Compiled EXE bytes differ from signed package member")


def sign_manifest_args(key, license_public, exe, package, version, build, envelope, *, package_only=False):
    """Build only the offline signer command; never publish an EXE or ZIP."""
    if type(package_only) is not bool:
        raise ValueError("Invalid synthetic manifest mode")
    args = ["tools/packaging/sign_update_manifest.py", "--private-key", str(key),
            "--license-public-key", str(license_public), "--manifest-url", MANIFEST_URL,
            "--package", str(package), "--package-url", "https://updates.example.invalid/app.zip",
            "--version", version, "--build", str(build), "--output", str(envelope),
            "--notes", "Synthetic offline build; not production"]
    if package_only:
        args.append("--package-only")
    else:
        args.extend(["--exe", str(exe), "--exe-url", "https://updates.example.invalid/app.exe"])
    return args


def pyinstaller_args(vid):
    return ["-B", "-m", "PyInstaller", "--noconfirm", "--noupx", "--onedir", "--windowed",
            "--distpath", "dist/onedir", "--workpath", "build/onedir",
            "--collect-data", "docx", "--collect-all", "tzdata",
            "--collect-data", "grpc_tools", "--collect-binaries", "grpc_tools",
            "--hidden-import", "grpc_tools.protoc", "--icon", "assets/app_commercial.ico",
            "--add-data", "assets/app_commercial.ico;assets", "--version-file", "version_info.txt",
            "--add-data", "assets/fonts;assets/fonts", "--add-data", "courtmon/desk_fonts;courtmon/desk_fonts",
             "--add-data", "courtmon/inbox_rules.json;courtmon",
            "--add-data", "courtmon/help_ru.html;courtmon",
            "--add-data", "tools/iphone;tools/iphone", "--hidden-import", "PySide6.QtSvg",
            "--name", "CourtMonitor-" + vid, "main.py"]


def inno_args(iscc, version, vid, commit):
    return [str(iscc), "/Qp", "/DCommercialBuild=1", "/DMyAppVersion=" + version,
            "/DMyAppVid=" + vid, "/DMyAppVersionDir=..\\dist\\package\\" + vid,
            "/DMyTrustedPackage=..\\dist\\package\\CourtMonitor-win64.zip",
            "/DMyTrustedManifest=..\\dist\\package\\synthetic-manifest.json",
            "/FCourtMonitorCommercialSetup-synthetic-" + commit[:8],
            "installer\\CourtMonitor.iss"]


def check_paths(root, destination, vcvars, iscc):
    paths = [root, destination, destination.parent, vcvars, iscc]
    if not all(p.is_absolute() for p in paths):
        raise ValueError("Absolute source/build/tool paths required")
    for p in paths:
        assert_no_reparse(p)
    if (not root.is_dir() or not destination.parent.is_dir() or destination.exists() or
            destination.resolve().is_relative_to(root.resolve()) or
            root.resolve().is_relative_to(destination.resolve())):
        raise ValueError("New separate build root required")
    if (not str(destination).isascii() or not str(vcvars).isascii() or
            any(c.isspace() or c in '&|<>^%!"' for c in str(destination)) or
            any(c in '\r\n&|<>^%!"' for c in str(vcvars))):
        raise ValueError("Use simple ASCII build and compiler paths")
    if not vcvars.is_file() or vcvars.name.lower() != "vcvars64.bat":
        raise ValueError("Visual Studio vcvars64.bat required")
    if not iscc.is_file() or iscc.name.lower() != "iscc.exe":
        raise ValueError("Inno ISCC.exe required")


def preflight(root, destination, expected_commit, vcvars, iscc, inventory=None, expected_tree=None):
    check_paths(root, destination, vcvars, iscc)
    if bool(inventory) != bool(expected_tree):
        raise ValueError("Export needs both --inventory and trusted --expected-tree")
    if inventory:
        if (not inventory.is_absolute() or inventory.resolve().is_relative_to(root.resolve()) or
                inventory.resolve().is_relative_to(destination.resolve())):
            raise ValueError("Inventory must be outside source/build root")
        tree = read_inventory(inventory, expected_commit, expected_tree)
        strict_source_inventory(root, tree)
    else:
        tree = tracked_tree(root, expected_commit)
        checked_source(root, tree)
    dependencies = check_dependencies(root)
    from tools.packaging.check_secrets import check
    if check(root, [root.joinpath(*safe_name(n).parts) for n in tree], True):
        raise ValueError("Source secret scan blocked")
    print("Read-only preflight passed:", expected_commit, len(tree), "tracked blobs")
    return tree, dependencies


def compile_only(root, destination, commit, tree, dependencies, vcvars, iscc, build_number,
                 expected_tree=None, *, package_only=False, signing_session=None):
    from tools.packaging.synthetic_pair_build import SyntheticSigningSession
    if type(package_only) is not bool:
        raise ValueError("Invalid synthetic manifest mode")
    if type(build_number) is not int or not 1 <= build_number <= 65535:
        raise ValueError("Windows synthetic build number must be 1..65535")
    if signing_session is None:
        signing_session = SyntheticSigningSession()
    elif type(signing_session) is not SyntheticSigningSession:
        raise ValueError("Invalid synthetic signing session")
    run, version, vid, count, exe, package, envelope = _compile_payload(
        root, destination, commit, tree, vcvars, build_number, expected_tree, signing_session,
        MANIFEST_URL, ())
    source, runtime = destination / "source", destination / "runtime"
    lp, up = runtime / "synthetic-license-public.pem", runtime / "synthetic-update-public.pem"
    argv_py = [sys.executable, "-B"]
    signing_session.sign_manifest(package, exe, version, build_number, envelope,
                                  package_only=package_only)
    # Fresh-process call fixes generated-module cache hazard without bypassing any signature check.
    verify = ("import sys; from tools.packaging.synthetic_commercial_build import verify_compiled_archive;"
              "verify_compiled_archive(*sys.argv[1:6],int(sys.argv[6]),package_only=(sys.argv[7]=='1'))")
    run(argv_py + ["-c", verify, str(exe), str(package), str(envelope), str(lp), str(up),
                   str(build_number), "1" if package_only else "0"])
    setup, has_signature = _compile_setup(run, source, iscc, version, vid, commit)
    report = {"source": commit, "source_tree": expected_tree,
              "source_provenance": "verified exported Git tree" if expected_tree else "Git archive",
              "version": version, "build": build_number,
              "source_blobs": count, "setup_sha256": sha_file(setup), "setup_bytes": setup.stat().st_size,
              "package_sha256": sha_file(package), "manifest_sha256": sha_file(envelope),
              "manifest_format": "courtmon-update/2" if package_only else "courtmon-update/1",
              "dependency_versions": dependencies, "authenticode_directory_present": has_signature,
              "synthetic_only": True, "installed_or_launched": False,
              "native_install_acceptance": False}
    (runtime / "build-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))
    return report


def _compile_payload(root, destination, commit, tree, vcvars, build_number, expected_tree,
                     signing_session, manifest_url, config_args):
    destination.mkdir()
    runtime = destination / "runtime"
    runtime.mkdir()
    source = destination / "source"
    env = isolated_env(runtime)
    if expected_tree:
        count = copy_verified_export(root, source, tree)
    else:
        archive_path = runtime / "source.zip"
        subprocess.run(git_command(root, "archive", "--format=zip", "--output=" + str(archive_path), commit),
                       env=env, check=True, timeout=180)
        count = export_snapshot(archive_path, source, tree)
    argv_py = [sys.executable, "-B"]
    def run(args, cwd=source, timeout=900, log=None):
        if log is None:
            subprocess.run(args, cwd=cwd, env=env, check=True, timeout=timeout)
            return
        with (runtime / log).open("xb") as f:
            p = subprocess.run(args, cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT, timeout=timeout)
        if p.returncode:
            raise RuntimeError("Compiler step failed; see local log: " + log)

    lp = runtime / "synthetic-license-public.pem"
    up = runtime / "synthetic-update-public.pem"
    lp.write_bytes(signing_session.license_public)
    up.write_bytes(signing_session.update_public)
    # Never import from the generated build-source directory in this coordinator:
    # each generated-config consumer starts in a fresh interpreter.
    run(argv_py + ["tools/packaging/generate_build_config.py", "--commercial",
                   "--public-key", str(lp), "--server", SERVER, "--build", str(build_number),
                   "--update-public-key", str(up), "--update-manifest", manifest_url, *config_args])
    # Explicit file inventory after generation; no git checkout required in export.
    scan = ("from pathlib import Path; from tools.packaging.check_secrets import check; "
            "r=Path.cwd(); p=[x for x in r.rglob('*') if x.is_file()]; "
            "raise SystemExit(bool(check(r,p,True)))")
    run(argv_py + ["-c", scan])
    run(argv_py + ["-m", "courtmon.author", str(build_number)])
    version = subprocess.check_output(argv_py + ["-c", "import courtmon; print(courtmon.__version__)"],
                                      cwd=source, env=env, text=True, timeout=30).strip()
    if not re.fullmatch(r"\d{1,6}\.\d{1,6}\.\d{1,6}", version):
        raise ValueError("Invalid source version")
    vid = version + "-b" + str(build_number)
    launcher = source / "dist" / "launcher"
    launcher.mkdir(parents=True)
    # Tool path passed as an argument via command file; no shell interpolation of user inputs.
    # Windows path chars important to cmd parsing are rejected before creating the command file.
    if any(c in str(vcvars) for c in '\r\n&|<>^%!'):
        raise ValueError("Unsupported compiler path characters")
    batch = runtime / "compile-launcher.cmd"
    batch.write_text(
        '@echo off\r\ncall "' + str(vcvars) + '" >nul || exit /b 1\r\n'
        r'rc /nologo /d CM_COMMERCIAL /fo ..\dist\launcher\launcher.res launcher.rc || exit /b 1' + '\r\n'
        r'cl /nologo /O1 /GS- /W4 /WX /DCM_COMMERCIAL /Fe:..\dist\launcher\CourtMonitor.exe /Fo:..\dist\launcher\ launcher.c ..\dist\launcher\launcher.res /link /SUBSYSTEM:WINDOWS /ENTRY:entry /NODEFAULTLIB kernel32.lib || exit /b 1' + '\r\n'
        r'dumpbin /dependents ..\dist\launcher\CourtMonitor.exe' + '\r\n', encoding="utf-8", newline="\n")
    run(["cmd.exe", "/d", "/c", str(batch)], cwd=source / "launcher", timeout=180, log="launcher.log")
    dlls = set(x.lower() for x in re.findall(rb"(?im)^\s+([A-Za-z0-9._-]+\.dll)\s*$",
                                             (runtime / "launcher.log").read_bytes()))
    if dlls != {b"kernel32.dll"}:
        raise ValueError("Unexpected launcher DLL dependency")
    run([sys.executable, *pyinstaller_args(vid)], timeout=1800, log="pyinstaller.log")
    app = source / "dist" / "onedir" / ("CourtMonitor-" + vid)
    run(argv_py + ["tools/packaging/check_tzdata.py", str(app)])
    run(argv_py + ["tools/packaging/check_secrets.py", "--artifact", str(app)])
    # Full pinned timezone coverage beyond the historical 3-zone smoke.
    all_zones = (
        "import pathlib,importlib.resources as r,tzdata,sys;"
        "p=r.files('tzdata'); a=pathlib.Path(sys.argv[1])/'_internal'/'tzdata';"
        "z=p.joinpath('zones').read_text().splitlines();"
        "assert tzdata.__version__=='2026.6' and all((a/n).read_bytes()=="
        "p.joinpath(*n.split('/')).read_bytes() for n in ['zones','zoneinfo/tzdata.zi',"
        "*['zoneinfo/'+v for v in z]])"
    )
    run(argv_py + ["-c", all_zones, str(app)])
    run(argv_py + ["tools/packaging/make_package.py", "--onedir", str(app),
                   "--launcher", str(launcher / "CourtMonitor.exe"), "--version", version,
                   "--build", str(build_number), "--out", "dist/package"], log="package.log")
    package = source / "dist" / "package" / "CourtMonitor-win64.zip"
    envelope = package.with_name("synthetic-manifest.json")
    exe = app / ("CourtMonitor-" + vid + ".exe")
    return run, version, vid, count, exe, package, envelope


def _compile_setup(run, source, iscc, version, vid, commit):
    run(inno_args(iscc, version, vid, commit), timeout=1800, log="inno.log")
    setup = source / "installer_out" / ("CourtMonitorCommercialSetup-synthetic-" + commit[:8] + ".exe")
    if not setup.is_file():
        raise ValueError("Setup output missing")
    from tools.packaging.check_secrets import inspect
    if inspect(setup, setup.name, source=False):
        raise ValueError("Setup raw secret scan blocked")
    import pefile
    pe = pefile.PE(str(setup), fast_load=True)
    security = pe.OPTIONAL_HEADER.DATA_DIRECTORY[4]
    has_signature = bool(security.Size)
    pe.close()
    return setup, has_signature


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("source-root", "build-root", "vcvars64", "iscc"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--expected-commit", required=True)
    p.add_argument("--inventory", type=Path, help="External exact export inventory JSON")
    p.add_argument("--expected-tree", help="Independently verified GitHub root tree SHA")
    p.add_argument("--build-number", type=int)
    p.add_argument("--pair-next-build", type=int, help="Explicit second synthetic build with same in-memory key")
    p.add_argument("--compile", action="store_true", help="Compile only; never install/launch")
    p.add_argument("--package-only", action="store_true", help="Use ZIP-only signed manifest v2")
    a = p.parse_args(argv)
    try:
        if a.pair_next_build is not None:
            from tools.packaging.synthetic_pair_build import require_pair_numbers
            if not (a.compile and a.package_only and a.inventory and a.expected_tree):
                raise ValueError("Pair requires explicit compile, ZIP-only, inventory and trusted tree")
            require_pair_numbers(a.build_number, a.pair_next_build)
        tree, dependencies = preflight(a.source_root, a.build_root, a.expected_commit, a.vcvars64, a.iscc,
                                       a.inventory, a.expected_tree)
        if a.compile:
            if a.build_number is None:
                raise ValueError("Explicit synthetic build number required")
            if a.pair_next_build is not None:
                from tools.packaging.synthetic_pair_build import compile_pair
                compile_pair(a.source_root, a.build_root, a.expected_commit, tree, dependencies,
                             a.vcvars64, a.iscc, a.build_number, a.pair_next_build, a.expected_tree)
            else:
                compile_only(a.source_root, a.build_root, a.expected_commit, tree, dependencies,
                             a.vcvars64, a.iscc, a.build_number, a.expected_tree, package_only=a.package_only)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as ex:
        # Fixed source/tool errors only; never dump raw secret matches or keys.
        print("BLOCK:", str(ex), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
