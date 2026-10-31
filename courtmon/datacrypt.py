"""Шифрование файлов данных на диске (AES-256-GCM).

ВАЖНО. По умолчанию ВЫКЛЮЧЕНО и не меняет поведение программы. Пока в настройках нет «data_encryption» = «1»,
ни один файл не преобразуется, ничего не читается и не пишется этим модулем. Включение - только явной командой
(enable), которая СНАЧАЛА делает резервную копию и выполняет ОБРАТИМОЕ преобразование (есть disable).

Назначение: файлы фирмы на диске (база, скачанные судебные акты, журнал синхронизации) нельзя прочитать в обход
программы (копия файла у постороннего бесполезна), но сама фирма-владелец через программу доступ сохраняет -
в том числе при блокировке за неоплату (просмотр и выгрузка остаются).

Ключ шифрования выводится из трёх частей (HKDF-SHA256):
  1) секрет из ключа активации лицензии (license_key) - привязка к конкретной фирме;
  2) привязка к компьютеру (install_id + отпечаток машины) - копия файла на другом компьютере не открывается;
  3) серверная доля секрета (необязательная) - место предусмотрено: если фирма заводит серверную долю, без неё
     файлы не расшифровать даже при наличии ключа активации и того же компьютера. По умолчанию доля пустая.

Пароли и токены шифруются отдельно - через Windows DPAPI (courtmon/secretstore.py). Этот модуль их не трогает.
"""
import os
import secrets as _secrets
from pathlib import Path

MAGIC = b"CMENC1\x00"          # признак зашифрованного файла программы (версия формата 1)
SETTING_ON = "data_encryption"  # главный выключатель (по умолчанию «0»)
SETTING_SALT = "data_encryption_salt"       # соль HKDF (создаётся при включении, не секрет)
SETTING_SRV = "data_encryption_server_share"  # серверная доля секрета (необязательная), hex
NONCE_LEN = 12


def enabled(db) -> bool:
    return (db.get_setting(SETTING_ON, "0") or "0") == "1"


# ----------------------------------------------------------------- вывод ключа
def _machine_fingerprint() -> bytes:
    """Стабильный отпечаток компьютера. На Windows - MachineGuid реестра; иначе - узел/платформа."""
    try:
        if os.name == "nt":
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as k:
                guid, _ = winreg.QueryValueEx(k, "MachineGuid")
                return str(guid).encode("utf-8")
    except Exception:  # noqa
        pass
    import platform
    return (platform.node() + "|" + platform.system()).encode("utf-8")


def _salt(db) -> bytes:
    s = db.get_setting(SETTING_SALT, "") or ""
    if not s:
        s = _secrets.token_hex(16)
        db.set_setting(SETTING_SALT, s)
    return bytes.fromhex(s)


def derive_key(db) -> bytes:
    """32-байтовый ключ AES-256 из ключа активации + привязки к компьютеру + серверной доли."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    from . import license as LIC
    license_secret = (db.get_setting(LIC.SETTING_KEY, "") or "").encode("utf-8")
    machine = LIC.install_id(db).encode("utf-8") + b"|" + _machine_fingerprint()
    server_share = bytes.fromhex(db.get_setting(SETTING_SRV, "") or "")   # по умолчанию пусто
    ikm = license_secret + b"\x1f" + machine + b"\x1f" + server_share
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=_salt(db), info=b"CourtMonitor data-at-rest v1")
    return hkdf.derive(ikm)


# ----------------------------------------------------------------- шифрование файла
def is_encrypted(path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def encrypt_bytes(key: bytes, data: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(NONCE_LEN)
    ct = AESGCM(key).encrypt(nonce, data, None)
    return MAGIC + nonce + ct


def decrypt_bytes(key: bytes, blob: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if blob[:len(MAGIC)] != MAGIC:
        raise ValueError("файл не зашифрован программой")
    nonce = blob[len(MAGIC):len(MAGIC) + NONCE_LEN]
    ct = blob[len(MAGIC) + NONCE_LEN:]
    return AESGCM(key).decrypt(nonce, ct, None)


def encrypt_file(db, path) -> bool:
    """Зашифровать файл на месте (через временный файл и атомарную замену). Уже зашифрованный - пропускается."""
    path = Path(path)
    if not path.exists() or is_encrypted(path):
        return False
    key = derive_key(db)
    data = path.read_bytes()
    tmp = path.with_suffix(path.suffix + ".enc-tmp")
    tmp.write_bytes(encrypt_bytes(key, data))
    os.replace(tmp, path)
    return True


def decrypt_file(db, path) -> bool:
    """Расшифровать файл на месте. Незашифрованный - пропускается."""
    path = Path(path)
    if not path.exists() or not is_encrypted(path):
        return False
    key = derive_key(db)
    data = decrypt_bytes(key, path.read_bytes())
    tmp = path.with_suffix(path.suffix + ".dec-tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return True


# ----------------------------------------------------------------- набор файлов данных фирмы
def data_files(db):
    """Файлы данных фирмы на диске: скачанные акты и журнал синхронизации. Живая база НЕ входит (см. README)."""
    from .paths import cases_root, app_dir
    files = []
    root = cases_root()
    if root.exists():
        for p in root.rglob("*"):
            if p.is_file() and not p.name.endswith((".enc-tmp", ".dec-tmp")):
                files.append(p)
    sync_log = app_dir() / "sync" / "journal.jsonl"
    if sync_log.exists():
        files.append(sync_log)
    return files


def enable(db):
    """Включить шифрование файлов данных. СНАЧАЛА резервная копия базы, затем обратимое преобразование файлов.
    Возвращает (число зашифрованных файлов, путь к резервной копии)."""
    from . import backup
    copy = backup.make_backup(backup.backup_dir(db), note="перед_шифрованием")
    _salt(db)                      # зафиксировать соль до преобразования
    n = 0
    for p in data_files(db):
        try:
            if encrypt_file(db, p):
                n += 1
        except Exception:  # noqa - сбой на одном файле не должен прерывать остальные
            pass
    db.set_setting(SETTING_ON, "1")
    return n, copy


def disable(db):
    """Выключить шифрование: расшифровать все файлы данных обратно. Возвращает число расшифрованных файлов."""
    n = 0
    for p in data_files(db):
        try:
            if decrypt_file(db, p):
                n += 1
        except Exception:  # noqa
            pass
    db.set_setting(SETTING_ON, "0")
    return n
