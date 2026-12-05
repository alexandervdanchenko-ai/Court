"""Сборка экспериментальных вариантов CourtMonitor (W3-A1, план оптимизации, раздел 7.1). ЭКСПЕРИМЕНТ.

Параметры PyInstaller - те же, что в .github/workflows/build.yml (шаг «Сборка исполняемого файла»), отличия
варианта перечислены в VARIANTS. Во все варианты добавлен runtime hook rthook_no_preload.py (режим без
принудительной загрузки кода по COURTMON_NO_PRELOAD=1; без переменной сборка ведёт себя как обычная).

    python tools/build-experiments/build.py --out exp [--variants A0,A,B,G,A0pad]

Результат: exp/dist/<вариант>/..., exp/manifest.json (вид сборки, путь, размер, число файлов, время сборки,
смещения модулей в архиве PYZ для проверки подмены)."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import expkit  # noqa: E402

SEP = os.pathsep
LOCAL_RT = r"%LOCALAPPDATA%\CourtMonitor\rt" if os.name == "nt" else "/tmp/cmexp-rt"

VARIANTS = {
    # имя: (вид, доп. аргументы, доп. runtime hooks, запускатель, описание)
    "A0": ("onefile", [], [], False, "один файл, как сейчас: распаковка в %TEMP%, без запускателя"),
    "A": ("onefile", ["--runtime-tmpdir", LOCAL_RT], [], True,
          "один файл, распаковка в локальную папку программы, постоянный запускатель"),
    "B": ("onedir", [], [], True, "папка на версию (--onedir), постоянный запускатель"),
    "G": ("onefile", [], ["rthook_keep_handle.py"], False,
          "один файл, как сейчас; архив модулей читается через постоянный описатель exe"),
    "A0pad": ("onefile", ["--hidden-import", "_w3a1_pad"], [], False,
              "A0 с модулем-заполнителем: новая версия с другим расположением архива (только проверка подмены)"),
}

# модули для сравнения смещений в PYZ (загружаются лениво инструментами проверки подмены)
PROBE_MODULES = ("courtmon.calendar_sync", "courtmon.phonebook", "courtmon.archive_rules", "courtmon.consultant",
                 "openpyxl", "bs4", "courtmon.export")


def base_args():
    """Аргументы build.yml без --onefile и --name (абсолютные пути: --specpath у каждого варианта свой)."""
    a = lambda p: str(ROOT / p)  # noqa: E731
    return ["--noconfirm", "--windowed", "--collect-data", "docx", "--collect-data", "grpc_tools",
            "--collect-binaries", "grpc_tools", "--hidden-import", "grpc_tools.protoc",
            "--icon", a("assets/app.ico"), "--version-file", a("version_info.txt"),
            "--add-data", f"{a('assets/fonts')}{SEP}assets/fonts",
            "--add-data", f"{a('courtmon/inbox_rules.json')}{SEP}courtmon",
            "--add-data", f"{a('tools/iphone')}{SEP}tools/iphone",
            "--hidden-import", "PySide6.QtSvg"]


def write_pad(out):
    """Модуль-заполнитель около 1 МБ несжимаемых данных: имя начинается с «_», поэтому в архиве PYZ он стоит
    перед модулями со строчными буквами и сдвигает их смещения."""
    import hashlib
    pad = Path(out) / "pad"
    pad.mkdir(parents=True, exist_ok=True)
    blob, h = [], b"w3a1"
    for _ in range(16384):
        h = hashlib.sha256(h).digest()
        blob.append(h.hex())
    (pad / "_w3a1_pad.py").write_text('"""W3-A1: заполнитель для проверки подмены exe."""\nDATA = "'
                                      + "".join(blob) + '"\n', encoding="utf-8")
    return pad


def pyz_offsets(exe):
    """Смещения выбранных модулей во встроенном архиве PYZ (абсолютные, от начала файла)."""
    try:
        from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader
    except ImportError:
        return {}
    try:
        car = CArchiveReader(str(exe))
        name = next(n for n, e in car.toc.items() if e[4] == "z")
        entry = car.toc[name]
        pyz_start = car._start_offset + entry[0]
        pyz = ZlibArchiveReader(f"{exe}?{pyz_start}")
        out = {"pyz_start": pyz_start, "pyz_entries": len(pyz.toc)}
        for mname in PROBE_MODULES:
            e = pyz.toc.get(mname)
            if e:
                out[mname] = pyz_start + e[1]
        return out
    except Exception as ex:  # noqa
        return {"error": repr(ex)}


def build(name, out):
    kind, extra, hooks, launcher, desc = VARIANTS[name]
    dist, work, spec = out / "dist" / name, out / "work" / name, out / "spec" / name
    cmd = [sys.executable, "-m", "PyInstaller", *base_args(), "--" + kind, *extra,
           "--runtime-hook", str(HERE / "hooks" / "rthook_no_preload.py"),
           *sum((["--runtime-hook", str(HERE / "hooks" / h)] for h in hooks), []),
           "--distpath", str(dist), "--workpath", str(work), "--specpath", str(spec),
           "--name", "CourtMonitor", str(ROOT / "main.py")]
    if name == "A0pad":
        cmd[3:3] = ["--paths", str(write_pad(out))]
    print(f"== сборка {name}: {' '.join(cmd)}", flush=True)
    t = time.monotonic()
    subprocess.run(cmd, cwd=str(ROOT), check=True)
    sec = round(time.monotonic() - t, 1)
    rel = Path("dist") / name / ("CourtMonitor" + expkit.EXE if kind == "onefile" else "CourtMonitor")
    size, files = expkit.tree_size(out / rel)
    info = {"kind": kind, "dist": str(rel), "launcher": launcher, "hooks": ["rthook_no_preload.py", *hooks],
            "extra_args": extra, "description": desc, "build_sec": sec, "size": size, "files": files}
    if kind == "onefile":
        info["pyz"] = pyz_offsets(out / rel)
    shutil.rmtree(work, ignore_errors=True)
    print(f"== {name}: {expkit.mb(size)} МБ, файлов {files}, {sec} с", flush=True)
    return info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="exp")
    ap.add_argument("--variants", default=",".join(VARIANTS))
    ap.add_argument("--build-number", default="999999",
                    help="номер сборки в courtmon/_build.py (большой: программа не ищет «более новый» выпуск)")
    a = ap.parse_args()
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    (ROOT / "courtmon" / "_build.py").write_text(f"BUILD = {a.build_number}\n", encoding="utf-8")
    subprocess.run([sys.executable, "-m", "courtmon.author", a.build_number], cwd=str(ROOT), check=True)
    mpath = out / "manifest.json"
    manifest = json.loads(mpath.read_text(encoding="utf-8")) if mpath.exists() else {"variants": {}}
    import PyInstaller
    manifest["pyinstaller"] = PyInstaller.__version__
    manifest["python"] = sys.version.split()[0]
    for name in [v.strip() for v in a.variants.split(",") if v.strip()]:
        manifest["variants"][name] = build(name, out)
        mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
