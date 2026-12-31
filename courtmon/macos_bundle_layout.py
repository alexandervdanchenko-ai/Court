"""Read-only, fixture-only macOS .app structural checks.

No startup, signature verification, archive extraction or production admission.
Caller supplies independently approved metadata; these checks never invent an
official identifier/version. Use only a stable disposable bundle tree. A path
snapshot is not a race-free guarantee against a concurrent writer.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import plistlib
import re
import stat
import struct
import unicodedata
from xml.parsers.expat import ExpatError


class BundleLayoutError(ValueError):
    """No filesystem paths or content in errors."""


@dataclass(frozen=True)
class BundleMetadata:
    bundle_name: str
    identifier: str
    executable: str
    short_version: str
    build_version: str
    minimum_os: str
    required_resources: tuple[str, ...]
    extra_plist: tuple[tuple[str, str | bool], ...] = ()


def _fail(condition, reason):
    if not condition:
        raise BundleLayoutError(reason)


def _component(name):
    return (type(name) is str and name not in ("", ".", "..")
            and not any(ord(c) < 32 or ord(c) == 127 or c in "/\\" for c in name)
            and len(name.encode("utf-8")) <= 255)


def _relative(value):
    _fail(type(value) is str and 0 < len(value) <= 1024, "invalid relative path")
    parts = tuple(value.split("/"))
    _fail(all(_component(p) for p in parts), "invalid relative component")
    return parts


def _fold(name):
    return unicodedata.normalize("NFC", name).casefold()


class _UniqueDict(dict):
    def __setitem__(self, key, value):
        _fail(key not in self, "duplicate plist key")
        super().__setitem__(key,value)


def _metadata(expected):
    _fail(type(expected) is BundleMetadata, "expected metadata type")
    _fail(_component(expected.bundle_name) and expected.bundle_name.endswith(".app")
          and _component(expected.executable), "invalid bundle/executable name")
    _fail(type(expected.identifier) is str and re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9-]*(\.[A-Za-z0-9][A-Za-z0-9-]*){2,}", expected.identifier),
        "invalid reverse-DNS identifier")
    for value, regex in ((expected.short_version, r"[0-9]+\.[0-9]+\.[0-9]+"),
                         (expected.build_version, r"[0-9]+(?:\.[0-9]+){0,2}"),
                         (expected.minimum_os, r"[0-9]+\.[0-9]+(?:\.[0-9]+)?")):
        _fail(type(value) is str and len(value) <= 40 and re.fullmatch(regex,value),
              "invalid version")
    _fail(type(expected.required_resources) is tuple and 0 < len(expected.required_resources) <= 1024,
          "resource list required")
    parts = tuple(_relative(x) for x in expected.required_resources)
    _fail(all(p[:2] in (("Contents","Resources"),("Contents","Frameworks")) and len(p)>2 for p in parts),
          "resource outside managed bundle directories")
    _fail(len(set(parts)) == len(parts), "duplicate resource")
    _fail(type(expected.extra_plist) is tuple, "invalid extra plist specification")
    allowed_strings = {"CFBundleName", "CFBundleDisplayName", "CFBundleInfoDictionaryVersion", "CFBundleIconFile"}
    allowed_booleans = {"NSHighResolutionCapable", "LSBackgroundOnly", "LSUIElement"}
    extra = {}
    for pair in expected.extra_plist:
        _fail(type(pair) is tuple and len(pair)==2, "invalid extra plist item")
        key,value = pair
        _fail(type(key) is str and key not in extra, "duplicate extra plist item")
        _fail((key in allowed_strings and type(value) is str and 0 < len(value) <= 255)
              or (key in allowed_booleans and type(value) is bool), "unapproved extra plist item")
        if key in {"LSBackgroundOnly","LSUIElement"}:
            _fail(value is False, "GUI application must not hide from launch")
        if key == "CFBundleIconFile":
            _fail(_component(value) and ("Contents","Resources",value) in parts, "icon resource not pinned")
        extra[key]=value
    return parts,extra


def _lstat(path, dev):
    st = path.lstat()
    _fail(st.st_dev == dev, "unexpected volume")
    _fail(stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode),
          "unsupported filesystem object")
    return st


def _resolve_link(root, relative, dev):
    # Resolve relative targets one component at a time; never stat a path
    # outside root, even for broken/absolute links. Handle '..' only after
    # preceding links have been resolved, as POSIX pathname resolution does.
    pending = list(relative)
    resolved = []
    hops = 0
    while pending:
        part = pending.pop(0)
        if part == "..":
            _fail(bool(resolved), "symlink escapes bundle")
            resolved.pop()
            continue
        if part == ".":
            continue
        _fail(_component(part), "invalid symlink target")
        current = root.joinpath(*resolved, part)
        _fail(part in os.listdir(current.parent), "target spelling absent")
        st = _lstat(current, dev)
        if stat.S_ISLNK(st.st_mode):
            hops += 1
            _fail(hops <= 40, "symlink loop")
            target = os.readlink(current)
            _fail(type(target) is str and 0 < len(target) <= 1024 and not target.startswith("/"),
                  "absolute or invalid symlink")
            pieces = target.split("/")
            _fail(all(p in (".","..") or _component(p) for p in pieces),
                  "invalid symlink target component")
            pending = pieces + pending
        else:
            if pending:
                _fail(stat.S_ISDIR(st.st_mode), "non-directory target ancestor")
            resolved.append(part)
    _fail(bool(resolved), "symlink points at bundle root")
    return tuple(resolved)


def _exact_directory(path, dev):
    _fail(stat.S_ISDIR(_lstat(path,dev).st_mode), "directory required")


def _exact_file(path, dev):
    st = _lstat(path,dev)
    _fail(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, "unique regular file required")
    return st


def _read_fixed(path, dev, maximum, full=False):
    st = _exact_file(path,dev)
    _fail(st.st_size <= maximum if full else st.st_size >= maximum, "unexpected file size")
    # Explicit read-only / final-component nofollow. This is a stable-tree
    # snapshot, not an authorization to write later through this pathname.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        actual = os.fstat(fd)
        _fail((actual.st_dev,actual.st_ino,actual.st_mode,actual.st_size) ==
              (st.st_dev,st.st_ino,st.st_mode,st.st_size), "object changed")
        with os.fdopen(os.dup(fd),"rb") as f:
            data = f.read(maximum+1 if full else maximum)
        if full:
            _fail(len(data)==st.st_size, "file size changed")
        else:
            _fail(len(data)==maximum, "truncated header")
        return data, st
    finally:
        os.close(fd)


def _macho_arm64_executable(path, dev):
    # Thin native ARM64 64-bit MH_EXECUTE header. Header evidence is not
    # executable authenticity, full load-command parsing, or runtime proof.
    data, st = _read_fixed(path,dev,32)
    _fail(st.st_mode & stat.S_IXUSR, "launcher not executable")
    magic,cpu,subtype,kind,ncmds,sizeofcmds,flags,reserved = struct.unpack("<8I",data)
    _fail((magic,cpu,subtype,kind) == (0xfeedfacf,0x0100000c,0,2),
          "thin arm64 executable required")
    _fail(0 < ncmds <= 4096 and 8*ncmds <= sizeofcmds <= st.st_size-32,
          "invalid load command bounds")
    return "arm64-header-only"


def validate_fixture_bundle(bundle, expected):
    """Return layout evidence only; never mark app runnable or release-ready."""
    resources, extra = _metadata(expected)
    _fail(hasattr(os,"O_NOFOLLOW"), "nofollow unsupported")
    root = Path(bundle)
    try:
        _fail(root.is_absolute() and root.name == expected.bundle_name, "bundle name mismatch")
        st = root.lstat()
        _fail(stat.S_ISDIR(st.st_mode), "bundle root directory required")
        _fail(root.resolve(strict=True) == root, "noncanonical bundle location")
        dev = st.st_dev
        for parts in (("Contents",),("Contents","Resources"),("Contents","Frameworks"),("Contents","MacOS")):
            _exact_directory(root.joinpath(*parts),dev)
        _fail(set(os.listdir(root)) == {"Contents"}, "unexpected top-level bundle entries")
        _fail({"MacOS","Resources","Frameworks","Info.plist"} <= set(os.listdir(root/"Contents")),
              "required Contents spelling absent")
        _fail(os.listdir(root/"Contents"/"MacOS") == [expected.executable],
              "expected one launcher only")
        data,_ = _read_fixed(root/"Contents"/"Info.plist",dev,65536,True)
        try:
            info = plistlib.loads(data, dict_type=_UniqueDict)
        except (ExpatError, LookupError):
            # Includes unknown XML encodings. Do not expose parser details.
            raise BundleLayoutError("invalid plist") from None
        _fail(type(info) is _UniqueDict, "plist dictionary required")
        _fail(not ({"LSEnvironment","CFBundleURLTypes","CFBundleDocumentTypes","NSPrincipalClass"}
                   & set(info)), "unapproved launch integration metadata")
        expected_info = {"CFBundleIdentifier":expected.identifier,
                         "CFBundleExecutable":expected.executable,
                         "CFBundlePackageType":"APPL",
                         "CFBundleShortVersionString":expected.short_version,
                         "CFBundleVersion":expected.build_version,
                         "LSMinimumSystemVersion":expected.minimum_os} | extra
        _fail(set(info)==set(expected_info), "unexpected plist fields")
        for key,value in expected_info.items():
            _fail(type(info[key]) is type(value) and info[key] == value, "plist metadata mismatch")
        architecture = _macho_arm64_executable(root/"Contents"/"MacOS"/expected.executable,dev)
        entries = 0
        # Traverse only lstat-proven directories; do not query directory type
        # by following symlinks. Reject case/Unicode aliases and specials.
        remaining = [root]
        while remaining:
            directory = remaining.pop()
            names = os.listdir(directory)
            _fail(len(set(_fold(n) for n in names)) == len(names), "ambiguous names")
            for name in names:
                _fail(_component(name), "invalid component")
                entries += 1
                _fail(entries <= 65536, "entry limit exceeded")
                path = directory/name
                entry = _lstat(path,dev)
                if stat.S_ISLNK(entry.st_mode):
                    parts = path.relative_to(root).parts
                    target = _resolve_link(root,parts,dev)
                    _fail(parts[:len(target)] != target, "symlink points to ancestor")
                elif stat.S_ISREG(entry.st_mode):
                    _fail(entry.st_nlink==1, "hard-linked file refused")
                else:
                    remaining.append(path)
        for parts in resources:
            target = _resolve_link(root,parts,dev)
            _fail(target[:2] in (("Contents","Resources"),("Contents","Frameworks")),
                  "resource target outside resource directories")
            resource = _exact_file(root.joinpath(*target), dev)
            _fail(resource.st_size > 0, "empty required resource")
        return {"layout":"fixture-only","architecture":architecture,
                "metadata":"exact","resource_count":len(resources),"startup_admitted":False}
    except (OSError,ValueError,TypeError,OverflowError,UnicodeError,plistlib.InvalidFileException,RecursionError) as exc:
        if isinstance(exc, BundleLayoutError):
            raise
        raise BundleLayoutError("bundle evidence unavailable") from None
