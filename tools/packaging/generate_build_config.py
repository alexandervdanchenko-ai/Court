"""Сгенерировать игнорируемый courtmon/_build.py перед обычной сборкой PyInstaller.

Без ``--commercial`` используются проверенные в git значения для разработки, поэтому CI не требует
production-секретов. Коммерческий режим требует открытый ключ Ed25519 и HTTPS-адрес и запрещает dev-ключ.

    python tools/packaging/generate_build_config.py --commercial \
        --public-key courtmon_pubkey.pem --server https://license.example.ru --build 412

``--public-key`` задаёт путь к PEM-файлу открытого (не закрытого!) ключа. ``--output`` предназначен
для проверок и нестандартного расположения; по умолчанию файл создаётся как ``courtmon/_build.py``.
"""
import argparse
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from courtmon.build_config import DEV_DEFAULT_SERVER, DEV_SERVER_PUBLIC_KEY_PEM  # noqa: E402

DEFAULT_OUTPUT = ROOT / "courtmon" / "_build.py"


def validate_public_key(pem, commercial=False):
    """Вернуть канонический PEM открытого ключа Ed25519 или объяснимую ошибку."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        key = serialization.load_pem_public_key(pem)
    except (TypeError, ValueError) as ex:
        raise ValueError("не удалось прочитать открытый ключ Ed25519 из PEM") from ex
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("--public-key должен содержать открытый ключ Ed25519 в PEM")
    canonical = key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    if commercial and canonical == validate_public_key(DEV_SERVER_PUBLIC_KEY_PEM):
        raise ValueError("коммерческая сборка не может использовать известный ключ разработки")
    return canonical


def validate_server(server, commercial=False):
    """Проверить базовый URL сервера лицензий; для коммерческой сборки разрешён только HTTPS."""
    server = (server or "").strip()
    if not server:
        if commercial:
            raise ValueError("коммерческая сборка требует --server с HTTPS-адресом")
        return ""
    if any(ch.isspace() for ch in server):
        raise ValueError("адрес сервера не должен содержать пробелы")
    try:
        parts = urlsplit(server)
        port = parts.port
    except ValueError as ex:
        raise ValueError("некорректный адрес сервера лицензий") from ex
    if parts.scheme not in ("http", "https") or not parts.netloc or not parts.hostname:
        raise ValueError("адрес сервера должен быть абсолютным HTTP(S) URL")
    if parts.username is not None or parts.password is not None:
        raise ValueError("адрес сервера не должен содержать учётные данные")
    if parts.query or parts.fragment:
        raise ValueError("адрес сервера не должен содержать query или fragment")
    if commercial and parts.scheme != "https":
        raise ValueError("коммерческая сборка требует HTTPS-адрес сервера")
    _ = port                    # обращение к parts.port выше проверяет номер порта
    return server.rstrip("/")


def render(public_key_pem, server, build=None, commercial=False, update_pem=b"", update_manifest="", personal_mobile_experiment=False, *, update_expected_stream=None):
    """Сформировать Python-модуль с параметрами клиента и необязательным номером сборки."""
    if personal_mobile_experiment and not commercial:
        raise ValueError("тест личной мобильной синхронизации требует --commercial")
    if build is not None and build < 0:
        raise ValueError("номер сборки не может быть отрицательным")
    lines = [
        '"""Сгенерировано tools/packaging/generate_build_config.py; не включать в git."""',
        f"SERVER_PUBLIC_KEY_PEM = {public_key_pem!r}",
        f"DEFAULT_SERVER = {server!r}",
        f"COMMERCIAL_BUILD = {bool(commercial)!r}",
        f"UPDATE_PUBLIC_KEY_PEM = {update_pem!r}",
        f"UPDATE_MANIFEST_URL = {update_manifest!r}",
        f"PERSONAL_MOBILE_EXPERIMENT = {bool(personal_mobile_experiment)!r}",
    ]
    if update_expected_stream is not None:
        if not commercial or not update_pem or not update_manifest:
            raise ValueError("V3 requires commercial signed updates")
        from courtmon.signed_updates import validate_stream_manifest_url, validate_stream_build
        validate_stream_manifest_url(update_manifest,update_expected_stream)
        validate_stream_build(build)
        lines.append(f"UPDATE_EXPECTED_STREAM = {update_expected_stream!r}")
    if build is not None:
        lines.append(f"BUILD = {build}")
    return "\n".join(lines) + "\n"


def write_config(public_key=None, server=None, commercial=False, output=DEFAULT_OUTPUT, build=None,
                 update_public_key=None, update_manifest=None, personal_mobile_experiment=False, *, update_expected_stream=None):
    """Проверить параметры и атомарно записать generated override. Путь ключа - только к открытому PEM."""
    if commercial and not public_key:
        raise ValueError("коммерческая сборка требует --public-key")
    if commercial and not (server or "").strip():
        raise ValueError("коммерческая сборка требует --server с HTTPS-адресом")
    if public_key:
        try:
            pem = Path(public_key).read_bytes()
        except OSError as ex:
            raise ValueError(f"не удалось прочитать файл открытого ключа: {ex}") from ex
    else:
        pem = DEV_SERVER_PUBLIC_KEY_PEM
    pem = validate_public_key(pem, commercial=commercial)
    server = validate_server(DEV_DEFAULT_SERVER if server is None else server, commercial=commercial)
    update_pem, update_url = b"", ""
    if update_public_key or update_manifest:
        if not commercial or not update_public_key or not update_manifest:
            raise ValueError("Канал обновлений требует --commercial, --update-public-key и --update-manifest вместе")
        update_pem = validate_public_key(Path(update_public_key).read_bytes(), commercial=True)
        if update_pem == pem:
            raise ValueError("Ключ обновлений должен отличаться от ключа лицензий")
        update_url = validate_server(update_manifest, commercial=True)
        from courtmon.signed_updates import origin
        origin(update_url)
    if update_expected_stream is not None:
        from courtmon.signed_updates import validate_stream_manifest_url
        validate_stream_manifest_url(update_manifest,update_expected_stream)
    text = render(pem, server, build=build, commercial=commercial, update_pem=update_pem, update_manifest=update_url, personal_mobile_experiment=personal_mobile_experiment, update_expected_stream=update_expected_stream)
    output = Path(output)
    tmp = output.with_name(f".{output.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, output)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
    return output


def main(argv=None):
    # Windows CI/старый CP1252: сообщение о готовности не должно срывать сборку.
    try:
        sys.stdout.reconfigure(errors="backslashreplace")
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--public-key", help="путь к PEM открытого ключа Ed25519 сервера")
    parser.add_argument("--server", help="базовый адрес сервера лицензий")
    parser.add_argument("--commercial", action="store_true",
                        help="строгий режим: обязательны production-ключ и HTTPS-адрес")
    parser.add_argument("--update-public-key", help="отдельный открытый ключ Ed25519 подписи обновлений")
    parser.add_argument("--update-manifest", help="фиксированный HTTPS URL подписанного манифеста")
    parser.add_argument("--v3-channel",choices=("development","internal","beta","stable"),
                        help="явный V3 канал Windows x64; без него прежнее поведение")
    parser.add_argument("--experimental-personal-mobile", action="store_true", help="только изолированная тестовая сборка личной мобильной синхронизации; по умолчанию выключено")
    parser.add_argument("--build", type=int, help="необязательный номер BUILD для updater.current_build()")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        stream=("courtmonitor-commercial","windows","x64",args.v3_channel) if args.v3_channel is not None else None
        output = write_config(args.public_key, args.server, args.commercial, args.output, args.build, args.update_public_key, args.update_manifest, args.experimental_personal_mobile, update_expected_stream=stream)
    except (OSError, ValueError) as ex:
        parser.error(str(ex))
    print(f"Конфигурация клиента создана: {output} ({'commercial' if args.commercial else 'development'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
