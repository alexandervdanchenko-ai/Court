"""Authenticated commercial package verification and fresh extraction.

No pointer or launcher is modified here. The caller must pass the vendor-signed
outer envelope; the inner manifest must match that exact archive and channel.
"""
import hashlib
import json
import os
import re
import shutil
import stat
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import layout, signed_updates as signed

MAX_MEMBERS = 50000
MAX_UNPACKED = 4 * 1024**3
MAX_INNER = 8 * 1024**2
BAD_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1,10)),
             *(f"LPT{i}" for i in range(1,10)),
             *(f"{p}{i}" for p in ("COM","LPT") for i in "¹²³")}
HASH = re.compile(r"[0-9a-f]{64}")


class PackageError(ValueError):
    pass


@dataclass(frozen=True)
class VerifiedPackage:
    vid: str
    version: str
    build: int
    manifest: dict
    manifest_hash: str


def _reparse(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return (stat.S_ISLNK(info.st_mode) or
            bool(getattr(info, "st_file_attributes", 0) & 0x400))


def _parts(name):
    if not isinstance(name,str) or not name or len(name)>1024 or "\\" in name:
        raise PackageError("Недопустимый путь в пакете.")
    parts=name.split("/")
    for p in parts:
        if (not p or p in (".","..") or len(p)>255 or p[-1] in ("."," ")
                or any(c in '<>:"|?*' or ord(c)<32 for c in p)
                or p.split(".",1)[0].upper() in BAD_NAMES):
            raise PackageError("Недопустимый путь в пакете.")
    return parts


def _fold(name):
    return unicodedata.normalize("NFC",name).casefold()


def _hash_stream(file, max_size):
    digest=hashlib.sha256()
    size=0
    for block in iter(lambda:file.read(1024*1024),b""):
        size+=len(block)
        if size>max_size:
            raise PackageError("Размер файла превышает ожидаемый.")
        digest.update(block)
    return size,digest.hexdigest()


def _archive_digest(file,asset):
    file.seek(0)
    if _hash_stream(file,asset["size"])!=(asset["size"],asset["sha256"]):
        raise PackageError("Пакет не соответствует подписанному размеру или хешу.")
    file.seek(0)


def _members(zf,vid):
    result={}
    folded=set()
    total=0
    infos=zf.infolist()
    if not infos or len(infos)>MAX_MEMBERS:
        raise PackageError("Недопустимое число элементов пакета.")
    for info in infos:
        # Packaging writes files only. Reject directory, link and special-file entries.
        if (info.is_dir() or info.flag_bits & 1 or
                stat.S_IFMT(info.external_attr>>16) not in (0,stat.S_IFREG)):
            raise PackageError("Недопустимый тип элемента пакета.")
        parts=_parts(info.filename)
        if len(parts)<2 or parts[0]!=vid:
            raise PackageError("Пакет предназначен для другой версии.")
        rel="/".join(parts[1:])
        if _fold(rel) in folded:
            raise PackageError("Повторяющийся путь в пакете.")
        folded.add(_fold(rel))
        result[rel]=info
        total+=info.file_size
        if total>MAX_UNPACKED:
            raise PackageError("Распакованный пакет слишком велик.")
    for rel in result:
        for parent in PurePosixPath(rel).parents:
            if str(parent)!="." and _fold(str(parent)) in folded:
                raise PackageError("Файл и каталог конфликтуют в пакете.")
    return result


def _manifest(zf,members,payload,vid):
    info=members.get(layout.MANIFEST)
    if not info or not 1<=info.file_size<=MAX_INNER:
        raise PackageError("Внутренний манифест отсутствует или слишком велик.")
    try:
        with zf.open(info) as f:
            raw=f.read(MAX_INNER+1)
        m=json.loads(raw.decode("utf-8"),object_pairs_hook=signed._unique_pairs)
    except (ValueError,UnicodeError,RecursionError):
        raise PackageError("Внутренний манифест не читается.") from None
    if (not isinstance(m,dict) or set(m)!={"schema","app","version","build","vid","exe","launcher",
                                            "db_schema","db_min_reader","channel","files"}
            or type(m["schema"]) is not int or m["schema"]!=1 or m["app"]!="CourtMonitor"
            or m["channel"]!=signed.CHANNEL or m["version"]!=payload["version"]
            or type(m["build"]) is not int or m["build"]!=payload["build"] or m["vid"]!=vid
            or m["exe"]!=layout.exe_name(vid) or m["launcher"]!=layout.LAUNCHER_IN_VERSION
            or type(m["db_schema"]) is not int or type(m["db_min_reader"]) is not int
            or not 1<=m["db_min_reader"]<=m["db_schema"]<=2**31-1 or not isinstance(m["files"],dict)):
        raise PackageError("Внутренний манифест не соответствует подписанной коммерческой сборке.")
    files=m["files"]
    if set(members)!=(set(files)|{layout.MANIFEST}) or m["exe"] not in files or m["launcher"] not in files:
        raise PackageError("Состав пакета не совпадает с внутренним манифестом.")
    for rel,meta in files.items():
        _parts(rel)
        if (rel==layout.MANIFEST or rel.startswith(layout.INUSE) or not isinstance(meta,list)
                or len(meta)!=2 or type(meta[0]) is not int or not 0<=meta[0]<=MAX_UNPACKED
                or not isinstance(meta[1],str) or not HASH.fullmatch(meta[1])
                or members[rel].file_size!=meta[0]):
            raise PackageError("Некорректная запись файла во внутреннем манифесте.")
    return m,raw


def verify_archive(path,raw,current_build,extract_to=None,*,historical=False):
    """Check vendor signature, archive hash, ZIP layout, every file; optionally fresh extraction.

    Historical signature time is only for previously installed rollback material,
    never for an incoming update or download. No activation is performed.
    """
    key,url=signed.config()
    if historical:
        envelope=signed._parse(raw)
        try:
            when=signed._time(envelope["payload"]["issued_at"])
        except (KeyError,TypeError):
            raise PackageError("Некорректный архивный манифест.") from None
        payload=signed.verify_manifest(raw,key,url,current_build,now=when)
    else:
        payload=signed.verify_fresh_manifest(raw,current_build)
    if not historical and payload["build"]<=current_build:
        raise PackageError("Сборка не новее установленной.")
    return _verify_verified_archive(path,payload,extract_to)


def _verify_protected_history_archive(path,raw):
    """Private history verification; caller owns protected installation history/lock."""
    envelope=signed._parse(raw)
    try:
        meta=envelope["payload"]
        when=signed._time(meta["issued_at"])
        fmt=meta["format"]
    except (KeyError,TypeError):
        raise PackageError("Некорректный архивный манифест.") from None
    key,url=signed.config()
    stream=signed.expected_stream_config() if fmt==signed.STREAM_FORMAT else None
    if fmt==signed.STREAM_FORMAT and stream is None:
        raise PackageError("Архив истории V3 не соответствует каналу.")
    payload=signed.verify_manifest(raw,key,url,0,now=when,expected_stream=stream)
    return _verify_verified_archive(path,payload)


def _verify_signing_archive(path,raw,*,public_key,manifest_url,expected_stream):
    """Private offline V3 signing preflight using the signer's selected public context.

    Fresh envelope only; no extraction, runtime overrides, history or activation.
    The signing caller must independently enforce its trusted owner-key policy.
    """
    stream=signed.validate_expected_stream(expected_stream)
    payload=signed.verify_manifest(raw,public_key,manifest_url,0,expected_stream=stream)
    return _verify_verified_archive(path,payload)


def _verify_verified_archive(path,payload,extract_to=None):
    """Shared archive checker, reached only after authenticated envelope validation."""
    vid=layout.vid_for(payload["version"],payload["build"])
    path=Path(path)
    destination=Path(extract_to) if extract_to is not None else None
    made=False
    try:
        if _reparse(path) or not path.is_file():
            raise PackageError("Пакет должен быть обычным файлом.")
        if destination is not None:
            if destination.exists() or _reparse(destination) or _reparse(destination.parent):
                raise PackageError("Папка распаковки должна быть новой.")
            destination.mkdir()
            made=True
        with path.open("rb") as file:
            _archive_digest(file,payload["assets"]["package"])
            with zipfile.ZipFile(file) as zf:
                members=_members(zf,vid)
                m,manifest_raw=_manifest(zf,members,payload,vid)
                for rel,meta in m["files"].items():
                    dst=destination/rel if destination is not None else None
                    if dst is not None:
                        dst.parent.mkdir(parents=True,exist_ok=True)
                    digest=hashlib.sha256()
                    size=0
                    with zf.open(members[rel]) as src:
                        if dst is not None:
                            output=dst.open("xb")
                        else:
                            output=None
                        try:
                            first=True
                            for block in iter(lambda:src.read(1024*1024),b""):
                                if first and rel in (m["exe"],m["launcher"]) and not block.startswith(b"MZ"):
                                    raise PackageError("Некорректный исполняемый файл.")
                                first=False
                                size+=len(block)
                                if size>meta[0]:
                                    raise PackageError("Файл превышает подписанный размер.")
                                digest.update(block)
                                if output is not None:
                                    output.write(block)
                        finally:
                            if output is not None:
                                output.close()
                    if (size,digest.hexdigest())!=(meta[0],meta[1]) or (rel in (m["exe"],m["launcher"]) and size<2):
                        raise PackageError("Хеш или размер файла пакета не совпадает.")
                if destination is not None:
                    with (destination/layout.MANIFEST).open("xb") as out:
                        out.write(manifest_raw)
            # Same handle, second verification after extraction detects changes during use.
            _archive_digest(file,payload["assets"]["package"])
        verified=VerifiedPackage(vid,payload["version"],payload["build"],m,hashlib.sha256(manifest_raw).hexdigest())
        if destination is not None:
            verify_installed(destination,verified,require_vid=False)
        return verified
    except BaseException as ex:
        if made:
            shutil.rmtree(destination,ignore_errors=True)
        if isinstance(ex,(OSError,zipfile.BadZipFile,RuntimeError,NotImplementedError)):
            raise PackageError("Не удалось безопасно проверить пакет.") from None
        raise


def verify_installed(directory,verified,*,require_vid=True):
    """Compare every installed file with the authenticated archive's manifest."""
    root=Path(directory)
    if (require_vid and root.name!=verified.vid) or not root.is_dir() or _reparse(root):
        raise PackageError("Папка версии не соответствует подписанному архиву.")
    expected=verified.manifest["files"]
    seen=set()
    expected_dirs={str(parent) for rel in expected for parent in PurePosixPath(rel).parents if str(parent)!="."}
    for base,dirs,files in os.walk(root,followlinks=False):
        for name in dirs+files:
            path=Path(base)/name
            if _reparse(path):
                raise PackageError("В папке версии обнаружена ссылка.")
            rel=path.relative_to(root).as_posix()
            if name in dirs:
                if rel not in expected_dirs:
                    raise PackageError("В папке версии обнаружен лишний каталог.")
                continue
            if rel in (layout.INUSE,layout.INUSE+".probe"):
                continue
            if rel==layout.MANIFEST:
                with path.open("rb") as f:
                    _,digest=_hash_stream(f,MAX_INNER)
                if digest!=verified.manifest_hash:
                    raise PackageError("Манифест установленной версии изменился.")
            elif rel in expected:
                with path.open("rb") as f:
                    if _hash_stream(f,expected[rel][0])!=tuple(expected[rel]):
                        raise PackageError("Файл установленной версии изменился.")
            else:
                raise PackageError("В папке версии обнаружен лишний файл.")
            seen.add(rel)
    if seen!=set(expected)|{layout.MANIFEST}:
        raise PackageError("Установленная версия неполна.")
