"""Доверенный канал commercial обновлений; без GitHub PAT и локальных override.

Манифест подписан отдельным Ed25519 ключом владельца. HTTPS сам по себе
не авторизует выпуск. На данном этапе поддержаны получение и staging,
а переключение установки остаётся закрытым до проверки отдельной раскладки.
"""
import base64
import hashlib
import json
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

FORMAT = "courtmon-update/1"
PACKAGE_ONLY_FORMAT = "courtmon-update/2"
CHANNEL = "commercial-windows-x64"
STREAM_FORMAT = "courtmon-update/3"
STREAM_ARTIFACT_KIND = "installed-commercial-zip"
STREAM_CHANNELS = frozenset(("development", "internal", "beta", "stable"))
STREAM_FIELDS = frozenset(("format", "product", "platform", "architecture", "channel",
    "artifact_kind", "build", "version", "issued_at", "expires_at", "notes", "assets"))
MAX_MANIFEST = 64 * 1024
MAX_ASSET = 1024 * 1024 * 1024
MIN_ASSET = 1_000_000
MAX_VALIDITY = timedelta(days=7)


class SignedUpdateError(ValueError):
    pass


def canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise SignedUpdateError("Повторяющееся поле в манифесте.")
        result[key] = value
    return result


def _parse(raw):
    if not isinstance(raw, (str, bytes)):
        raise SignedUpdateError("Некорректный манифест.")
    if isinstance(raw, str):
        try:
            raw = raw.encode("utf-8")
        except UnicodeError:
            raise SignedUpdateError("Некорректный манифест.") from None
    if len(raw) > MAX_MANIFEST:
        raise SignedUpdateError("Манифест слишком большой.")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
    except (UnicodeError, ValueError, RecursionError):
        raise SignedUpdateError("Некорректный манифест.") from None


def origin(url):
    if not isinstance(url, str) or not url or len(url) > 2048 or any(
            c.isspace() or ord(c) < 32 or c == "\\" for c in url):
        raise SignedUpdateError("Некорректный URL обновления.")
    try:
        p = urlsplit(url)
        port = 443 if p.port is None else p.port
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise SignedUpdateError("Некорректный URL обновления.") from None
    if (p.scheme != "https" or not p.hostname or p.username is not None or p.password is not None
            or p.query or p.fragment or not p.path or p.path == "/"):
        raise SignedUpdateError("Обновление требует фиксированный HTTPS URL без учётных данных.")
    return p.hostname.lower(), port


def _time(value):
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        raise SignedUpdateError("Некорректное время манифеста.") from None


def config():
    from . import build_config as cfg
    if not cfg.COMMERCIAL_BUILD or not cfg.UPDATE_PUBLIC_KEY_PEM or not cfg.UPDATE_MANIFEST_URL:
        raise SignedUpdateError("Коммерческие обновления требуют подписанного сервиса обновлений.")
    origin(cfg.UPDATE_MANIFEST_URL)
    return cfg.UPDATE_PUBLIC_KEY_PEM, cfg.UPDATE_MANIFEST_URL


def validate_expected_stream(stream):
    if (type(stream) is not tuple or len(stream) != 4
            or any(type(value) is not str for value in stream)
            or stream[:3] != ("courtmonitor-commercial", "windows", "x64")
            or stream[3] not in STREAM_CHANNELS):
        raise SignedUpdateError("Неподдерживаемый канал обновлений V3.")
    return stream


def _stream_prefix(expected_stream):
    return "/updates/v3/" + "/".join(validate_expected_stream(expected_stream))


def validate_stream_manifest_url(manifest_url, expected_stream):
    origin(manifest_url)
    prefix = _stream_prefix(expected_stream)
    if "?" in manifest_url or "#" in manifest_url or urlsplit(manifest_url).path != prefix + "/manifest.json":
        raise SignedUpdateError("Некорректный путь манифеста V3.")


def validate_stream_build(build):
    if type(build) is not int or not 1<=build<=2**31-1:
        raise SignedUpdateError("Некорректный номер сборки V3.")
    return build


