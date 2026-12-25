"""Synthetic compatibility adapter. No route registration in production.

Old LinkHTTP's outer Ed25519 PoP challenge/body/signature remain identical.
DurableLinkLab retains its separate SQLite-consumed inner challenge and
checks the actual generation/authority before and after the operation.
Only the trusted test bootstrap returns both challenges out of band.
"""
from dataclasses import dataclass
import re
import secrets

from admincenter.mobile_authority import Unavailable
from durable_link_channel_lab import DurableLinkLab
from shared_link_page_lab import PagedLinks
from shared_link_http_lab import LinkHTTP

_HEX64 = re.compile(r"[0-9a-f]{64}\Z")


class DurablePagedReadOnlyLab(DurableLinkLab, PagedLinks):
    """Compose the existing page handler with durable channel admission.

    Phone is deliberately page/1-read-only. Check inside the same durable
    operation transaction, AFTER nonce consumption, BEFORE history access.
    PC retains the existing constrained add/remove/read/page handler.
    """
    def _admit_operation(self, role, request):
        if role == 1 and not (
            type(request) is list and len(request) == 2 and request[0] == "page/1"
            and (request[1] is None or
                 type(request[1]) is str and _HEX64.fullmatch(request[1]) is not None)
        ):
            raise Unavailable()


class _PairShape:
    """Expose old (key, exchange.current/check) without translating ciphertext.

    The durable channel's own challenge remains a separate capability, not a
    locally invented nonce or inferred current/authority predicate.
    """
    def __init__(self, durable):
        if type(durable) is not DurablePagedReadOnlyLab:
            raise Unavailable()
        self._durable = durable

    def channel(self, token, device):
        key, challenge, exchange = self._durable.channel(token, device)
        if (type(key) is not bytes or len(key) != 32 or not callable(challenge)
                or not callable(exchange) or not callable(getattr(exchange, "current", None))
                or not callable(getattr(exchange, "check", None))):
            raise Unavailable()
        exchange.durable_challenge = challenge
        return key, exchange


@dataclass(frozen=True, repr=False)
class DualChallenge:
    outer_nonce: str
    inner_nonce: str


class DurablePoPLinkHTTP(LinkHTTP):
    """Existing private Flask test route with a two-nonce LAB bootstrap.

    Do not expose challenge() as a real network endpoint; remote possession
    and initial key establishment are still absent. _handle is inherited
    unchanged: the client signs the exact outer body, never a translated
    request. Durable AES reply/request binding also remains unchanged.
    """
    def __init__(self, service, clock, *, enabled=False):
        super().__init__(_PairShape(service), clock, enabled=enabled)

    def challenge(self, scope, public):
        if not self._enabled:
            raise Unavailable()
        # One outstanding pair per authenticated binding. Keep the existing
        # PoP identity check and lock; replacement cannot overwrite another
        # current peer's pending challenge. Old pending pair is abandoned.
        with self._lock:
            self._sweep()
            channel = self._channels.get(scope)
            if (not channel or not channel[1].current()
                    or channel[0].public_bytes_raw() != public.public_bytes_raw()):
                raise Unavailable()
            self._pending.pop(scope, None)
            inner = channel[1].durable_challenge()
            if type(inner) is not str or _HEX64.fullmatch(inner) is None:
                raise Unavailable()
            channel[1].check()
            outer = secrets.token_hex(16)
            self._pending[scope] = (outer, self._clock())
            return DualChallenge(outer, inner)
