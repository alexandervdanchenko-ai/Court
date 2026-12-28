"""Source and generated-config tests. No PyInstaller, Inno or installed app."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
import zipfile

import pytest

from courtmon import build_config as cfg, commercial_install as install, layout
from courtmon import signed_updates as signed
from tools.packaging import synthetic_transition as t, generate_build_config as gen
from test_commercial_package import make
from test_commercial_install import ok, setup_fixture


@pytest.mark.parametrize("bad", [True, 1.0, 0, -1, 65532])
def test_numbers(bad):
    with pytest.raises(ValueError):
        t.plan(bad)


def test_cli_read_only_and_fixed_pins(monkeypatch):
    seen = []
    monkeypatch.setattr(t.builder, "preflight", lambda *a: (seen.append((a[2], a[-1])), {}))
    monkeypatch.setattr(t, "_compile", lambda *a: pytest.fail("unexpected compile"))
    args = "--base a --candidate b --base-inventory x --candidate-inventory y".split()
    args += "--build-root out --vcvars64 v --iscc i --first-build 65531".split()
    assert t.main(args) == 0
    assert seen == [t.BASE, t.CANDIDATE]
    for extra in ("--comp", "--private-key", "--manifest-url"):
        with pytest.raises(SystemExit):
            t.main(args + [extra])


@pytest.mark.parametrize("role", list("ABCDE"))
def test_boundaries(tmp_path, role):
    session = t.SyntheticSigningSession()
    path, _, _ = make(tmp_path, session._update, package_only=True)
    raw, verified = t._envelope(session, role, path, "0.70.0", 42)
    assert verified.build == 42
    stream = None if role in "AB" else t.STREAM
    url = t.LEGACY_MANIFEST_URL if stream is None else t.URL
    up = session.update_public
    with pytest.raises(signed.SignedUpdateError):
        t._verify(role, path, raw, session.license_public, 42)
    with pytest.raises(signed.SignedUpdateError):
        signed.verify_manifest(raw, up, url.replace("updates.", "other."), 0, expected_stream=stream)
    with pytest.raises(signed.SignedUpdateError):
        signed.verify_manifest(raw, up, url, 0, datetime.now(timezone.utc) + timedelta(days=2),
                               expected_stream=stream)
    with pytest.raises(signed.SignedUpdateError):
        signed.verify_manifest(raw, up, t.URL.replace("development", "beta"), 0,
                               expected_stream=t.STREAM[:3] + ("beta",))
    with pytest.raises(signed.SignedUpdateError):
        t._verify("C" if stream is None else "B", path, raw, up, 42)
    with pytest.raises(ValueError):
        t._verify(role, path, raw, up, 43)
    with path.open("ab") as file:
        file.write(b"changed")
    with pytest.raises(t.archives.PackageError):
        t._verify(role, path, raw, up, 42)


@pytest.mark.parametrize("role", ["B", "D"])
def test_bad_inner_digest(tmp_path, role):
    session = t.SyntheticSigningSession()
    path, _, _ = make(tmp_path, session._update, variant="bad_hash")
    with pytest.raises(t.archives.PackageError):
        t._envelope(session, role, path, "0.70.0", 42)


def test_b_frozen_pin_is_independent_of_envelope():
    session = t.SyntheticSigningSession()
    lp, up = session.license_public, session.update_public
    text = gen.render(lp, t.builder.SERVER, 42, True, up, t.URL, update_expected_stream=t.STREAM)
    def check(source):
        t.builder.verify_constants(compile(source, "_build.py", "exec"), lp, up, 42,
                                   expected_stream=t.STREAM, manifest_url=t.URL)
    check(text)
    for wrong in (text.replace("development", "beta"), text.replace(t.URL, t.LEGACY_MANIFEST_URL),
                  text.replace("UPDATE_EXPECTED_STREAM", "OTHER"), text.replace("42", "43")):
        with pytest.raises(ValueError):
            check(wrong)


def test_protected_history_and_recovery(tmp_path, monkeypatch):
    session = t.SyntheticSigningSession()
    monkeypatch.setattr(cfg, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(cfg, "UPDATE_PUBLIC_KEY_PEM", session.update_public)
    monkeypatch.setattr(cfg, "UPDATE_MANIFEST_URL", t.LEGACY_MANIFEST_URL)
    monkeypatch.setattr(cfg, "UPDATE_EXPECTED_STREAM", None)
    root, a, staging = setup_fixture(tmp_path, session._update, monkeypatch)
    raw, _ = t._envelope(session, "A", staging / "package.zip", "0.70.0", 41)
    (staging / "manifest.json").write_bytes(raw)
    assert install.seed_initial(root, a, 41) == a

    def stage(role, build):
        path, _, vid = make(tmp_path, session._update, build=build)
        raw, _ = t._envelope(session, role, path, "0.70.0", build)
        target = signed.staging_dir() / (vid + ".zip")
        shutil.copyfile(path, target)
        signed._sidecar(target).write_bytes(raw)
        return target, vid

    bridge, b = stage("B", 42)
    assert install.activate(bridge, root, a, 41, [ok]) == b
    monkeypatch.setattr(cfg, "UPDATE_MANIFEST_URL", t.URL)
    monkeypatch.setattr(cfg, "UPDATE_EXPECTED_STREAM", t.STREAM)
    assert install.verify_active_history(root) == b
    with pytest.raises(signed.SignedUpdateError):
        signed.verify_fresh_manifest(signed._sidecar(bridge).read_bytes(), 0)
    update, c = stage("C", 43)
    assert install.activate(update, root, b, 42, [ok]) == c
    assert install.rollback(root, [ok]) == (c, b)
    assert install.verify_active_history(root) == b
    with pytest.raises(install.InstallError):
        install.activate(update, root, b, 42, [ok])
    recovery, e = stage("E", 45)
    assert install.activate(recovery, root, b, 42, [ok]) == e
    assert install.verify_active_history(root) == e


def test_source_chain(tmp_path, monkeypatch):
    # Never substitute the candidate for the original verifier.
    base = os.environ.get("COURTMON_TEST_EXACT_BASE")
    if not base:
        pytest.skip("Set COURTMON_TEST_EXACT_BASE to an exact b65217 export")
    candidate = Path(__file__).resolve().parents[1]
    old = {
        "courtmon/__init__.py": "42048855b815483cd3d8889733a4cc30162d33b0",
        "courtmon/commercial_package.py": "52474f9e6acba09d1db44cfc132477aad21e56b9",
        "courtmon/signed_updates.py": "effef2ea36c652af1c406aec0a65403af12d78f5",
        "courtmon/build_config.py": "3d104650e23ca4d796a9316c283dae5430fd6a8d",
        "courtmon/layout.py": "ef4d1654866f24cbd88dce07620969c05a764647",
        "tools/packaging/generate_build_config.py": "270d608a095d74fa93b10b184e881f3f0e0d2100",
        "courtmon/commercial_install.py": "d42af35f08dd2189146de6f92c5e909382bc791f",
        "courtmon/product_scope.py": "272f32633bfd09334963aa7c19768a8979537439",
    }
    setups, configs = [], {}
    def payload(root, out, commit, tree, vcvars, build, pin, session, url, flags):
        role = out.name
        assert (commit, pin) == (t.BASE if role == "A" else t.CANDIDATE)
        assert bool(flags) == (role != "A")
        runtime = out / "runtime"
        runtime.mkdir(parents=True)
        lp, up = runtime / "synthetic-license-public.pem", runtime / "synthetic-update-public.pem"
        lp.write_bytes(session.license_public)
        up.write_bytes(session.update_public)
        source = out / "source"
        (source / "courtmon").mkdir(parents=True)
        for name, sha in old.items():
            data = (root / name).read_bytes()
            if role == "A":
                data = t.builder.normalized_blob(data, sha)
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        if role != "A":
            shutil.copyfile(root / "courtmon/paths.py", source / "courtmon/paths.py")
        def run(args):
            subprocess.run(args, cwd=source, check=True, timeout=30)
        run([t.sys.executable, "-B", str(source / "tools/packaging/generate_build_config.py"),
             "--commercial", "--server", t.builder.SERVER, "--build", str(build),
             "--public-key", str(lp), "--update-public-key", str(up), "--update-manifest", url,
             "--output", str(source / "courtmon/_build.py"), *flags])
        configs[role] = (source / "courtmon/_build.py").read_text(encoding="utf-8")
        folder = source / "dist/package"
        folder.mkdir(parents=True)
        path, _, vid = make(folder, session._update, build=build)
        package = path.rename(folder / "CourtMonitor-win64.zip")
        exe = out / layout.exe_name(vid)
        with zipfile.ZipFile(package) as archive:
            exe.write_bytes(archive.read(vid + "/" + exe.name))
            archive.extractall(folder)  # Only the fixture created by make() above.
        return run, "0.70.0", vid, 5, exe, package, folder / "synthetic-manifest.json"

    def frozen(role, exe, session, build):
        t.builder.verify_constants(compile(configs[role], "_build.py", "exec"),
                                   session.license_public, session.update_public, build,
                                   expected_stream=None if role == "A" else t.STREAM,
                                   manifest_url=t.LEGACY_MANIFEST_URL if role == "A" else t.URL)

    def setup(run, source, *args):
        setups.append(source.parent.name)
        path = source / "fake-setup"
        path.write_bytes(b"fixture")
        return path, False

    monkeypatch.setattr(t.builder, "_compile_payload", payload)
    monkeypatch.setattr(t.builder, "_compile_setup", setup)
    monkeypatch.setattr(t, "_frozen", frozen)
    args = SimpleNamespace(build_root=tmp_path / "out", vcvars64=None, iscc=None)
    t._compile(args, t.plan(41), {t.BASE: (Path(base), {}),
                                  t.CANDIDATE: (candidate, {})})
    report = json.loads((args.build_root / "transition.json").read_bytes())
    assert setups == ["A", "D"]
    assert report["native_install_acceptance"] is False
    assert [r["envelope"]["format"] for r in report["builds"].values()] == [
        signed.PACKAGE_ONLY_FORMAT] * 2 + [signed.STREAM_FORMAT] * 3
    for role, profile in (("A", "upgrade"), ("B", "upgrade"), ("C", "upgrade"),
                          ("B", "recover"), ("E", "upgrade"), ("D", "clean")):
        home = tmp_path / ("clean" if profile == "clean" else "upgrade")
        env = dict(os.environ, LOCALAPPDATA=str(home))
        env.pop("PYTHONOPTIMIZE", None)
        subprocess.run([t.sys.executable, "-B", "-c", _SOURCE_INSTALL, role, profile],
                       env=env, cwd=args.build_root / role / "source", timeout=30, check=True)


_SOURCE_INSTALL = """
import os, shutil, sys
from pathlib import Path
from courtmon import layout, product_scope as scope, commercial_install as install
from courtmon import signed_updates as signed

