"""Manual one-time Windows owner signer initializer; never run from CI/build.

First create %LOCALAPPDATA%\\CourtMonitorSigning in the current owner's profile.
In Windows Security/Advanced disable inheritance and allow only this owner
and SYSTEM. The tool checks the real owner/ACL and does not change it.
Keep a separately encrypted-key backup under owner control, and the passphrase
separately. Never copy a private key to the project, VPS, Git or chat.
"""
import argparse
import hashlib
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.packaging.owner_update_signing import (
    PUBLIC_NAME, hidden_passphrase, owner_directory, owner_private_path, _verify_acl,
)


def export_public(private_path, public_path, password):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    raw = private_path.read_bytes()
    if not raw.startswith(b"-----BEGIN " + b"ENCRYPTED PRIVATE KEY-----"):
        raise ValueError("An encrypted PKCS#8 private key is required.")
    key = serialization.load_pem_private_key(raw, password=password)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("An Ed25519 update key is required.")
    pub = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    # No overwrite, including a different preexisting public key.
    with public_path.open("xb") as file:
        file.write(pub)
        file.flush()
        os.fsync(file.fileno())
    return hashlib.sha256(pub).hexdigest()


def create_encrypted(private_path, password):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.generate()
    raw = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.BestAvailableEncryption(password))
    # No temp plaintext file and no overwrite of a recoverable existing key.
    fd = os.open(private_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as file:
        file.write(raw)
        file.flush()
        os.fsync(file.fileno())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export-public", action="store_true",
                        help="Recover the public PEM from an existing encrypted private key; no new key.")
    args = parser.parse_args(argv)
    try:
        folder = owner_directory()
        private = owner_private_path(must_exist=args.export_public)
        public = folder / PUBLIC_NAME
        if public.exists() or public.is_symlink():
            raise ValueError("Move the existing public PEM aside before exporting.")
        if not args.export_public:
            if private.exists() or private.is_symlink():
                raise ValueError("An existing private key will not be overwritten.")
            password = hidden_passphrase(confirm=True)
            create_encrypted(private, password)
            # If any subsequent step fails, retain encrypted key for recovery.
            _verify_acl(private, directory=False)
        else:
            password = hidden_passphrase()
        fingerprint = export_public(private, public, password)
    except (OSError, RuntimeError, ValueError, TypeError, EOFError, KeyboardInterrupt):
        parser.error("Owner key setup refused. Check protected local ACL, hidden terminal, and existing files.")
    print("Public PEM only:", public)
    print("SHA256 of canonical public PEM:", fingerprint)
    print("Keep the encrypted private key and its offline backup outside the project.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
