"""Pure synthetic cross-interface regression, no server app/DB/socket/phone."""
from dataclasses import replace
import base64
import hashlib
import json
import unittest
from unittest.mock import Mock

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from admincenter.keys import canonical
from courtmon import sync
from independent_receiver_bridge_contract import (
    Admission, PhonePageBridge, BridgeRejected, MAX_PAGE,
)

A = "https://kad.arbitr.ru/Card/11111111-2222-3333-4444-555555555555"
B = "https://www.vsrf.ru/lk/practice/claims/123"
KEY = bytes(range(32))  # synthetic only, never persisted
NOW = 1_767_000_000
GRANT = Admission("a"*64, 1, "b"*64, "c"*64, "d"*64, NOW-1, NOW+100, True)
CURSOR = "e"*64


def page(offset=0, total=1, links=None, complete=True, next_=None):
    # This insertion order mirrors the existing PagedLinks result, not sorted.
    return {"snapshot":"a"*32, "revision":total, "offset":offset,
            "total":total, "links":[A] if links is None else links,
            "complete":complete, "next":next_}


def seal_raw(raw, key=KEY):
    # Random nonce via actual application primitive for normal fixtures;
    # malicious raw plaintext fixtures below use a separate ephemeral nonce.
    import os
    nonce=os.urandom(12)
    return base64.b64encode(nonce+AESGCM(key).encrypt(nonce,raw,None)).decode("ascii")


