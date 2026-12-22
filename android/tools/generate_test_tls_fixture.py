"""Создаёт ТОЛЬКО тестовый EC keypair для JVM/Android loopback TLS.

Не используется приложением в production. SAN намеренно отсутствует: тесты доказывают,
что локальный DHCP hostname заменяется проверкой SPKI, но не date/chain/serverAuth.
"""
from datetime import datetime, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

OUTPUT = Path(__file__).resolve().parent.parent / "app" / "src" / "androidTest" / "assets" / "test_tls"


def main():
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "CourtMonitor test fixture only"),
        x509.NameAttribute(NameOID.COMMON_NAME, "Android loopback test (not production)"),
    ])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(0x434D414E44524F4944544C53)
        .not_valid_before(datetime(2026, 1, 1, tzinfo=timezone.utc))
        .not_valid_after(datetime(2036, 1, 1, tzinfo=timezone.utc))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=False,
                crl_sign=False, encipher_only=None, decipher_only=None,
            ),
            critical=True,
        )
        .sign(key, hashes.SHA256())
    )
    without_server_auth = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(0x434D414E44524F49444E4F4554)
        .not_valid_before(datetime(2026, 1, 1, tzinfo=timezone.utc))
        .not_valid_after(datetime(2036, 1, 1, tzinfo=timezone.utc))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "test_server_cert.der").write_bytes(certificate.public_bytes(serialization.Encoding.DER))
    (OUTPUT / "test_no_server_auth_cert.der").write_bytes(
        without_server_auth.public_bytes(serialization.Encoding.DER),
    )
    (OUTPUT / "test_server_key_pkcs8.der").write_bytes(key.private_bytes(
        serialization.Encoding.DER,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ))
    spki = certificate.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    digest = hashes.Hash(hashes.SHA256())
    digest.update(spki)
    print(f"Test-only TLS fixture written; SPKI SHA-256: {digest.finalize().hex()}")


if __name__ == "__main__":
    main()
