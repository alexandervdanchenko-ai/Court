"""Пакет версии для новой раскладки (контракт docs/perf/wave-3-contracts.md, разделы 1 и 3).

Из папки сборки PyInstaller --onedir (dist/onedir/CourtMonitor-<vid>) и собранного запускателя делает:
  - папку версии <out>/<vid>/ : CourtMonitor-<vid>.exe, _internal/, launcher/CourtMonitor.exe, manifest.json;
  - архив <out>/CourtMonitor-win64.zip с этой папкой (обновление новой схемы, courtmon/updater.py).
Папку версии затем берёт установщик (installer/CourtMonitor.iss, /DMyAppVid и /DMyAppVersionDir).

    python tools/packaging/make_package.py --onedir dist/onedir/CourtMonitor-0.69.0-b412 \
        --launcher dist/launcher/CourtMonitor.exe --version 0.69.0 --build 412 --out dist/package
"""
import argparse
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from courtmon import layout, personal_test_scope  # noqa: E402


def build(onedir, launcher, version, build_no, out):
    if personal_test_scope.enabled():
        raise SystemExit("Персональная тестовая сборка ещё не допущена; выпуск пакета запрещён.")
    vid = layout.vid_for(version, build_no)
    onedir, out = Path(onedir), Path(out)
    exe = layout.exe_name(vid)
    if not (onedir / exe).is_file():
        raise SystemExit(f"в {onedir} нет {exe}")
    vdir = out / vid
    if vdir.exists():
        shutil.rmtree(vdir)
    shutil.copytree(onedir, vdir)
    if launcher:
        (vdir / "launcher").mkdir(exist_ok=True)
        shutil.copyfile(launcher, vdir / "launcher" / layout.LAUNCHER_NAME)
    from courtmon import db as dbmod      # версия схемы базы этой сборки (W3-A3: проверка до переключения версии)
    m = layout.make_manifest(vdir, version, build_no, exe, db_schema=dbmod.SCHEMA_VERSION,
                             db_min_reader=dbmod.SCHEMA_MIN_READER)
    bad = layout.verify(vdir)
    if bad:
        raise SystemExit("манифест не сходится: " + "; ".join(bad[:5]))
    z = out / "CourtMonitor-win64.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p in sorted(vdir.rglob("*")):
            if p.is_file():
                zf.write(p, f"{vid}/{p.relative_to(vdir).as_posix()}")
    size = sum(v[0] for v in m["files"].values())
    print(f"vid={vid} files={len(m['files'])} size={size / 1048576:.1f} MB zip={z.stat().st_size / 1048576:.1f} MB")
    return vid, vdir, z


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--onedir", required=True)
    ap.add_argument("--launcher", default="")
    ap.add_argument("--version", required=True)
    ap.add_argument("--build", type=int, required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    build(a.onedir, a.launcher, a.version, a.build, a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
