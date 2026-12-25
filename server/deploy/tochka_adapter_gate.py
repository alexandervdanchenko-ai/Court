"""Review-only isolated Tochka adapter; local CLI preflight, no payment/routes."""
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import http.client
import json
import os
import re
import signal
import ssl
import stat
import sys
import threading
from urllib.parse import urlencode

HOST = "enter.tochka.com"
CUSTOMERS = "/uapi/open-banking/v1.0/customers"
RETAILERS = "/uapi/acquiring/v1.0/retailers"
SITE = "https://courtmonitor.ru"
UNIT = "court-tochka-preflight.service"
CREDENTIALS = "/run/credentials/" + UNIT
MAX_JSON = 1024 * 1024
MAX_JWT = 16384
JWT = re.compile(rb"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\Z")
IDENT = re.compile(r"[A-Za-z0-9_-]{1,64}\Z", re.ASCII)


class Rejected(ValueError):
    """Fixed safe code only (no provider response or credential)."""


class HttpRejected(Rejected):
    def __init__(self, status):
        super().__init__("HTTP_REJECTED")
        self.status = status


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Rejected("DUPLICATE_JSON_FIELD")
        result[key] = value
    return result


def _invalid_constant(_):
    raise Rejected("INVALID_JSON")


def _json(raw, limit):
    if not isinstance(raw, bytes) or len(raw) > limit:
        raise Rejected("INVALID_JSON")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                           parse_constant=_invalid_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise Rejected("INVALID_JSON") from None
    if not isinstance(value, dict):
        raise Rejected("INVALID_JSON")
    return value


def _identifier(value):
    return isinstance(value, str) and IDENT.fullmatch(value) is not None


@dataclass(frozen=True, repr=False)
class Credentials:
    token: bytes = field(repr=False)
    customer: str = field(repr=False)
    merchant: str = field(repr=False)
    ca_pem: bytes = field(repr=False)
    ca_sha256: str = field(repr=False)

    def validate(self):
        if (not isinstance(self.token, bytes) or not 0 < len(self.token) <= MAX_JWT
                or JWT.fullmatch(self.token) is None or self.token == b"sandbox.jwt.token"):
            raise Rejected("INVALID_TOKEN_FORMAT")
        if not all(_identifier(v) for v in (self.customer, self.merchant)):
            raise Rejected("INVALID_SELECTION")
        if (not isinstance(self.ca_sha256, str) or re.fullmatch(r"[a-f0-9]{64}", self.ca_sha256) is None
                or not isinstance(self.ca_pem, bytes) or not 0 < len(self.ca_pem) <= MAX_JSON
                or hashlib.sha256(self.ca_pem).hexdigest() != self.ca_sha256):
            raise Rejected("BANK_CA_PIN_MISMATCH")

    def __repr__(self):
        return "<Credentials redacted>"


def _dir_ok(fd, uid, private):
    s = os.fstat(fd)
    mode = stat.S_IMODE(s.st_mode)
    return (stat.S_ISDIR(s.st_mode) and s.st_uid in ((0, uid) if private else (0,))
            and (mode & (0o077 if private else 0o022)) == 0)


def _read_credential(fd, name, maximum, uid):
    handle = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd)
    try:
        s = os.fstat(handle)
        if (not stat.S_ISREG(s.st_mode) or s.st_uid not in (0, uid)
                or stat.S_IMODE(s.st_mode) not in (0o400, 0o600)
                or s.st_nlink != 1 or not 0 < s.st_size <= maximum):
            raise Rejected("UNSAFE_CREDENTIAL_METADATA")
        chunks = bytearray()
        while len(chunks) <= maximum:
            part = os.read(handle, min(65536, maximum + 1 - len(chunks)))
            if not part:
                break
            chunks.extend(part)
        if len(chunks) != s.st_size or len(chunks) > maximum:
            raise Rejected("UNSAFE_CREDENTIAL_LENGTH")
        return bytes(chunks)
    finally:
        os.close(handle)


def read_runtime_credentials():
    """Only systemd's service-specific copies; never reads root pending source."""
    if sys.platform != "linux" or os.getuid() != os.geteuid() or os.geteuid() == 0:
        raise Rejected("DEDICATED_NONROOT_LINUX_REQUIRED")
    import pwd
    uid = os.geteuid()
    if pwd.getpwuid(uid).pw_name != "court-tochka":
        raise Rejected("DEDICATED_USER_REQUIRED")
    if os.environ.get("CREDENTIALS_DIRECTORY") != CREDENTIALS:
        raise Rejected("WRONG_CREDENTIAL_DIRECTORY")
    if any(v for k, v in os.environ.items()
           if k.startswith("TOCHKA_") or k in ("SSLKEYLOGFILE", "SSL_CERT_FILE", "SSL_CERT_DIR")):
        raise Rejected("FORBIDDEN_ENV_OVERRIDE")
    # Open every directory relative to the preceding handle, reject symlinks.
    flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    try:
        if not _dir_ok(fd, uid, False):
            raise Rejected("UNSAFE_CREDENTIAL_DIRECTORY")
        for piece in ("run", "credentials", UNIT):
            child = os.open(piece, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            if not _dir_ok(fd, uid, piece == UNIT):
                raise Rejected("UNSAFE_CREDENTIAL_DIRECTORY")
        token = _read_credential(fd, "api-token", MAX_JWT, uid)
        selection = _json(_read_credential(fd, "selection", 4096, uid), 4096)
        pem = _read_credential(fd, "bank-ca", MAX_JSON, uid)
        pin = _read_credential(fd, "bank-ca-sha256", 65, uid).decode("ascii").removesuffix("\n")
        if set(selection) != {"customerCode", "merchantId"}:
            raise Rejected("INVALID_SELECTION")
        value = Credentials(token, selection["customerCode"], selection["merchantId"],
                            pem, pin)
        value.validate()
        return value
    finally:
        os.close(fd)


def bank_context(credentials):
    credentials.validate()
    # Do NOT use create_default_context / system CA / SSLKEYLOGFILE.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_verify_locations(cadata=credentials.ca_pem.decode("ascii"))
    return ctx


@contextmanager
def _deadline():
    # One-shot standalone process only; no worker-thread signal mutations.
    if threading.current_thread() is not threading.main_thread():
        raise Rejected("SINGLE_PROCESS_DIAGNOSTIC_REQUIRED")
    if signal.getitimer(signal.ITIMER_REAL) != (0.0, 0.0):
        raise Rejected("EXISTING_DEADLINE")
    previous = signal.getsignal(signal.SIGALRM)
    def expired(_signum, _frame):
        raise TimeoutError()
    signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, 20.0)
        yield
    finally:
        try:
            signal.setitimer(signal.ITIMER_REAL, 0.0)
        finally:
            signal.signal(signal.SIGALRM, previous)


