"""Подписать коммерческий манифест автономно. Не публикует файлы и не отправляет ключ.
Использовать отдельный закрытый ключ обновлений (не ключ лицензий).
"""
import argparse
import base64
import hashlib
import json
import os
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


def sign_manifest(private_key, license_public_key, manifest_url, exe, exe_url,
                  package, package_url, version, build, output, hours=24, notes=""):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
    key_path = Path(private_key)
    output = Path(output)
    if output.resolve() in {Path(p).resolve() for p in (private_key, license_public_key, exe, package)}:
        raise ValueError("Манифест не может перезаписать входной файл.")
    if not 1 <= hours <= 168:
        raise ValueError("Срок действия манифеста: 1–168 часов.")
    if os.name == "posix" and key_path.stat().st_mode & 0o077:
        raise ValueError("Закрытый ключ должен быть доступен только владельцу.")
    key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    lic = serialization.load_pem_public_key(Path(license_public_key).read_bytes())
    if not isinstance(key, Ed25519PrivateKey) or not isinstance(lic, Ed25519PublicKey):
        raise ValueError("Нужны ключи Ed25519.")
    pub = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    lic_pem = lic.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    if pub in (lic_pem, DEV_SERVER_PUBLIC_KEY_PEM):
        raise ValueError("Подпись обновлений требует отдельный ключ, не dev и не ключ лицензий.")
    S._require_manifest_origin(manifest_url)
    if S.local_pilot():
        from courtmon import build_config as cfg
        if pub != cfg.UPDATE_PUBLIC_KEY_PEM or lic_pem != cfg.SERVER_PUBLIC_KEY_PEM:
            raise ValueError("Local pilot signing keys must match the generated pilot config.")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    payload = {"format": S.FORMAT, "channel": S.package_channel(), "version": version, "build": build,
               "issued_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
               "expires_at": (now + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "notes": notes, "assets": {"exe": _asset(exe, exe_url, b"MZ"),
                                            "package": _asset(package, package_url, b"PK")}}
    signed = json.dumps({"payload": payload, "signature": base64.b64encode(key.sign(S.canonical(payload))).decode("ascii")},
                        ensure_ascii=False, indent=2)
    S.verify_manifest(signed, pub, manifest_url, 0, now=now)
    fd, temp = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=output.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as file:
            file.write(signed)
        os.replace(temp, output)
    finally:
        Path(temp).unlink(missing_ok=True)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("private-key", "license-public-key", "manifest-url", "exe", "exe-url", "package", "package-url",
                 "version", "output"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--build", required=True, type=int)
    parser.add_argument("--hours", type=int, default=24)
    parser.add_argument("--notes", default="")
    args = parser.parse_args()
    try:
        result = sign_manifest(**vars(args))
    except (OSError, ValueError, TypeError):
        parser.error("Не удалось подписать манифест: проверьте отдельный ключ, права, URL и входные файлы.")
    print("Подписанный манифест сохранён:", result)


if __name__ == "__main__":
    main()