def stream_package_url(manifest_url, expected_stream, build, sha256):
    """Derive the immutable Windows x64 artifact URL from trusted scope and package identity."""
    validate_stream_manifest_url(manifest_url, expected_stream)
    if (type(build) is not int or not 1<=build<=2**31-1
            or type(sha256) is not str or not re.fullmatch(r"[a-f0-9]{64}",sha256)):
        raise SignedUpdateError("Некорректная идентичность пакета V3.")
    prefix = _stream_prefix(expected_stream)
    return (f"https://{urlsplit(manifest_url).netloc}{prefix}/b{build}/{sha256}/"
            "CourtMonitor-commercial-win64.zip")


def _verify_stream_paths(manifest_url, asset, expected_stream, build):
    expected_url = stream_package_url(manifest_url,expected_stream,build,asset["sha256"])
    if asset["url"] != expected_url:
        raise SignedUpdateError("Пакет V3 не имеет неизменяемого пути.")


def verify_installed_identity(payload, installed_build, installed_identity):
    """Pure V3 metadata guard; caller must use independently verified installed history.

    Identity is (build, version, size, sha256). An equal build never yields
    an installation candidate. This does not authorize an actual installation.
    """
    if (type(installed_build) is not int or not 0 <= installed_build <= 2**31 - 1
            or type(payload) is not dict or set(payload) != STREAM_FIELDS
            or payload.get("format") != STREAM_FORMAT
            or payload.get("artifact_kind") != STREAM_ARTIFACT_KIND
            or type(payload.get("build")) is not int
            or not 1 <= payload["build"] <= 2**31 - 1
            or payload["build"] < installed_build):
        raise SignedUpdateError("Некорректная версия для проверки установленной сборки.")
    try:
        asset = payload["assets"]["package"]
        actual = (payload["build"], payload["version"], asset["size"], asset["sha256"])
    except (KeyError, TypeError):
        raise SignedUpdateError("Некорректная идентичность установленной сборки.") from None
    if (type(actual[1]) is not str or not re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", actual[1])
            or type(actual[2]) is not int or not MIN_ASSET <= actual[2] <= MAX_ASSET
            or type(actual[3]) is not str or not re.fullmatch(r"[a-f0-9]{64}", actual[3])):
        raise SignedUpdateError("Некорректная идентичность установленной сборки.")
    if payload["build"] > installed_build:
        return "newer"
    if (type(installed_identity) is not tuple or len(installed_identity) != 4
            or type(installed_identity[0]) is not int or type(installed_identity[1]) is not str
            or type(installed_identity[2]) is not int or type(installed_identity[3]) is not str
            or installed_identity != actual):
        raise SignedUpdateError("Идентичность установленной сборки не подтверждена.")
    return "same_build"


