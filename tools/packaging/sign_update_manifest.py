"""Подписать коммерческий манифест автономно. Не публикует файлы и не отправляет ключ.
Использовать отдельный закрытый ключ обновлений (не ключ лицензий).
"""
import argparse
import base64
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from courtmon import signed_updates as S  # noqa: E402
from courtmon.build_config import DEV_SERVER_PUBLIC_KEY_PEM  # noqa: E402


def _asset(path, url, signature):
    path = Path(path)
    size = path.stat().st_size
    if not S.MIN_ASSET <= size <= S.MAX_ASSET:
        raise ValueError("Размер файла обновления вне допустимого диапазона.")
    digest = hashlib.sha256()
    done = 0
    with path.open("rb") as file:
        if file.read(2) != signature:
            raise ValueError("Некорректный формат файла обновления.")
        file.seek(0)
        for block in iter(lambda: file.read(1024 * 1024), b""):
            done += len(block)
            if done > size:
                raise ValueError("Файл изменился во время подготовки.")
            digest.update(block)
    if done != size:
        raise ValueError("Файл изменился во время подготовки.")
    return {"size": size, "url": url, "sha256": digest.hexdigest()}


def _public_pin(path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    path=Path(path)
    info=path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_size>4096
            or getattr(info,"st_file_attributes",0)&0x400):
        raise ValueError("V3 requires an ordinary reviewed public key file")
    with path.open("rb") as file:
        raw=file.read(4097)
    if len(raw)>4096:
        raise ValueError("Public key file too large")
    key=serialization.load_pem_public_key(raw)
    if not isinstance(key,Ed25519PublicKey):
        raise ValueError("V3 requires an Ed25519 public key pin")
    return key.public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo)


def _assert_distinct_v3_inputs(private_key,license_public_key,package,owner_public_key):
    """Metadata-only guard before reading any V3 input (including hardlink aliases)."""
    paths=tuple(Path(p) for p in (private_key,license_public_key,package,owner_public_key))
    resolved=tuple(p.resolve() for p in paths)
    if len(set(resolved))!=len(paths):
        raise ValueError("V3 requires distinct input files")
    if any(not p.is_file() for p in paths):
        raise ValueError("V3 requires existing input files")
    for i,first in enumerate(paths):
        for second in paths[i+1:]:
            if os.path.samefile(first,second):
                raise ValueError("V3 input files must not be aliases")


def _preflight_v3(private_key,license_public_key,manifest_url,exe,exe_url,package,
                  package_url,version,build,output,hours,notes,*,package_only,stream,owner_public_key):
    S.validate_stream_manifest_url(manifest_url,stream)
    S.validate_stream_build(build)
    if package_only is not True or exe is not None or exe_url is not None:
        raise ValueError("V3 requires a package-only manifest")
    if (type(version) is not str or not re.fullmatch(r"(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})",version)
            or type(hours) is not int or not 1<=hours<=168
            or type(notes) is not str or len(notes)>4096):
        raise ValueError("Invalid V3 version, validity or notes")
    try:
        notes.encode("utf-8",errors="strict")
    except UnicodeError:
        raise ValueError("V3 notes must be valid UTF-8") from None
    if owner_public_key is None:
        raise ValueError("V3 requires an explicit reviewed owner public key pin")
    _assert_distinct_v3_inputs(private_key,license_public_key,package,owner_public_key)
    output=Path(output)
    if (not output.parent.is_dir() or os.path.lexists(output)
            or output.resolve() in {Path(p).resolve() for p in (private_key,license_public_key,package,owner_public_key)}):
        raise FileExistsError("V3 output must be a new non-colliding file")
    # Optional API URL must already match the exact archive identity, before key access.
    if package_url is not None:
        _assert_distinct_v3_inputs(private_key,license_public_key,package,owner_public_key)
        asset=_asset(package,package_url,b"PK")
        if package_url!=S.stream_package_url(manifest_url,stream,build,asset["sha256"]):
            raise ValueError("V3 requires the exact derived immutable package URL")
    _assert_distinct_v3_inputs(private_key,license_public_key,package,owner_public_key)
    pin=_public_pin(owner_public_key)
    _assert_distinct_v3_inputs(private_key,license_public_key,package,owner_public_key)
    if pin in (_public_pin(license_public_key),DEV_SERVER_PUBLIC_KEY_PEM):
        raise ValueError("V3 requires a separate reviewed update key pin")
    return pin


