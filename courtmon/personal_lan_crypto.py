"""Pure session-local LAN crypto extracted from verified sidecar primitives.

No account, license, journal, profile, network client or persistent keys.
"""
import hashlib
import json
import os
import re
import secrets
import ssl
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

MAX_BYTES = 4 * 1024 * 1024
NODE = re.compile(r"[A-Za-z0-9_-]{3,40}")

class MobileError(RuntimeError):
    pass


def _seal(key,node,record,obj):
    data=json.dumps(obj,ensure_ascii=False,separators=(",",":")).encode()
    if len(data)>MAX_BYTES:
        raise MobileError("Снимок слишком большой; данные не отправлены.")
    nonce=secrets.token_bytes(12)
    return nonce+AESGCM(key).encrypt(nonce,data,f"courtmon-personal/3|{node}|{record}".encode("ascii"))


def decrypt_snapshot(key,node,upload_id,blob):
    """Reference receiver for synthetic interoperability tests; authenticate before JSON."""
    if len(blob)>MAX_BYTES+28 or len(blob)<28 or not NODE.fullmatch(node):
        raise MobileError("Некорректный снимок.")
    try:
        if str(uuid.UUID(upload_id))!=upload_id:
            raise ValueError()
        obj=json.loads(AESGCM(key).decrypt(blob[:12],blob[12:],f"courtmon-personal/3|{node}|{upload_id}".encode("ascii")))
        if (not isinstance(obj,dict) or obj.get("v")!=3 or obj.get("node")!=node or obj.get("upload_id")!=upload_id
                or not isinstance(obj.get("cases"),list) or type(obj.get("generated")) is not int):
            raise ValueError()
        return obj
    except Exception:
        raise MobileError("Снимок не прошёл проверку подлинности.") from None


@dataclass(frozen=True)
class Identity:
    certificate_pem: str
    private_key_pem: str = field(repr=False)
    spki_sha256: str

    @property
    def certificate(self):
        return x509.load_pem_x509_certificate(self.certificate_pem.encode("ascii"))

    def ssl_context(self):
        """Загрузить ключ в OpenSSL; расшифрованные runtime-файлы сразу удаляются."""
        directory = None
        cert_path = key_path = None
        try:
            directory = Path(tempfile.mkdtemp(prefix="courtmon-wifi-tls-"))
            cert_path = directory / "cert.pem"
            key_path = directory / "key.pem"
            for path, text in ((cert_path, self.certificate_pem), (key_path, self.private_key_pem)):
                fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w", encoding="ascii") as stream:
                    stream.write(text)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.options |= ssl.OP_NO_COMPRESSION
            context.load_cert_chain(str(cert_path), str(key_path))
            return context
        finally:
            for path in (key_path, cert_path):
                if path is not None:
                    try:
                        path.unlink()
                    except OSError:
                        pass
            if directory is not None:
                try:
                    directory.rmdir()
                except OSError:
                    pass


def create_identity():
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "CourtMonitor")])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=False,
                crl_sign=False, encipher_only=False, decipher_only=False,
            ), critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("CourtMonitor")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    cert_pem = certificate.public_bytes(serialization.Encoding.PEM).decode("ascii")
    spki = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return Identity(cert_pem, private_pem, hashlib.sha256(spki).hexdigest())

