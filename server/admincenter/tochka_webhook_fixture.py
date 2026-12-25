"""Source-only, deliberately synthetic WSGI acceptance harness, NOT a bank route."""
from dataclasses import dataclass
import hashlib
import hmac
import json
import re
from threading import Lock

from .tochka_contract import (
    PUBLIC_KEY, MAX_JWT, ExpectedOrder, TochkaError, verify_notice_hint,
    get_payment_candidate, _unb64, _ID,
)

PATH = "/_fixture/tochka/webhook"
_HEX = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_MAX_KEY_LIFETIME = 7 * 86400
_MAX_OVERLAP = 86400
# No issuer/audience constants are documented for the OpenAPI webhook.
# The separate API bearer JWT's iss/sub are NOT webhook identity.
# Authenticity here is the approved RSA key plus signed order binding.


def fingerprint(jwk):
    """RFC7638 SHA256 thumbprint in hex, for independent operator approval."""
    if type(jwk) is not dict or set(jwk) - {"kty","n","e","alg","use","key_ops","kid"}:
        raise TochkaError("Invalid public key")
    if (jwk.get("kty") != "RSA" or jwk.get("alg","RS256") != "RS256"
            or jwk.get("use","sig") != "sig" or jwk.get("key_ops",["verify"]) != ["verify"]
            or ("kid" in jwk and (not isinstance(jwk["kid"],str) or not _ID.fullmatch(jwk["kid"])))):
        raise TochkaError("Invalid public key")
    try:
        n, e = (_unb64(jwk[k].encode("ascii")) for k in ("n","e"))
        if (not n or not e or n[0]==0 or e[0]==0 or
                not 2048 <= int.from_bytes(n,"big").bit_length() <= 8192
                or int.from_bytes(e,"big") != 65537):
            raise ValueError()
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeError):
        raise TochkaError("Invalid public key") from None
    return hashlib.sha256(json.dumps({k:jwk[k] for k in ("e","kty","n")},
                                     sort_keys=True,separators=(",",":")).encode("ascii")).hexdigest()


@dataclass(frozen=True)
class ApprovedKey:
    """Immutable synthetic pin; provenance field is not a trusted fetch receipt.

    Live operator must fetch independently from the exact PUBLIC_KEY URL over
    verified TLS, rejecting redirects, validate JWK and approve its fingerprint.
    Never auto-approve a new key after a failing request.
    """
    public_json: str
    approved_thumbprint: str
    provenance_url: str
    valid_from: int
    expires_at: int

    def jwk(self):
        if (self.provenance_url != PUBLIC_KEY or type(self.public_json) is not str
                or len(self.public_json) > 2000
                or type(self.approved_thumbprint) is not str
                or not _HEX.fullmatch(self.approved_thumbprint)):
            raise TochkaError("Invalid key pin")
        from .tochka_contract import _parse_json
        jwk = _parse_json(self.public_json.encode("utf-8"))
        if not hmac.compare_digest(fingerprint(jwk),self.approved_thumbprint):
            raise TochkaError("Key pin mismatch")
        if (type(self.valid_from) is not int or type(self.expires_at) is not int
                or not 0 <= self.valid_from < self.expires_at
                or self.expires_at - self.valid_from > _MAX_KEY_LIFETIME):
            raise TochkaError("Invalid rotation interval")
        return jwk


@dataclass(frozen=True)
class KeyRing:
    keys: tuple

    def active(self, now):
        if type(now) is not int or type(self.keys) is not tuple or not 1 <= len(self.keys) <= 2:
            raise TochkaError("Keyring unavailable")
        if not all(type(k) is ApprovedKey for k in self.keys):
            raise TochkaError("Keyring unavailable")
        ordered = sorted(self.keys,key=lambda x:x.valid_from)
        checked = [(k,k.jwk()) for k in ordered]
        if len(ordered)==2:
            a,b=ordered
            if (a.approved_thumbprint == b.approved_thumbprint or
                    a.valid_from >= b.valid_from or a.expires_at >= b.expires_at
                    or a.expires_at - b.valid_from > _MAX_OVERLAP):
                raise TochkaError("Invalid key rotation")
        keys = [jwk for k,jwk in checked if k.valid_from <= now < k.expires_at]
        if not keys:
            raise TochkaError("No current pin")
        return keys

    def verify(self, raw, expected, now):
        # No request-controlled URL, fetch, refresh, key addition or grace.
        # With no kid the approved overlap can be tried; exactly one may match.
        successes=[]
        for key in self.active(now):
            try:
                successes.append(verify_notice_hint(raw,key,expected))
            except TochkaError:
                pass
        if len(successes)!=1:
            raise TochkaError("Invalid signed notice")
        return successes[0]


