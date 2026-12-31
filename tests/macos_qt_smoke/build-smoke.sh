#!/bin/bash
# Invoke ONLY as an isolated shell from a reviewed GitHub-hosted workflow:
# /usr/bin/env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin RUNNER_ENVIRONMENT=github-hosted \
#   RUNNER_TEMP="$RUNNER_TEMP" RUNNER_TOOL_CACHE="$RUNNER_TOOL_CACHE" \
#   CM_APPROVED_PYTHON="$CM_APPROVED_PYTHON" /bin/bash --noprofile --norc tests/macos_qt_smoke/build-smoke.sh
# CM_APPROVED_PYTHON must be the python-path output of the pinned official setup-python action.
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
[[ "${RUNNER_ENVIRONMENT:-}" == github-hosted && "$(/usr/bin/uname -s)" == Darwin && "$(/usr/bin/uname -m)" == arm64 ]]
[[ "${RUNNER_TEMP:-}" == /* && -d "$RUNNER_TEMP" && ! -L "$RUNNER_TEMP" ]]
[[ "${RUNNER_TOOL_CACHE:-}" == /* && -d "$RUNNER_TOOL_CACHE" && ! -L "$RUNNER_TOOL_CACHE" ]]
case "${CM_APPROVED_PYTHON:-}" in
  "$RUNNER_TOOL_CACHE"/Python/3.12.3/arm64/bin/python|"$RUNNER_TOOL_CACHE"/Python/3.12.3/arm64/bin/python3|"$RUNNER_TOOL_CACHE"/Python/3.12.3/arm64/bin/python3.12) ;;
  *) echo "HOLD: approved interpreter path unavailable"; exit 2 ;;
esac
[[ -x "$CM_APPROVED_PYTHON" ]]
base="$(cd "$(/usr/bin/dirname "$0")" && pwd -P)"
scratch="$(/usr/bin/mktemp -d "$RUNNER_TEMP/cm-qt-packaging-XXXXXX")"
trap '/bin/rm -rf -- "$scratch"' EXIT
/bin/mkdir -m 700 "$scratch/home" "$scratch/tmp" "$scratch/synthetic-markers" "$scratch/cache" "$scratch/wheels" "$scratch/work"
/bin/cp "$base/qt_packaging_smoke.py" "$base/requirements-macos-smoke.txt" "$scratch/"
# Every Python process and its descendants start from this exact allowlist.
# No GitHub token, server credential, inherited Python/pip config, HOME or PATH.
clean() {
  /usr/bin/env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin HOME="$scratch/home" TMPDIR="$scratch/tmp" \
    LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8 PIP_CONFIG_FILE=/dev/null PYINSTALLER_CONFIG_DIR="$scratch/cache" "$@"
}
(
  cd "$scratch"
  approved_root="$RUNNER_TOOL_CACHE/Python/3.12.3/arm64"
  clean "$CM_APPROVED_PYTHON" -I -B - "$approved_root" "$CM_APPROVED_PYTHON" <<'PY'
import pathlib, platform, sys
root=pathlib.Path(sys.argv[1])
approved=pathlib.Path(sys.argv[2])
framework=pathlib.Path("/Library/Frameworks/Python.framework/Versions/3.12")
assert sys.version_info[:3] == (3,12,3) and sys.platform=="darwin" and platform.machine()=="arm64", "exact CPython ARM64 required"
assert root.is_dir() and not root.is_symlink() and root.resolve(strict=True)==root, "toolcache root invalid"
assert framework.is_dir() and framework.resolve(strict=True)==framework, "official framework root invalid"
# Official actions/python-versions 3.12.3 macOS pkg installer creates these
# explicit toolcache links into the same fixed framework. The runner log
# confirmed this installer, not an arbitrary external interpreter.
for name in ("bin","include","share","lib"):
    link=root/name
    assert link.is_symlink() and link.readlink()==framework/name, "official toolcache link mismatch"
    assert link.resolve(strict=True)==framework/name and (framework/name).is_dir(), "framework link target mismatch"
expected=(framework/"bin/python3.12").resolve(strict=True)
assert expected.is_file() and expected.is_relative_to(framework), "official executable target mismatch"
assert approved.resolve(strict=True)==expected, "setup-python output does not resolve to official interpreter"
assert pathlib.Path(sys.executable).resolve(strict=True)==expected, "running interpreter identity mismatch"
base=pathlib.Path(sys.base_prefix).resolve(strict=True)
assert base in (framework,root) and pathlib.Path(sys.prefix).resolve(strict=True)==base, "base prefix not official"
assert pathlib.Path(sys.base_exec_prefix).resolve(strict=True)==base, "base exec prefix mismatch"
print("APPROVED_PYTHON_FRAMEWORK_LINKS_VERIFIED")
PY
  clean "$CM_APPROVED_PYTHON" -I -B -m venv --symlinks "$scratch/venv"
  py="$scratch/venv/bin/python"
  clean "$py" -I -B - "$approved_root" "$CM_APPROVED_PYTHON" "$scratch/venv" <<'PY'
import pathlib, platform, sys
root=pathlib.Path(sys.argv[1])
framework=pathlib.Path("/Library/Frameworks/Python.framework/Versions/3.12")
approved=pathlib.Path(sys.argv[2]).resolve(strict=True)
venv=pathlib.Path(sys.argv[3]).resolve(strict=True)
assert sys.version_info[:3] == (3,12,3) and sys.platform=="darwin" and platform.machine()=="arm64", "exact venv CPython ARM64 required"
assert root.resolve(strict=True)==root and framework.resolve(strict=True)==framework, "canonical toolcache/framework required"
for name in ("bin","include","share","lib"):
    link=root/name
    assert link.is_symlink() and link.readlink()==framework/name and link.resolve(strict=True)==framework/name, "official link changed"
expected=(framework/"bin/python3.12").resolve(strict=True)
assert expected.is_relative_to(framework) and approved==expected, "approved interpreter changed"
assert pathlib.Path(sys.prefix).resolve(strict=True)==venv, "venv prefix mismatch"
assert pathlib.Path(sys.exec_prefix).resolve(strict=True)==venv, "venv exec prefix mismatch"
base=pathlib.Path(sys.base_prefix).resolve(strict=True)
assert base!=venv and base in (framework,root), "venv base prefix not official"
assert pathlib.Path(sys.base_exec_prefix).resolve(strict=True)==base, "venv base exec prefix mismatch"
assert pathlib.Path(sys.executable).resolve(strict=True)==expected, "venv executable identity mismatch"
assert pathlib.Path(sys._base_executable).resolve(strict=True)==expected, "venv base executable identity mismatch"
print("VENV_BASE_FRAMEWORK_INTERPRETER_VERIFIED")
PY
  clean "$py" -I -B -m pip --isolated --disable-pip-version-check download --index-url https://pypi.org/simple \
    --only-binary=:all: --require-hashes --dest "$scratch/wheels" -r requirements-macos-smoke.txt
  clean "$py" -I -B - "$scratch/wheels" <<'PY'
import hashlib, pathlib, sys
root=pathlib.Path(sys.argv[1])
pins={
"PySide6_Essentials-6.8.1-cp39-abi3-macosx_12_0_universal2.whl":"bd05155245e3cd1572e68d72772e78fadfd713575bbfdd2c5e060d5278e390e9",
"shiboken6-6.8.1-cp39-abi3-macosx_12_0_universal2.whl":"9a2f51d1ddd3b6d193a0f0fdc09f8d41f2092bc664723c9b9efc1056660d0608",
"pyinstaller-6.11.1-py3-none-macosx_10_13_universal2.whl":"44e36172de326af6d4e7663b12f71dbd34e2e3e02233e181e457394423daaf03",
"altgraph-0.17.4-py2.py3-none-any.whl":"642743b4750de17e655e6711601b077bc6598dbfa3ba5fa2b2a35ce12b508dff",
"macholib-1.16.3-py2.py3-none-any.whl":"0e315d7583d38b8c77e815b1ecbdbf504a8258d8b3e17b61165c6feb60d18f2c",
"packaging-24.2-py3-none-any.whl":"09abb1bccd265c01f4a3aa3f7a7db064b36514d2cba19a2f694fe6150451a759",
"setuptools-75.6.0-py3-none-any.whl":"ce74b49e8f7110f9bf04883b730f4765b774ef3ef28f722cce7c273d253aaf7d",
"pyinstaller_hooks_contrib-2024.11-py3-none-any.whl":"2781d121a1ee961152ba7287a262c65a1078da30c9ef7621cb8c819326884fd5",
}
assert {p.name for p in root.iterdir()} == set(pins)
for name,expected in pins.items():
    path=root/name
    assert path.is_file() and not path.is_symlink()
    with path.open("rb") as f:
        assert hashlib.file_digest(f,"sha256").hexdigest()==expected
print("WHEEL_ARCHIVES_PINNED_8_OF_8")
PY
  clean "$py" -I -B -m pip --isolated --disable-pip-version-check install --no-index --find-links "$scratch/wheels" \
    --only-binary=:all: --require-hashes -r requirements-macos-smoke.txt
  clean "$py" -I -B -m pip check
  clean "$py" -I -B -m PyInstaller --clean --noconfirm --onedir --windowed --name QtPackagingSmoke \
    --target-architecture arm64 --osx-bundle-identifier org.synthetic.qtpackagingsmoke --hidden-import=__future__ \
    --distpath "$scratch/dist" --workpath "$scratch/work" --specpath "$scratch" qt_packaging_smoke.py
  bundle="$scratch/dist/QtPackagingSmoke.app"
  exe="$bundle/Contents/MacOS/QtPackagingSmoke"
  clean "$py" -I -B - "$bundle" "$scratch" <<'PY'
import pathlib, stat, sys
bundle=pathlib.Path(sys.argv[1]); scratch=pathlib.Path(sys.argv[2]).resolve(strict=True)
dist=scratch/"dist"; expected=dist/"QtPackagingSmoke.app"
assert bundle.absolute()==expected
for path in (dist,expected,expected/"Contents",expected/"Contents/MacOS",
             expected/"Contents/Resources",expected/"Contents/Frameworks"):
    info=path.lstat()
    assert stat.S_ISDIR(info.st_mode) and not path.is_symlink()
    assert path.resolve(strict=True)==path and path.is_relative_to(scratch)
for path in (expected/"Contents/Info.plist",expected/"Contents/MacOS/QtPackagingSmoke"):
    info=path.lstat()
    assert stat.S_ISREG(info.st_mode) and not path.is_symlink() and info.st_nlink==1
    assert path.resolve(strict=True)==path and path.is_relative_to(expected)
assert (expected/"Contents/MacOS/QtPackagingSmoke").stat().st_mode & stat.S_IXUSR
print("BUNDLE_ROOT_AND_EXECUTABLE_CONTAINED")
PY
  [[ "$(clean /usr/bin/lipo -archs "$exe")" == arm64 ]]
  clean /usr/bin/codesign --verify --deep --strict "$bundle" # ad-hoc integrity only, NOT Developer ID
  clean "$py" -I -B - "$bundle" "$scratch" <<'PY'
import hashlib, json, os, pathlib, plistlib, re, subprocess, sys
bundle = pathlib.Path(sys.argv[1]); scratch = pathlib.Path(sys.argv[2]).resolve(strict=True)
assert bundle == scratch/"dist"/"QtPackagingSmoke.app" and bundle.resolve(strict=True)==bundle
assert bundle.is_dir() and not bundle.is_symlink()
for path in (bundle/"Contents",bundle/"Contents/MacOS",bundle/"Contents/Resources",bundle/"Contents/Frameworks"):
    assert path.is_dir() and not path.is_symlink() and path.resolve(strict=True)==path
for path in (bundle/"Contents/Info.plist",bundle/"Contents/MacOS/QtPackagingSmoke"):
    assert path.is_file() and not path.is_symlink() and path.resolve(strict=True)==path
with (bundle / "Contents/Info.plist").open("rb") as f:
    info = plistlib.load(f)
assert info["CFBundleIdentifier"] == "org.synthetic.qtpackagingsmoke"
assert info["CFBundleExecutable"] == "QtPackagingSmoke"
# PyInstaller bundles use internal framework symlinks; none may escape.
for p in bundle.rglob("*"):
    if p.is_symlink():
        target = p.resolve(strict=True)
        assert target.is_relative_to(bundle.resolve(strict=True))
exe = bundle / "Contents/MacOS/QtPackagingSmoke"
phase_names=("environment","qt_imported","application_created","widget_shown","timer_fired",
             "predicate_failed","evidence_written")
diagnostics = (
    (b"no module named", "python_module_missing"),
    (b"modulenotfounderror", "python_module_missing"),
    (b"importerror", "python_import_error"),
    (b"library not loaded", "dyld_library_missing"),
    (b"symbol not found", "dyld_symbol_missing"),
    (b"incompatible architecture", "dyld_arch_mismatch"),
    (b"code signature", "codesign_runtime_error"),
    (b"could not find the qt platform plugin", "qt_platform_plugin_missing"),
    (b"could not load the qt platform plugin", "qt_platform_plugin_load_failed"),
    (b"no qt platform plugin could be initialized", "qt_platform_init_failed"),
    (b"traceback (most recent call last)", "python_exception"),
    (b"failed to execute script", "bootloader_script_failed"),
    (b"failed to start embedded python", "bootloader_python_failed"),
    (b"qt.qpa.plugin", "qt_platform_message"),
)
def signal_label(code):
    # Numeric process status, not any captured text.
    if code is None:
        return "timeout"
    if code<0:
        return "signal_"+str(-code)
    if code<=255:
        return "exit_"+str(code)
    return "unexpected_status"
def inspect_phase(mode, label):
    path=scratch/"synthetic-markers"/(mode+"."+label+".stage")
    if path.is_symlink() or not path.is_file():
        return False
    if path.stat().st_size != 2:
        return False
    return path.read_bytes()==b"1\n"
# Names observed in the exact synthetic source or reviewed public
# PyInstaller v6.11.1 bootstrap/runtime hooks and their documented Qt binding.
# Unknown identifiers remain SHA256 only; raw exception text is never emitted.
known_missing_modules={
    b"__future__",b"json",b"os",b"pathlib",b"platform",b"sys",b"inspect",b"io",b"atexit",
    b"importlib",b"importlib._bootstrap",b"encodings",b"warnings",
    b"tokenize",b"_frozen_importlib",b"_thread",b"_imp",
    b"pyimod01_archive",b"pyimod02_importers",b"pyimod03_ctypes",b"pyimod04_pywin32",
    b"pyiboot01_bootstrap",b"_pyi_rth_utils",b"_pyi_rth_utils.qt",
    b"PySide6",b"PySide6.QtCore",b"PySide6.QtGui",b"PySide6.QtWidgets",b"PySide6.QtNetwork",
    b"PySide6.QtDBus",b"shiboken6",
}
def missing_module_labels(raw):
    # Only a quoted ASCII Python module identifier from a known exception
    # header. No arbitrary strings, paths, full lines or traceback details.
    pattern=rb"(?m)^[ \t]*(?:ModuleNotFoundError|ImportError):[ \t]*No module named[ \t]+(['\"])([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*){0,7})\1"
    result=[]
    for match in re.finditer(pattern,raw[:65536]):
        name=match.group(2)
        if len(name)>128:
            continue
        label=("known:"+name.decode("ascii") if name in known_missing_modules
               else "unknown_sha256:"+hashlib.sha256(name).hexdigest())
        if label not in result:
            result.append(label)
        if len(result)==4:
            break
    return ",".join(result) or "unparsed_or_absent"
def summarize(mode, code, stderr, marker):
    raw=(stderr or b"")[:65536]
    bounded=raw.lower()
    categories=sorted({label for pattern,label in diagnostics if pattern in bounded})
    phases=[label for label in phase_names if inspect_phase(mode,label)]
    marker_state="symlink" if marker.is_symlink() else "regular" if marker.is_file() else "absent"
    print("SYNTHETIC_LAUNCH_DIAGNOSTIC mode="+mode+" status="+signal_label(code)+
          " phases="+(",".join(phases) or "none")+" marker="+marker_state+
          " stderr_class="+(",".join(categories) or "none")+
          " missing_module="+missing_module_labels(raw))
for plugin in ("libqoffscreen.dylib","libqcocoa.dylib"):
    p=bundle/"Contents/Frameworks/PySide6/Qt/plugins/platforms"/plugin
    present=p.is_file() and p.resolve(strict=True).is_relative_to(bundle)
    print("SYNTHETIC_EXPECTED_PLUGIN "+plugin+" present="+str(present).lower())
for mode in ("offscreen", "cocoa"):
    env = {"PATH":"/usr/bin:/bin:/usr/sbin:/sbin","HOME":str(scratch/"home"),
           "TMPDIR":str(scratch/"tmp"),"LANG":"en_US.UTF-8","LC_ALL":"en_US.UTF-8",
           "QT_QPA_PLATFORM":mode,"CM_SMOKE_DIR":str(scratch/"synthetic-markers")}
    marker = scratch/"synthetic-markers"/(mode+".json")
    try:
        proc = subprocess.run([str(exe)],cwd=scratch,env=env,capture_output=True,timeout=20)
    except subprocess.TimeoutExpired as ex:
        summarize(mode,None,ex.stderr,marker)
        raise SystemExit("HOLD: Qt "+mode+" timed out") from None
    summarize(mode,proc.returncode,proc.stderr,marker)
    if proc.returncode != 0 or not marker.is_file() or marker.is_symlink():
        raise SystemExit("HOLD: Qt "+mode+" launch evidence unavailable")
    if marker.stat().st_size>1024:
        raise SystemExit("HOLD: Qt "+mode+" oversized evidence")
    try:
        evidence = json.loads(marker.read_text())
    except (OSError,ValueError):
        raise SystemExit("HOLD: Qt "+mode+" malformed evidence") from None
    assert evidence == {"frozen":True,"architecture":"arm64","qt":"6.8.1",
                        "platform":mode,"window_visible":True}
    print("SYNTHETIC_ARM64_QT_PACKAGING_PASS "+mode)
print("SYNTHETIC_ONLY: NOT COURTMONITOR RELEASE")
PY
)
