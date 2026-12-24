"""Single-threaded in-process phone simulator. No routes, files or persistent keys."""
import json
import secrets

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from admincenter.accounts import Accounts
from admincenter.keys import canonical
from admincenter.mobile_authority import MobileAuthority, Unavailable
from admincenter.mobile_status import issue_mobile_status, verify_mobile_status
from admincenter.storage import Storage

KEY_ID = "ephemeral-phone-lab"


def deny():
    raise Unavailable("Synthetic status unavailable")


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        deny()
    return result


def decode(wire):
    if type(wire) is not bytes or not 0 < len(wire) <= 1024:
        deny()
    try:
        return json.loads(wire.decode("utf-8"), object_pairs_hook=unique,
                          parse_constant=lambda _: deny())
    except (ValueError, RecursionError):
        deny()


class PhoneLab:
    def __init__(self, clock, *, enabled=False):
        if enabled is not True:
            deny()
        self._key = Ed25519PrivateKey.generate()
        self.store = Storage(":memory:")
        self.accounts = Accounts(self.store, clock=clock)
        self.authority = MobileAuthority(self.accounts, enabled=True)

    def enroll(self, offer, device):
        credential = self.authority.complete_pair(offer, device)
        return Phone(credential["token"], device, self._key.public_key())

    def respond(self, raw, device, nonce):
        return canonical(issue_mobile_status(self.authority, raw, device, nonce,
                                             key_id=KEY_ID, signer=self._key.sign))


class Phone:
    """No cached permission. Every foreground refresh has one pending challenge."""
    def __init__(self, raw, device, public):
        self._raw = raw
        self.device = device
        self._public = public
        self.cancel()

    def cancel(self):
        self._pending = None

    def request(self, lab):
        self.cancel()
        nonce = secrets.token_urlsafe(16)
        wire = lab.respond(self._raw, self.device, nonce)
        self._pending = nonce
        return nonce, wire

    def _verify(self, message, signature):
        self._public.verify(signature, message)
        return True

    def receive(self, generation, wire, now):
        if self._pending is None or generation != self._pending:
            deny()
        nonce = self._pending
        self.cancel()  # Even a malformed reply consumes the request.
        return verify_mobile_status(decode(wire), self._raw, self.device, nonce,
                                    key_id=KEY_ID, now=now, verifier=self._verify)

    def refresh(self, lab):
        generation, wire = self.request(lab)
        return self.receive(generation, wire, lab.accounts.now())