@dataclass(frozen=True)
class FixtureConfig:
    enabled: bool = False
    expected: ExpectedOrder | None = None
    ring: KeyRing | None = None

    def ready(self, now):
        e=self.expected
        if (self.enabled is not True or type(e) is not ExpectedOrder
                or e.customer_code != "1234567ab" or e.merchant_id != "200000000001097"
                or not all(v.startswith("synthetic-") for v in (e.order_id,e.operation_id))
                or type(self.ring) is not KeyRing):
            return False
        try:
            self.ring.active(now)
        except (TochkaError, TypeError, ValueError, UnicodeError):
            return False
        return True


class FixtureReadback:
    """Independent, process-memory fixed GET response, NOT an authenticated GET.

    Does not implement a provider, accept a bearer token, store receipt data or
    make a socket call. The immutable operation ID originates in saved config.
    """
    def __init__(self, expected, response_json):
        self._expected=expected
        self._response_json=response_json
        self.calls=0

    def fetch(self, expected):
        if type(expected) is not ExpectedOrder or expected != self._expected:
            raise TochkaError("Unknown fixture order")
        self.calls+=1
        from .tochka_contract import _parse_json
        return _parse_json(self._response_json)


class FixtureWebhook:
    """Only direct WSGI unit tests; do not mount on a public server.

    No durable ack, credit, license, fiscal proof, real DB, logger or server.
    Simulates a bounded in-flight reconciliation lock, never permanent dedup.
    """
    def __init__(self, config=None, readback=None, *, now=0):
        self._config=config if type(config) is FixtureConfig else FixtureConfig()
        self._readback=readback
        self._now=now
        self._lock=Lock()

    @staticmethod
    def _reply(start_response, status):
        start_response(status, [("Content-Type","text/plain"),("Content-Length","0"),
                                ("Cache-Control","no-store")])
        return [b""]

    def __call__(self, env, start_response):
        reply=lambda status:self._reply(start_response,status)
        cfg=self._config
        if (not cfg.ready(self._now) or type(self._readback) is not FixtureReadback
                or self._readback._expected != cfg.expected
                or env.get("PATH_INFO") != PATH or env.get("SCRIPT_NAME","")
                or env.get("QUERY_STRING","") or env.get("wsgi.url_scheme") != "https"
                or env.get("HTTP_HOST") != "fixture.invalid"):
            return reply("404 Not Found")
        if env.get("REQUEST_METHOD") != "POST":
            return reply("405 Method Not Allowed")
        if env.get("CONTENT_TYPE") not in ("text/plain","text/plain; charset=utf-8"):
            return reply("415 Unsupported Media Type")
        if env.get("HTTP_TRANSFER_ENCODING") or env.get("HTTP_CONTENT_ENCODING"):
            return reply("400 Bad Request")
        length=env.get("CONTENT_LENGTH")
        if type(length) is not str or not re.fullmatch(r"[1-9][0-9]{0,4}",length,re.ASCII):
            return reply("400 Bad Request")
        length=int(length)
        if length>MAX_JWT:
            return reply("413 Payload Too Large")
        try:
            raw=env["wsgi.input"].read(length)
            if type(raw) is not bytes or len(raw)!=length:
                return reply("400 Bad Request")
            hint=cfg.ring.verify(raw,cfg.expected,self._now)
        except (TochkaError,ValueError,TypeError,KeyError,OSError,AttributeError):
            return reply("400 Bad Request")
        # No raw JWT, headers, payload or identifiers logged or returned.
        # A concurrent replay is not ACKed before work is complete: retry.
        if not self._lock.acquire(blocking=False):
            return reply("503 Service Unavailable")
        try:
            result=self._readback.fetch(cfg.expected)
            # Even a successfully verified webhook can't substitute for GET.
            # Only normalized fixture candidates may be observed; no credit.
            candidate=get_payment_candidate(result,cfg.expected)
            if (hint.decision != "reconcile_required" or
                    not all(x.startswith("synthetic-") for x in
                            (candidate.payment_id,candidate.transaction_id,candidate.approval_id))):
                return reply("409 Conflict")
            return reply("200 OK")
        except (TochkaError,ValueError,TypeError,KeyError,OSError):
            return reply("503 Service Unavailable")
        finally:
            self._lock.release()