def _get(credentials, path, *, connection_factory=http.client.HTTPSConnection):
    """Only exact customer list or exact configured Business-specific retailers."""
    credentials.validate()
    expected = RETAILERS + "?" + urlencode({"customerCode": credentials.customer})
    if path not in (CUSTOMERS, expected):
        raise Rejected("UNAPPROVED_API_PATH")
    ctx = bank_context(credentials)
    # Direct connection, no proxy environment use, redirect handler or retry.
    with _deadline():
        conn = connection_factory(HOST, 443, timeout=8, context=ctx)
        try:
            conn.set_debuglevel(0)
            conn.request("GET", path, headers={
                "Authorization": "Bearer " + credentials.token.decode("ascii"),
                "Accept": "application/json",
                "Connection": "close",
            })
            resp = conn.getresponse()
            try:
                status = resp.status
                if type(status) is not int or not 100 <= status <= 599:
                    raise Rejected("INVALID_STATUS")
                if status != 200:
                    raise HttpRejected(status)
                if resp.headers.get_content_type() != "application/json":
                    raise Rejected("INVALID_CONTENT_TYPE")
                data = resp.read(MAX_JSON + 1)
                return _json(data, MAX_JSON)
            finally:
                resp.close()
        finally:
            conn.close()


def _rows(value, collection):
    data = value.get("Data")
    rows = data.get(collection) if isinstance(data, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise Rejected("INVALID_PROVIDER_SCHEMA")
    return rows


def _confirm_business(value, credentials):
    rows = _rows(value, "Customer")
    candidates = [row for row in rows if row.get("customerCode") == credentials.customer]
    if len(candidates) != 1 or candidates[0].get("customerType") != "Business":
        raise Rejected("BUSINESS_NOT_UNIQUE")


def _confirm_retailer(value, credentials):
    rows = _rows(value, "Retailer")
    candidates = [row for row in rows if row.get("merchantId") == credentials.merchant]
    if len(candidates) != 1:
        raise Rejected("RETAILER_NOT_UNIQUE")
    row = candidates[0]
    modes = row.get("paymentModes")
    if (row.get("status") != "REG" or row.get("isActive") is not True
            or row.get("url") != SITE or not isinstance(modes, list)
            or not all(isinstance(mode, str) for mode in modes)
            or "sbp" not in modes or row.get("cashbox") != "digitalKassaTochka"):
        raise Rejected("RETAILER_CAPABILITY_UNCONFIRMED")


def check_read_only_capabilities(credentials, *, connection_factory=http.client.HTTPSConnection):
    """Not a route or CLI mode; future separately approved one-shot use only.

    GET customers once; only after exact unique Business match GET scoped
    retailers once. Return only fixed booleans/status, never IDs or JSON.
    This does NOT establish receipt success or production readiness.
    """
    health = {"business_confirmed": False, "retailer_configuration_confirmed": False,
              "receipt_proven": False, "payment_ready": False,
              "stage": "customers", "http_status": None}
    try:
        customers = _get(credentials, CUSTOMERS, connection_factory=connection_factory)
        health["http_status"] = 200
        _confirm_business(customers, credentials)
        health["business_confirmed"] = True
        health["stage"] = "retailers"
        health["http_status"] = None
        path = RETAILERS + "?" + urlencode({"customerCode": credentials.customer})
        retailers = _get(credentials, path, connection_factory=connection_factory)
        health["http_status"] = 200
        _confirm_retailer(retailers, credentials)
        health["retailer_configuration_confirmed"] = True
        health["stage"] = "read_only_complete"
    except HttpRejected as exc:
        health["http_status"] = exc.status
    except Exception:
        # Never stringify raw error, response body, headers, origins or IDs.
        pass
    return health


def main():
    # Even installed review module offers no CLI network mode.
    ready = False
    try:
        if sys.argv[1:] == ["--check"]:
            bank_context(read_runtime_credentials())
            ready = True
    except Exception:
        pass
    print(json.dumps({"local_preflight_ready": ready, "network_used": False,
                      "payment_ready": False}, separators=(",", ":")))
    return 0 if ready else 2


if __name__ == "__main__":
    raise SystemExit(main())