role, mode = sys.argv[1:]
root = scope.local_root()
os.environ.pop(scope.home_env(), None)
def vid(letter):
    return layout.vid_for("0.70.0", 41 + "ABCDE".index(letter))
def folder(letter):
    return Path.cwd().parents[1] / letter / "source/dist/package"
def stage(letter):
    target = signed.staging_dir() / (vid(letter) + ".zip")
    shutil.copyfile(folder(letter) / "CourtMonitor-win64.zip", target)
    shutil.copyfile(folder(letter) / "synthetic-manifest.json", signed._sidecar(target))
    return target
if role in "AD":
    if role == "D":
        from courtmon import paths
        paths.documents_dir = lambda: root.parent / "documents"
    source = folder(role)
    staging = root / install.HISTORY / (".setup-" + vid(role))
    staging.mkdir(parents=True)
    shutil.copytree(source / vid(role), root / layout.VERSIONS / vid(role))
    shutil.copyfile(source / vid(role) / layout.LAUNCHER_IN_VERSION, root / layout.LAUNCHER_NAME)
    shutil.copyfile(source / "CourtMonitor-win64.zip", staging / "package.zip")
    shutil.copyfile(source / "synthetic-manifest.json", staging / "manifest.json")
    assert install.seed_initial(root, vid(role), 41 if role == "A" else 44) == vid(role)