def sign_manifest(private_key, license_public_key, manifest_url, exe, exe_url,
                  package, package_url, version, build, output, hours=24, notes="", *, package_only=False, key_password=None, stream=None, owner_public_key=None, owner_pin_snapshot=None):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
    key_path = Path(private_key)
    output = Path(output)
    if type(package_only) is not bool:
        raise ValueError("package_only must be a bool")
    pin=None
    if stream is not None:
        pin=_preflight_v3(private_key,license_public_key,manifest_url,exe,exe_url,package,
            package_url,version,build,output,hours,notes,package_only=package_only,stream=stream,
            owner_public_key=owner_public_key)
        if owner_pin_snapshot is not None and owner_pin_snapshot!=pin:
            raise ValueError("Reviewed V3 update key pin changed")
    elif owner_public_key is not None or owner_pin_snapshot is not None:
        raise ValueError("Owner pin option requires V3")
    if package_only:
        if exe is not None or exe_url is not None:
            raise ValueError("ZIP-only manifest cannot carry loose EXE metadata")
        inputs = (private_key, license_public_key, package)
    else:
        if not exe or not exe_url:
            raise ValueError("Legacy v1 manifest requires both EXE path and URL")
        inputs = (private_key, license_public_key, exe, package)
    if output.resolve() in {Path(p).resolve() for p in inputs}:
        raise ValueError("Манифест не может перезаписать входной файл.")
    if not 1 <= hours <= 168:
        raise ValueError("Срок действия манифеста: 1–168 часов.")
    if os.name == "posix" and key_path.stat().st_mode & 0o077:
        raise ValueError("Закрытый ключ должен быть доступен только владельцу.")
    key = serialization.load_pem_private_key(key_path.read_bytes(), password=key_password)
    if stream is not None:
        _assert_distinct_v3_inputs(private_key,license_public_key,package,owner_public_key)
    lic = serialization.load_pem_public_key(Path(license_public_key).read_bytes())
    if not isinstance(key, Ed25519PrivateKey) or not isinstance(lic, Ed25519PublicKey):
        raise ValueError("Нужны ключи Ed25519.")
    pub = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    lic_pem = lic.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    if pub in (lic_pem, DEV_SERVER_PUBLIC_KEY_PEM):
        raise ValueError("Подпись обновлений требует отдельный ключ, не dev и не ключ лицензий.")
    if stream is not None and pub!=pin:
        raise ValueError("Owner private key does not match the reviewed V3 update key pin")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    if stream is not None:
        _assert_distinct_v3_inputs(private_key,license_public_key,package,owner_public_key)
    assets = {"package": _asset(package, package_url, b"PK")}
    if stream is not None:
        asset=assets["package"]
        derived=S.stream_package_url(manifest_url,stream,build,asset["sha256"])
        if package_url is not None and package_url!=derived:
            raise ValueError("V3 requires the exact derived immutable package URL")
        asset["url"]=derived
    if not package_only:
        assets["exe"] = _asset(exe, exe_url, b"MZ")
    payload = {"format": S.PACKAGE_ONLY_FORMAT if package_only else S.FORMAT,
               "channel": S.CHANNEL, "version": version, "build": build,
               "issued_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
               "expires_at": (now + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "notes": notes, "assets": assets}
    if stream is not None:
        product, platform, architecture, channel = stream
        payload.update(format=S.STREAM_FORMAT, product=product, platform=platform,
                       architecture=architecture, channel=channel,
                       artifact_kind=S.STREAM_ARTIFACT_KIND)
    signed = json.dumps({"payload": payload, "signature": base64.b64encode(key.sign(S.canonical(payload))).decode("ascii")},
                        ensure_ascii=False, indent=2)
    S.verify_manifest(signed, pub, manifest_url, 0, now=now, expected_stream=stream)
    if stream is not None:
        _assert_distinct_v3_inputs(private_key,license_public_key,package,owner_public_key)
        from courtmon import commercial_package
        commercial_package._verify_signing_archive(package,signed,public_key=pub,
            manifest_url=manifest_url,expected_stream=stream)
        if _preflight_v3(private_key,license_public_key,manifest_url,exe,exe_url,package,
                package_url,version,build,output,hours,notes,package_only=package_only,stream=stream,
                owner_public_key=owner_public_key)!=pin:
            raise ValueError("Reviewed V3 update key pin changed")
    fd, temp = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=output.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as file:
            file.write(signed)
        if stream is not None:
            # Atomically publish to a new local filename without replacing an
            # existing manifest. Temporary file and target share a directory.
            os.link(temp, output)
        else:
            os.replace(temp, output)
    finally:
        Path(temp).unlink(missing_ok=True)
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("private-key", "license-public-key", "manifest-url", "package",
                 "version", "output"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--package-url",help="legacy V1/V2 URL; derived automatically for V3")
    parser.add_argument("--v3-update-public-key",dest="owner_public_key",help="reviewed public Ed25519 update key pinned in the V3 build")
    parser.add_argument("--v3-channel",choices=("development","internal","beta","stable"),
                        help="explicit Windows x64 V3 channel; requires --package-only")
    parser.add_argument("--exe")
    parser.add_argument("--exe-url")
    parser.add_argument("--package-only", action="store_true",
                        help="Sign courtmon-update/2 (ZIP only); no EXE path or URL allowed.")
    parser.add_argument("--build", required=True, type=int)
    parser.add_argument("--hours", type=int, default=24)
    parser.add_argument("--notes", default="")
    parser.add_argument("--prompt-passphrase", action="store_true",
                        help="Use the encrypted owner key from the protected local signer directory; hidden console input only.")
    args = parser.parse_args(argv)
    try:
        options = vars(args)
        prompt = options.pop("prompt_passphrase")
        channel=options.pop("v3_channel")
        if channel is None:
            if args.package_url is None:
                parser.error("--package-url is required for V1/V2")
            if args.owner_public_key is not None:
                parser.error("--v3-update-public-key requires V3")
        else:
            if not args.package_only or args.package_url is not None or args.exe is not None or args.exe_url is not None:
                parser.error("V3 requires --package-only without --package-url or EXE arguments")
            stream=("courtmonitor-commercial","windows","x64",channel)
            options["stream"]=stream
            options["owner_pin_snapshot"]=_preflight_v3(**options)
        if prompt:
            from tools.packaging.owner_update_signing import owner_private_path, hidden_passphrase
            if Path(args.private_key).absolute() != owner_private_path():
                raise ValueError("Encrypted owner signer requires the fixed protected private-key path.")
            options["key_password"] = hidden_passphrase()
        result = sign_manifest(**options)
    except (OSError, ValueError, TypeError, RuntimeError, EOFError, KeyboardInterrupt):
        parser.error("Не удалось подписать манифест: проверьте отдельный ключ, права, URL и входные файлы.")
    print("Подписанный манифест сохранён:", result)


if __name__ == "__main__":
    main()
