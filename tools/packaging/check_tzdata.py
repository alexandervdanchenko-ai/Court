"""Verify the bundled IANA database in PyInstaller artifacts without launch.

The build-time reference is the exact pinned tzdata package. Check every
listed zone byte-for-byte, the zone index and tzdata.zi, then verify civil
offset semantics for representative calendar zones. Onedir uses PyInstaller 6
_internal layout. Onefile uses its CArchiveReader without running an exe.

This proves packaged data presence/content, not frozen import/resource loader
operation. The latter remains a separate Windows acceptance gate.
"""
from datetime import datetime, timedelta
from importlib.resources import files
from io import BytesIO
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo
import sys

PINNED_VERSION = "2026.6"
ZONES = {
    "Europe/Moscow": (3, 3),
    "America/New_York": (-5, -4),
    "Asia/Vladivostok": (10, 10),
    "Europe/Berlin": (1, 2),
}


def reference_files():
    """Return expected build-time file contents and exact indexed zone names."""
    import tzdata
    if tzdata.__version__ != PINNED_VERSION:
        raise ValueError("Build-time tzdata version does not match pinned " + PINNED_VERSION)
    root = files("tzdata")
    index = root.joinpath("zones").read_bytes()
    names = tuple(index.decode("ascii").splitlines())
    if not names or len(set(names)) != len(names) or not set(ZONES).issubset(names):
        raise ValueError("Invalid pinned tzdata zone index")
    expected = {"tzdata/zones": index,
                "tzdata/zoneinfo/tzdata.zi": root.joinpath("zoneinfo", "tzdata.zi").read_bytes()}
    for zone in names:
        path = PurePosixPath(zone)
        if (not zone or path.is_absolute() or "\\" in zone or
                any(part in ("", ".", "..") for part in zone.split("/"))):
            raise ValueError("Invalid zone path in pinned tzdata index")
        content = root.joinpath("zoneinfo", *path.parts).read_bytes()
        if not content.startswith(b"TZif"):
            raise ValueError(f"{zone}: pinned zone is not TZif data")
        expected["tzdata/zoneinfo/" + zone] = content
    return expected, names


def verify_artifact(artifact):
    artifact = Path(artifact)
    expected, names = reference_files()
    if artifact.is_dir():
        def read(name, size):
            path = artifact / "_internal" / Path(name)
            if path.stat().st_size != size:
                raise ValueError(f"{name}: packaged data size does not match pinned tzdata")
            return path.read_bytes()
    else:
        from PyInstaller.archive.readers import CArchiveReader
        archive = CArchiveReader(str(artifact))
        entries = {}
        for name in archive.toc:
            normalized = name.replace("\\", "/")
            if not normalized.startswith("tzdata/"):
                continue
            if normalized in entries:
                raise ValueError(f"{normalized}: duplicate packaged tzdata path")
            entries[normalized] = name

        def read(name, size):
            if name not in entries:
                raise FileNotFoundError(f"{name}: missing packaged tzdata file")
            return archive.extract(entries[name])

    sample = {}
    for name, reference in expected.items():
        data = read(name, len(reference))
        if data != reference:
            raise ValueError(f"{name}: packaged data does not match pinned tzdata")
        if name.startswith("tzdata/zoneinfo/"):
            zone = name.removeprefix("tzdata/zoneinfo/")
            if zone in ZONES:
                sample[zone] = data
    for zone, offsets in ZONES.items():
        tz = ZoneInfo.from_file(BytesIO(sample[zone]), key=zone)
        actual = tuple(datetime(2026, m, 15, 12, tzinfo=tz).utcoffset() for m in (1, 7))
        if actual != tuple(timedelta(hours=h) for h in offsets):
            raise ValueError(f"{zone}: packaged timezone offsets are invalid")
    return len(names)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: check_tzdata.py ARTIFACT [ARTIFACT...]")
    for path in sys.argv[1:]:
        print(f"[OK] {path}: {verify_artifact(path)} packaged IANA zones match tzdata {PINNED_VERSION}")
