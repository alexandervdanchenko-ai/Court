"""Local synthetic-only TLS account issuer for an isolated SOURCE preview.

Not a deployment server. No production config, payments, mail, relay or admin
routes; bind literally to 127.0.0.1 and never expose register endpoints.
"""
import argparse
from datetime import datetime, timedelta, timezone
import getpass
import ipaddress
from pathlib import Path
import ssl
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))
HOST = "127.0.0.1"
PORT = 19443
SERVER = f"https://{HOST}:{PORT}"
EMAIL = "preview@example.invalid"
ROUTES = frozenset(("/api/account/desktop/login", "/api/account/desktop/lease",
                    "/api/account/desktop/revoke", "/api/account/desktop/release"))


def create_tls():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
    now = datetime.now(timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "CourtMonitor ephemeral preview CA")])
    leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOST)])

    def builder(subject, issuer, key):
        return (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(hours=12)))

    ca = (builder(ca_name, ca_name, ca_key)
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                       data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                       crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
          .sign(ca_key, hashes.SHA256()))
    leaf = (builder(leaf_name, ca_name, leaf_key)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=True,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                         crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(HOST))]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    ca_pem = ca.public_bytes(serialization.Encoding.PEM)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    # Leaf key is needed by SSLContext.load_cert_chain only. Delete temporary
    # key immediately after reading it; CA signing key never leaves memory.
    with tempfile.TemporaryDirectory(prefix="courtmon-preview-tls-") as tmp:
        cert_path, key_path = Path(tmp)/"leaf.pem", Path(tmp)/"leaf-key.pem"
        cert_path.write_bytes(leaf.public_bytes(serialization.Encoding.PEM) + ca_pem)
        with key_path.open("xb") as f:
            f.write(leaf_key.private_bytes(serialization.Encoding.PEM,
                                          serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        ctx.load_cert_chain(str(cert_path), str(key_path))
    return ctx, ca_pem


def account_app(db_path, password):
    """Actual account service and ordinary license signer, synthetic account only."""
    from flask import Flask
    from admincenter.storage import Storage
    from admincenter.accounts import register_accounts
    app = Flask("courtmon_local_preview")
    st = Storage(db_path)
    sent = []
    app.config["PUBLIC_BASE_URL"] = SERVER

    @app.teardown_appcontext
    def close_db(_error):
        st.close_current()

    register_accounts(app, st, mailer=lambda *args: sent.append(args))
    with app.test_client() as client:
        if client.post("/api/account/register", json={"email": EMAIL}).status_code != 202 or not sent:
            raise RuntimeError("Synthetic account registration failed.")
        if client.post("/api/account/verify", json={"token": sent[-1][2], "password": password}).status_code != 200:
            raise RuntimeError("Synthetic account verification failed.")
    sent.clear()
    return app


def desktop_only(app):
    """Externally visible paths only; all other account routes denied before Flask."""
    def wrapped(environ, start_response):
        ok = (environ.get("REMOTE_ADDR") == HOST and environ.get("HTTP_HOST") == f"{HOST}:{PORT}"
              and environ.get("wsgi.url_scheme") == "https"
              and environ.get("REQUEST_METHOD") == "POST"
              and environ.get("PATH_INFO") in ROUTES and not environ.get("QUERY_STRING"))
        if not ok:
            start_response("404 Not Found", [("Content-Type","application/json"), ("Content-Length","2"), ("Cache-Control","no-store")])
            return [b'{}']
        return app(environ, start_response)
    return wrapped


def main(argv=None):
    parser = argparse.ArgumentParser(description="Local synthetic issuer; isolated source checkout only.")
    parser.add_argument("--confirm-new-isolated-checkout", action="store_true")
    args = parser.parse_args(argv)
    if not args.confirm_new_isolated_checkout:
        parser.error("Use a NEW isolated checkout, not the release build checkout.")
    from courtmon import build_config as cfg
    target = ROOT / "courtmon" / "_build.py"
    if cfg.COMMERCIAL_BUILD or target.exists() or target.is_symlink():
        raise RuntimeError("Generated configuration already exists. Refuse overwrite.")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from admincenter import keys
    from tools.packaging.generate_build_config import render
    from werkzeug.serving import make_server, WSGIRequestHandler
    password = getpass.getpass("Choose a NEW synthetic preview password (12+ characters): ")
    if len(password) < 12 or len(password) > 128:
        raise RuntimeError("Synthetic password length invalid.")
    signing_key = Ed25519PrivateKey.generate()
    pub = signing_key.public_key().public_bytes(serialization.Encoding.PEM,
                                                serialization.PublicFormat.SubjectPublicKeyInfo)
    tls, ca = create_tls()
    # This isolated process has no production signing key or env key lookup.
    # Real Accounts.desktop_lease -> KEYS.sign_license -> ephemeral signer.
    keys.load_private = lambda: signing_key
    config_text = render(pub, SERVER, commercial=True, local_preview_ca=ca)

    class Quiet(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):
            pass

    with tempfile.TemporaryDirectory(prefix="courtmon-preview-issuer-") as directory:
        app = account_app(Path(directory) / "synthetic.db", password)
        del password
        server = make_server(HOST, PORT, desktop_only(app), threaded=False, ssl_context=tls,
                             request_handler=Quiet)
        try:
            # Generated config contains public key/CA only, exclusive create.
            with target.open("x", encoding="utf-8") as f:
                f.write(config_text)
            print("Synthetic preview issuer ready:", SERVER, "Account:", EMAIL, flush=True)
            print("Keep this process running; launch local_preview_ui.py from this isolated checkout.", flush=True)
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            # Do not silently remove/rewrite configuration. The expired preview
            # checkout is disposable and cannot yield a release installer.


if __name__ == "__main__":
    main()