class ReceiverBridgeContractTests(unittest.TestCase):
    def setUp(self):
        self.current=GRANT
        self.clock=NOW
        self.challenge=Mock(side_effect=("1"*64,"2"*64,"3"*64))
        self.exchange=Mock(side_effect=self.reply)
        self.pages=[page()]
        self.wire=[]
        self.requests=[]

    def reply(self, packet):
        op=sync.unseal(KEY,packet)
        self.requests.append(op)
        result=self.pages[len(self.requests)-1]
        obj={"reply_to":hashlib.sha256(packet.encode("ascii")).hexdigest(),"result":result}
        ciphertext=sync.seal(KEY,obj)
        combined=base64.b64decode(ciphertext)
        plaintext=AESGCM(KEY).decrypt(combined[:12],combined[12:],None)
        self.wire.append((plaintext,obj))
        return ciphertext

    def adapter(self, **kw):
        args=dict(expected=GRANT,current=lambda:self.current,now=lambda:self.clock,
                  key=KEY,challenge=self.challenge,exchange=self.exchange)
        args.update(kw)
        return PhonePageBridge(**args)

    def test_actual_unsorted_server_seal_becomes_exact_canonical_receiver_body(self):
        bridge=self.adapter()
        reply=bridge.fetch_verified(None)
        plaintext,obj=self.wire[0]
        self.assertNotEqual(plaintext, canonical(obj))  # concrete mismatch in existing contracts
        self.assertEqual(reply.body,canonical(obj))
        self.assertEqual(reply.request_digest,obj["reply_to"])
        self.assertEqual(reply.admission,GRANT)
        self.assertEqual(self.requests,[["1"*64,["page/1",None]]])
        self.exchange.assert_called_once()
        with self.assertRaises(BridgeRejected):
            bridge.fetch_verified(None)

    def test_two_pages_only_expected_cursor_fresh_request_binding(self):
        self.pages=[page(total=2,complete=False,next_=CURSOR),
                    page(offset=1,total=2,links=[B])]
        bridge=self.adapter()
        first=bridge.fetch_verified(None)
        second=bridge.fetch_verified(CURSOR)
        self.assertNotEqual(first.request_digest,second.request_digest)
        self.assertEqual(second.request_cursor,CURSOR)
        self.assertEqual(self.requests,[["1"*64,["page/1",None]],["2"*64,["page/1",CURSOR]]])
        self.assertEqual(self.exchange.call_count,2)

    def test_bad_cursor_or_replayed_nonce_abandons_attempt(self):
        self.pages=[page(total=2,complete=False,next_=CURSOR)]
        bridge=self.adapter()
        bridge.fetch_verified(None)
        with self.assertRaises(BridgeRejected):
            bridge.fetch_verified("f"*64)
        with self.assertRaises(BridgeRejected):
            bridge.fetch_verified(CURSOR)
        self.exchange.assert_called_once()
        self.pages=[page(total=2,complete=False,next_=CURSOR)]
        self.requests=[];self.wire=[]
        self.exchange.reset_mock()
        bridge=self.adapter(challenge=Mock(return_value="1"*64))
        bridge.fetch_verified(None)
        with self.assertRaises(BridgeRejected):
            bridge.fetch_verified(CURSOR)
        self.exchange.assert_called_once()

    def test_authenticated_duplicate_keys_never_canonicalized_away(self):
        def attack(packet):
            d=hashlib.sha256(packet.encode("ascii")).hexdigest()
            p=json.dumps(page(),separators=(",",":"))
            raw=('{"reply_to":"'+d+'","reply_to":"'+d+'","result":'+p+'}').encode()
            return seal_raw(raw)
        with self.assertRaises(BridgeRejected):
            self.adapter(exchange=attack).fetch_verified(None)
        def nested_attack(packet):
            d=hashlib.sha256(packet.encode("ascii")).hexdigest()
            p=json.dumps(page(),separators=(",",":"))
            p=p.replace('"offset":0','"offset":0,"offset":0')
            return seal_raw(('{"reply_to":"'+d+'","result":'+p+'}').encode())
        with self.assertRaises(BridgeRejected):
            self.adapter(exchange=nested_attack).fetch_verified(None)

    def test_response_must_authenticate_key_and_exact_request(self):
        for attack in (lambda p: sync.seal(KEY,{"reply_to":"0"*64,"result":page()}),
                       lambda p: sync.seal(b"z"*32,{"reply_to":hashlib.sha256(p.encode()).hexdigest(),"result":page()}),
                       lambda p: "not base64",lambda p: "A"*(4*((MAX_PAGE+30)//3)+4)):
            with self.assertRaises(BridgeRejected):
                self.adapter(exchange=attack,challenge=Mock(return_value="1"*64)).fetch_verified(None)

    def test_no_private_payload_or_unknown_fields(self):
        for field in ("documents","notes","credentials","calendar","participants","token"):
            self.requests=[];self.wire=[]
            self.challenge=Mock(return_value="1"*64)
            self.pages=[{**page(),field:"synthetic-not-published"}]
            with self.assertRaises(BridgeRejected):
                self.adapter().fetch_verified(None)
        for link in ("https://evil.invalid/card/1",
                     "https://www.mos-gorsud.ru/mgs/services/cases/civil/details/11111111-2222-3333-4444-555555555555?participant=synthetic",
                     "https://kad.arbitr.ru/Card/11111111-2222-3333-4444-555555555555?token=synthetic"):
            self.requests=[];self.wire=[]
            self.pages=[page(links=[link])]
            with self.assertRaises(BridgeRejected):
                self.adapter().fetch_verified(None)

    def test_foreign_generation_or_revocation_after_reply_fails_closed(self):
        def exchange(packet):
            response=self.reply(packet)
            self.current=replace(GRANT,generation="e"*64)
            return response
        bridge=self.adapter(exchange=exchange)
        with self.assertRaises(BridgeRejected):
            bridge.fetch_verified(None)
        self.current=GRANT
        with self.assertRaises(BridgeRejected):
            bridge.fetch_verified(None)
        for bad in (replace(GRANT,role=0), replace(GRANT,consent=False),
                    replace(GRANT,expires=NOW), replace(GRANT,session_digest="foreign")):
            challenge=Mock()
            with self.assertRaises(BridgeRejected):
                self.adapter(expected=bad,current=lambda:bad,challenge=challenge).fetch_verified(None)
            challenge.assert_not_called()

    def test_no_retry_after_disconnect_start_new_read_only_with_new_challenge(self):
        failed=Mock(side_effect=TimeoutError("synthetic transport"))
        bridge=self.adapter(exchange=failed)
        with self.assertRaises(BridgeRejected):
            bridge.fetch_verified(None)
        with self.assertRaises(BridgeRejected):
            bridge.fetch_verified(None)
        failed.assert_called_once()
        fresh=self.adapter()
        fresh.fetch_verified(None)
        self.assertEqual(self.requests,[["2"*64,["page/1",None]]])
        self.assertEqual(self.challenge.call_count,2)


if __name__ == "__main__":
    unittest.main()
