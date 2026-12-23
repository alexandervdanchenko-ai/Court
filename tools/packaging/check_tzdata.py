"""Check actual IANA data in PyInstaller artifacts without running the app.

Onedir uses PyInstaller 6's _internal layout. Onefile is inspected with
the pinned build-time PyInstaller archive reader; no executable launch.
"""
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo
import sys

ZONES = {
    "Europe/Moscow": (3, 3),
    "America/New_York": (-5, -4),
    "Asia/Vladivostok": (10, 10),
}


def verify_artifact(artifact):
    artifact = Path(artifact)
    if artifact.is_dir():
        def read(zone):
            return (artifact / "_internal" / "tzdata" / "zoneinfo" / zone).read_bytes()
    else:
        from PyInstaller.archive.readers import CArchiveReader
        archive = CArchiveReader(str(artifact))
        names = {name.replace("\\", "/"): name for name in archive.toc}

        def read(zone):
            return archive.extract(names["tzdata/zoneinfo/" + zone])

    for zone, expected in ZONES.items():
        data = read(zone)
        if not data.startswith(b"TZif"):
            raise ValueError(f"{zone}: packaged file is not TZif data")
        tz = ZoneInfo.from_file(BytesIO(data), key=zone)
        offsets = tuple(datetime(2026, m, 15, 12, tzinfo=tz).utcoffset()
                        for m in (1, 7))
        if offsets != tuple(timedelta(hours=h) for h in expected):
            raise ValueError(f"{zone}: packaged timezone offsets are invalid")
    return len(ZONES)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: check_tzdata.py ARTIFACT [ARTIFACT...]")
    for path in sys.argv[1:]:
        print(f"[OK] {path}: {verify_artifact(path)} packaged IANA zones")