assert install.verify_active_history(root) == vid(role)
checks = [lambda *_: None]
if role == "A":
    assert install.activate(stage("B"), root, vid("A"), 41, checks) == vid("B")
if role == "B":
    next_role = "E" if mode == "recover" else "C"
    assert install.activate(stage(next_role), root, vid("B"), 42, checks) == vid(next_role)
if role == "C":
    assert install.rollback(root, checks) == (vid("C"), vid("B"))
"""


@pytest.mark.parametrize("package_only", [False, True])
def test_legacy_orchestration(tmp_path, monkeypatch, package_only):
    calls = []
    def payload(root, out, commit, tree, vcvars, build, pin, session, url, flags):
        assert url == t.LEGACY_MANIFEST_URL and not flags
        (out / "runtime").mkdir()
        path, _, vid = make(out, session._update)
        exe = out / layout.exe_name(vid)
        with zipfile.ZipFile(path) as archive:
            exe.write_bytes(archive.read(vid + "/" + exe.name))
        return calls.append, "0.70.0", vid, 5, exe, path, out / "legacy.json"

    def setup(run, source, *args):
        path = tmp_path / "fake-setup"
        path.write_bytes(b"fixture")
        return path, False

    monkeypatch.setattr(t.builder, "_compile_payload", payload)
    monkeypatch.setattr(t.builder, "_compile_setup", setup)
    report = t.builder.compile_only(None, tmp_path, t.BASE[0], {}, {}, None, None, 42,
                                    t.BASE[1], package_only=package_only)
    assert len(calls) == 1 and calls[0][-1] == str(int(package_only))
    raw = (tmp_path / "legacy.json").read_bytes()
    expected = signed.PACKAGE_ONLY_FORMAT if package_only else signed.FORMAT
    assert report["manifest_format"] == json.loads(raw)["payload"]["format"] == expected
    assert report["setup_sha256"] == t.builder.sha_file(tmp_path / "fake-setup")
