"""Pure renderer for a Windows version resource; no release authority.

The caller must validate the actual release reservation and bind the resulting
SHA-256 using the existing commercial preflight/spec. This helper neither
allocates a build nor derives identity from an unverified environment.
"""
from __future__ import annotations

import re
import unicodedata

_VERSION = re.compile(r"(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})")
_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,126}\.exe", re.ASCII)


def _label(name: str, value: str) -> str:
    if (
        type(value) is not str
        or not 1 <= len(value) <= 128
        or value != value.strip()
        or not value.isprintable()
        or any(unicodedata.category(ch).startswith("C") for ch in value)
        or any(ord(ch) > 0xFFFF for ch in value)
    ):
        raise ValueError(f"{name} must be a nonempty printable release label")
    return value


def render_windows_version_info(
    *,
    version: str,
    build: int,
    release_id: str,
    company_name: str,
    product_name: str,
    file_description: str,
    original_filename: str,
) -> str:
    """Return deterministic LF text from explicit, already-reviewed inputs."""
    if type(version) is not str or (match := _VERSION.fullmatch(version)) is None:
        raise ValueError("version must be canonical major.minor.patch")
    parts = tuple(int(part) for part in match.groups())
    if any(part > 65535 for part in parts):
        raise ValueError("version components must fit the Windows resource")
    if type(build) is not int or not 1 <= build <= 65535:
        raise ValueError("build must fit the reserved Windows resource range")
    expected = f"{version}-b{build}"
    if type(release_id) is not str or release_id != expected:
        raise ValueError("release_id must match version and reserved build")
    labels = [
        ("CompanyName", _label("company_name", company_name)),
        ("ProductName", _label("product_name", product_name)),
        ("FileDescription", _label("file_description", file_description)),
    ]
    if (
        type(original_filename) is not str
        or _FILENAME.fullmatch(original_filename) is None
        or ".." in original_filename
    ):
        raise ValueError("original_filename must be an unambiguous .exe basename")
    labels.extend(
        [
            ("OriginalFilename", original_filename),
            ("FileVersion", expected),
            ("ProductVersion", expected),
        ]
    )
    fixed = (*parts, build)
    fields = "\n".join(f"        StringStruct({key!r}, {value!r})," for key, value in labels)
    return (
        "VSVersionInfo(\n"
        "  ffi=FixedFileInfo(\n"
        f"    filevers={fixed!r}, prodvers={fixed!r},\n"
        "    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,\n"
        "    subtype=0x0, date=(0, 0)\n"
        "  ),\n"
        "  kids=[StringFileInfo([StringTable('040904B0', [\n"
        f"{fields}\n"
        "  ])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])]\n"
        ")\n"
    )