def verify_manifest(raw, public_key, manifest_url, current_build, now=None, *, expected_stream=None):
    """Проверить подпись, канал, допустимый интервал, монотонность сборки и оба файла."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.exceptions import InvalidSignature
    host = origin(manifest_url)
    envelope = _parse(raw)
    if not isinstance(envelope, dict) or set(envelope) != {"payload", "signature"}:
        raise SignedUpdateError("Некорректный конверт манифеста.")
    payload = envelope["payload"]
    if not isinstance(payload, dict) or not isinstance(envelope["signature"], str):
        raise SignedUpdateError("Некорректное содержимое манифеста.")
    try:
        key = serialization.load_pem_public_key(public_key)
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError
        signature = base64.b64decode(envelope["signature"], validate=True)
        if len(signature) != 64:
            raise ValueError
        key.verify(signature, canonical(payload))
    except (ValueError, TypeError, InvalidSignature, UnicodeError, RecursionError):
        raise SignedUpdateError("Подпись манифеста не подтверждена.") from None
    format_id = payload.get("format")
    if expected_stream is None:
        if format_id not in (FORMAT, PACKAGE_ONLY_FORMAT) or payload.get("channel") != CHANNEL:
            raise SignedUpdateError("Манифест предназначен для другого канала.")
    else:
        expected = validate_expected_stream(expected_stream)
        if (format_id != STREAM_FORMAT or set(payload) != STREAM_FIELDS
                or payload.get("artifact_kind") != STREAM_ARTIFACT_KIND):
            raise SignedUpdateError("Требуется установленный коммерческий ZIP V3.")
        actual = (payload["product"], payload["platform"], payload["architecture"], payload["channel"])
        if validate_expected_stream(actual) != expected:
            raise SignedUpdateError("Манифест предназначен для другого канала.")
        if type(current_build) is not int or not 0 <= current_build <= 2**31 - 1:
            raise SignedUpdateError("Некорректный номер установленной сборки.")
    build = payload.get("build")
    if type(build) is not int or build <= 0 or build > 2**31 - 1 or build < current_build:
        raise SignedUpdateError("Устаревшая или некорректная сборка.")
    version = payload.get("version")
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", version):
        raise SignedUpdateError("Некорректная версия.")
    now = now or datetime.now(timezone.utc)
    issued, expires = _time(payload.get("issued_at")), _time(payload.get("expires_at"))
    if issued > now + timedelta(minutes=5) or not issued < expires <= issued + MAX_VALIDITY or now >= expires:
        raise SignedUpdateError("Срок действия манифеста истёк или некорректен.")
    notes = payload.get("notes", "")
    if not isinstance(notes, str) or len(notes) > 4096:
        raise SignedUpdateError("Некорректное описание выпуска.")
    assets = payload.get("assets")
    required_assets = {"package"} if format_id in (PACKAGE_ONLY_FORMAT, STREAM_FORMAT) else {"exe", "package"}
    if not isinstance(assets, dict) or set(assets) != required_assets:
        raise SignedUpdateError("Не хватает подписанных файлов выпуска.")
    for asset in assets.values():
        if not isinstance(asset, dict) or set(asset) != {"url", "size", "sha256"}:
            raise SignedUpdateError("Некорректный файл выпуска.")
        if origin(asset["url"]) != host:
            raise SignedUpdateError("Файл размещён за пределами доверенного сервера обновлений.")
        if type(asset["size"]) is not int or not MIN_ASSET <= asset["size"] <= MAX_ASSET:
            raise SignedUpdateError("Некорректный размер файла.")
        if not isinstance(asset["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", asset["sha256"]):
            raise SignedUpdateError("Некорректная контрольная сумма.")
    if expected_stream is not None:
        _verify_stream_paths(manifest_url, assets["package"], expected_stream, build)
    return payload


@contextmanager
def _get(url):
    import requests
    # Не используем окружение HTTP(S)_PROXY/.netrc: чужая конфигурация
    # не должна автоматически передавать реквизиты. TLS проверяется всегда.
    with requests.Session() as session:
        session.trust_env = False
        with session.get(url, headers={"Accept-Encoding": "identity", "User-Agent": "CourtMonitor-commercial-update"},
                         stream=True, timeout=(10, 120), allow_redirects=False) as response:
            yield response


def _read_manifest(url):
    import requests
    try:
        with _get(url) as response:
            if response.status_code != 200:
                raise SignedUpdateError(f"Манифест недоступен (HTTP {response.status_code}).")
            data = bytearray()
            for chunk in response.iter_content(8192):
                if len(data) + len(chunk) > MAX_MANIFEST:
                    raise SignedUpdateError("Манифест слишком большой.")
                data.extend(chunk)
        return bytes(data).decode("utf-8")
    except (requests.RequestException, UnicodeError):
        raise SignedUpdateError("Не удалось получить подписанный манифест.") from None


def expected_stream_config():
    from . import build_config as cfg
    stream = cfg.UPDATE_EXPECTED_STREAM
    if stream is not None:
        validate_expected_stream(stream)
        _, url = config()
        validate_stream_manifest_url(url, stream)
    return stream


def verify_fresh_manifest(raw, current_build):
    key, url = config()
    stream = expected_stream_config()
    return verify_manifest(raw, key, url, current_build, expected_stream=stream)


def latest(current_build):
    _, url = config()
    stream = expected_stream_config()
    raw = _read_manifest(url)
    p = verify_fresh_manifest(raw, current_build)
    if stream is not None and p["build"] == current_build:
        from . import commercial_install, layout
        try:
            identity = commercial_install.verify_active_identity(layout.version_root(), current_build)
        except (ValueError, OSError, TypeError):
            raise SignedUpdateError("Не удалось подтвердить установленную сборку.") from None
        verify_installed_identity(p, current_build, identity)
    def asset_info(a):
        return {"asset_url": a["url"], "download_url": a["url"], "size": a["size"], "sha256": a["sha256"]}
    # Legacy v1 may have loose executable metadata, but v2 never has it.
    # Every advertised download is the installed-version update package.
    return dict(asset_info(p["assets"]["package"]), tag=f"v{p['version']}-build{p['build']}",
                build=p["build"], version=p["version"], notes=p.get("notes", ""),
                package=asset_info(p["assets"]["package"]), _signed_manifest=raw)


def staging_dir():
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    p = Path(base) / "CourtMonitor-commercial" / "updates"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _sidecar(path):
    return Path(str(path) + ".signed.json")


def download(info, current_build, package, progress=lambda done, total: None):
    if package is not True:
        raise SignedUpdateError("Коммерческая версия обновляется только подписанным ZIP-пакетом установленной программы.")
    import requests
    raw = info.get("_signed_manifest") if isinstance(info, dict) else None
    verified = verify_fresh_manifest(raw, current_build)
    if verified["build"] <= current_build:
        raise SignedUpdateError("Эта сборка уже установлена.")
    asset = verified["assets"]["package"]
    extension = ".zip"
    try:
        fd, filename = tempfile.mkstemp(prefix=f"CourtMonitor-{verified['build']}-", suffix=".part", dir=staging_dir())
    except OSError:
        raise SignedUpdateError("Не удалось создать временный файл обновления.") from None
    partial = Path(filename)
    target = partial.with_suffix(extension)
    sidecar = _sidecar(target)
    done = 0
    digest = hashlib.sha256()
    try:
        with os.fdopen(fd, "wb") as file, _get(asset["url"]) as response:
            if response.status_code != 200:
                raise SignedUpdateError(f"Файл недоступен (HTTP {response.status_code}).")
            for chunk in response.iter_content(256 * 1024):
                if done + len(chunk) > asset["size"]:
                    raise SignedUpdateError("Файл превышает подписанный размер.")
                file.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                progress(done, asset["size"])
        if done != asset["size"] or digest.hexdigest() != asset["sha256"]:
            raise SignedUpdateError("Размер или SHA256 файла не соответствует подписи.")
        with partial.open("rb") as file:
            if file.read(2) != b"PK":
                raise SignedUpdateError("Некорректный формат файла обновления.")
        os.replace(partial, target)
        with sidecar.open("xb") as file:
            file.write(raw.encode("utf-8") if isinstance(raw, str) else raw)
        return target
    except BaseException as ex:
        for path in (partial, target, sidecar):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        if isinstance(ex, (requests.RequestException, OSError)):
            raise SignedUpdateError("Не удалось загрузить или записать файл обновления.") from None
        raise


def verify_staged(path, current_build, package):
    """Повторно проверить подписанное разрешение и содержимое непосредственно перед установкой."""
    if package is not True:
        raise SignedUpdateError("Коммерческая версия обновляется только подписанным ZIP-пакетом установленной программы.")
    path = Path(path)
    try:
        if path.is_symlink() or path.resolve().parent != staging_dir().resolve() or _sidecar(path).is_symlink():
            raise SignedUpdateError("Файл не находится в доверенной папке staging.")
        with _sidecar(path).open("rb") as file:
            raw = file.read(MAX_MANIFEST + 1)
        p = verify_fresh_manifest(raw, current_build)
        asset = p["assets"]["package"]
        if p["build"] <= current_build or path.suffix != ".zip":
            raise SignedUpdateError("Некорректная версия/формат staging.")
        if path.stat().st_size != asset["size"]:
            raise SignedUpdateError("Размер staging изменился.")
        digest = hashlib.sha256()
        with path.open("rb") as file:
            if file.read(2) != b"PK":
                raise SignedUpdateError("Некорректный формат staging.")
            file.seek(0)
            done = 0
            for block in iter(lambda: file.read(1024 * 1024), b""):
                done += len(block)
                if done > asset["size"]:
                    raise SignedUpdateError("Размер staging изменился.")
                digest.update(block)
        if done != asset["size"] or digest.hexdigest() != asset["sha256"]:
            raise SignedUpdateError("Подписанный файл staging изменился.")
        return p
    except OSError:
        raise SignedUpdateError("Не удалось проверить файл staging.") from None
