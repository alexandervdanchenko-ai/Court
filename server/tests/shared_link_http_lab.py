"""Private Flask test client only. No application import hook or network bootstrap.

Session provisioning and challenge delivery are out of band in the test process.
One outstanding challenge per binding. Fresh requests may retry a logical change.
"""
import json
import re
import secrets
import sqlite3
from hashlib import sha256
from threading import Lock

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from flask import Flask, request
from werkzeug.exceptions import BadRequest, RequestEntityTooLarge

from admincenter import relay, web_auth
from admincenter.keys import canonical
from admincenter.mobile_authority import Unavailable, _MOBILE
from admincenter.shared_link_sync import Conflict, ResponseTooLarge

PATH = "/_lab/v1/shared-links"
DEVICE = "X-CourtMon-Install-Id"
PROOF = "X-Lab-Signature"
LIMIT = 8192


def binding(token, device):
    return sha256(canonical([token, device])).digest()


def message(scope, body):
    return b"link-lab/1 POST " + PATH.encode() + b"\0" + scope + body


class LinkHTTP:
    def __init__(self, service, clock, *, enabled=False):
        self._service = service
        self._clock = clock
        self._enabled = enabled is True
        self._permit = object()
        self._channels = {}
        self._pending = {}
        self._lock = Lock()
        self._sign = Ed25519PrivateKey.generate()
        self.public = self._sign.public_key()
        self._rate = relay._RateLimiter()
        app = Flask(__name__, static_folder=None)
        app.testing = True
        app.config["MAX_CONTENT_LENGTH"] = LIMIT
        app.after_request(relay.no_cache)
        if self._enabled:
            app.add_url_rule(PATH, view_func=self._handle, methods=["POST"],
                             provide_automatic_options=False)
        self.client = app.test_client(use_cookies=False)
        self.client.environ_base["lab.permit"] = self._permit

    def provision(self, token, device):
        if not self._enabled:
            raise Unavailable()
        key, exchange = self._service.channel(token, device)
        private = Ed25519PrivateKey.generate()
        scope = binding(token, device)
        with self._lock:
            self._channels[scope] = private.public_key(), exchange
            self._pending.pop(scope, None)
        return key, private

    def challenge(self, scope):
        with self._lock:
            if scope not in self._channels:
                raise Unavailable()
            nonce = secrets.token_hex(16)
            self._pending[scope] = (nonce, self._clock())
            return nonce

    def _handle(self):
        if request.environ.get("lab.permit") is not self._permit:
            return "", 404
        if request.query_string or "Cookie" in request.headers or "Origin" in request.headers:
            return "", 400
        if request.content_type != "application/json" or "Content-Encoding" in request.headers:
            return "", 415
        if request.content_length is None or "Transfer-Encoding" in request.headers:
            return "", 400
        if request.content_length > LIMIT:
            return "", 413
        header = request.headers.get("Authorization", "")
        device = request.headers.get(DEVICE, "")
        if len(header) > 100 or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", device):
            return "", 401
        raw = web_auth.bearer_token()
        if not raw and header.startswith("Bearer ") and _MOBILE.fullmatch(header[7:]):
            raw = header[7:]
        if not raw:
            return "", 401
        scope = binding(raw, device)
        with self._lock:
            channel = self._channels.get(scope)
        if not channel:
            return "", 403
        public, exchange = channel
        try:
            self._rate.check(device, request.content_length, relay.RATE_REQUESTS, relay.RATE_BYTES)
            body = request.get_data(cache=False)
            proof = request.headers.get(PROOF, "")
            if not re.fullmatch("[0-9a-f]{128}", proof):
                return "", 403
            signed = message(scope, body)
            public.verify(bytes.fromhex(proof), signed)
            data = json.loads(body.decode("utf-8"))
            # Canonical bytes also reject duplicate keys and trailing data.
            if (type(data) is not dict or set(data) != {"nonce", "packet"}
                    or type(data["packet"]) is not str or type(data["nonce"]) is not str
                    or not re.fullmatch("[0-9a-f]{32}", data["nonce"]) or canonical(data) != body):
                return "", 400
            with self._lock:
                pending = self._pending.get(scope)
                if (self._channels.get(scope) is not channel or not pending
                        or pending[0] != data["nonce"]):
                    return "", 409
                del self._pending[scope]
                if not 0 <= self._clock() - pending[1] < 60:
                    return "", 409
            # The existing closure verifies session, device and lease inside
            # the write transaction, including reads and idempotent retries.
            packet = exchange(data["packet"])
            reply = canonical({"request": sha256(signed).hexdigest(), "packet": packet})
            return reply, 200, {"Content-Type": "application/json",
                                PROOF: self._sign.sign(b"reply/1\0" + reply).hex()}
        except relay.RelayApiError as exc:
            return "", exc.status, {"Retry-After": str(exc.retry_after)}
        except ResponseTooLarge:
            return "", 503
        except (InvalidSignature, Unavailable):
            return "", 403
        except Conflict:
            return "", 409
        except RequestEntityTooLarge:
            return "", 413
        except (BadRequest, ValueError, RecursionError):
            return "", 400
        except (sqlite3.Error, OSError):
            return "", 503
