"""Synthetic exact newer directional PoP -> read-only receiver bridge.

No trusted single-key channel bootstrap for this path, no network/native key.
"""
import json
import sqlite3
import unittest
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter import keys, storage
from admincenter.accounts import Accounts
from admincenter.mobile_authority import MobileAuthority, Unavailable
from durable_link_channel_lab import DurableLinkLab
from durable_pop_adapter_lab import DurablePagedReadOnlyLab
from encrypted_pop_channel_lab import EncryptedPopLab, SyntheticPeer
from independent_receiver_bridge_contract import Admission, PhonePageBridge, BridgeRejected
import shared_link_page_lab as pages
from test_shared_link_sync import A, B, PHONE, PC_A
from test_mobile_reader_authority_boundary import NOW, register, login, pair


class DirectionalReceiverCompatibilityTests(unittest.TestCase):
    def setUp(self):
        uri="file:directional-receiver-synthetic-"+uuid4().hex+"?mode=memory&cache=shared"
        def open_memory(path, existing_identity=None):
            assert str(path)==":memory:" and existing_identity is None
            conn=sqlite3.connect(uri,uri=True,timeout=30)
            conn.row_factory=sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=30000")
            return conn
        p=patch.object(storage,"_open_connection",side_effect=open_memory)
        p.start();self.addCleanup(p.stop)
        private=Ed25519PrivateKey.generate()
        p=patch.object(keys,"load_private",return_value=private)
        p.start();self.addCleanup(p.stop)
        one,two=storage.Storage(":memory:"),storage.Storage(":memory:")
        self.addCleanup(one.conn.close);self.addCleanup(two.conn.close)
        self.clock=[NOW]
        self.accounts=Accounts(one,clock=lambda:self.clock[0])
        self.mobile=MobileAuthority(self.accounts,enabled=True)
        other=MobileAuthority(Accounts(two,clock=lambda:self.clock[0]),enabled=True)
        self.web=register(self.accounts)
        self.pc_token=login(self.accounts,kind="desktop",install=PC_A)
        assert self.accounts.desktop_lease(self.pc_token,PC_A)["state"]=="active"
        self.phone_token,_=pair(self.mobile,self.web,PHONE)
        self.owner=self.mobile.authorize(self.phone_token,PHONE).account_id
        sign=Ed25519PrivateKey.generate()
        self.pin=sign.public_key().public_bytes_raw()
        first=DurablePagedReadOnlyLab(self.mobile,enabled=True)
        second=DurablePagedReadOnlyLab(other,enabled=True)
        self.pc_service=EncryptedPopLab(first,sign,enabled=True)
        self.phone_service=EncryptedPopLab(second,sign,enabled=True)
        # Directional proof path must never silently use old trusted key bootstrap.
        p=patch.object(DurableLinkLab,"channel",side_effect=AssertionError("trusted bootstrap forbidden"))
        p.start();self.addCleanup(p.stop)
        self.pc=self.connect(self.pc_service,self.pc_token,PC_A)
        self.phone=self.connect(self.phone_service,self.phone_token,PHONE)

    def connect(self,service,token,device):
        peer=SyntheticPeer(token,device,self.owner,self.pin)
        data,signature=service.begin(token,device,peer.public,peer.eph,consent=True)
        proof=peer.approve(data,signature,self.clock[0])
        peer.accept(service.complete(token,device,data["nonce"],proof))
        return peer

    def make_bridge(self,peer,**overrides):
        row=self.accounts.db.execute("SELECT generation,session_digest,device_digest,issued,expires "
           "FROM lab_link_generation WHERE owner=? AND role=1",(self.owner,)).fetchone()
        expected=Admission("a"*64,1,row[1].hex(),row[2].hex(),row[0].hex(),row[3],row[4],True)
        args=dict(expected=expected,current=lambda:expected if peer.exchange.current() else None,
                  now=lambda:self.clock[0],request_key=peer._request,response_key=peer._response,
                  challenge=peer.challenge,exchange=peer.exchange)
        args.update(overrides)
        return PhonePageBridge(**args)

    def test_directional_handshake_read_only_phone_pages_and_canonical_bytes(self):
        with patch.object(pages,"PAGE_ITEMS",1):
            self.assertNotEqual(self.phone._request,self.phone._response)
            self.assertEqual(self.pc.call("add",0,A),{"accepted":1})
            self.assertEqual(self.pc.call("add",1,B),{"accepted":2})
            with self.assertRaises(Unavailable):
                self.phone.call("remove",2,A)
            bridge=self.make_bridge(self.phone)
            first=json.loads(bridge.fetch_verified(None).body)
            second=json.loads(bridge.fetch_verified(first["result"]["next"]).body)
            self.assertEqual(first["result"]["links"]+second["result"]["links"],[A,B])
            self.assertFalse(first["result"]["complete"])
            self.assertTrue(second["result"]["complete"])
            self.assertEqual(first["result"]["snapshot"],second["result"]["snapshot"])
            self.assertEqual(self.pc.call("read"),{"revision":2,"links":[A,B]})

    def test_directional_modes_not_ambiguous_and_wrong_response_key_denied(self):
        with self.assertRaises(BridgeRejected):
            self.make_bridge(self.phone,key=self.phone._request)
        with self.assertRaises(BridgeRejected):
            self.make_bridge(self.phone,response_key=self.phone._request)
        wrong=self.make_bridge(self.phone,response_key=b"x"*32)
        with self.assertRaises(BridgeRejected):
            wrong.fetch_verified(None)
        with self.assertRaises(BridgeRejected):
            wrong.fetch_verified(None)
        self.assertTrue(json.loads(self.make_bridge(self.phone).fetch_verified(None).body)["result"]["complete"])

    def test_rekey_drops_old_receiver_and_continuation(self):
        with patch.object(pages,"PAGE_ITEMS",1):
            self.pc.call("add",0,A);self.pc.call("add",1,B)
            old=self.make_bridge(self.phone)
            cursor=json.loads(old.fetch_verified(None).body)["result"]["next"]
            fresh=self.connect(self.phone_service,self.phone_token,PHONE)
            self.assertFalse(self.phone.exchange.current())
            with self.assertRaises(BridgeRejected):
                old.fetch_verified(cursor)
            new=self.make_bridge(fresh)
            self.assertEqual(json.loads(new.fetch_verified(None).body)["result"]["links"],[A])

    def test_directional_fingerprint_binding_damage_denies_current_and_display(self):
        bridge=self.make_bridge(self.phone)
        self.accounts.db.execute("DELETE FROM lab_link_pop_binding WHERE owner=? AND role=1",(self.owner,))
        self.accounts.db.commit()
        self.assertFalse(self.phone.exchange.current())
        with self.assertRaises(Unavailable):
            self.phone.exchange.check()
        with self.assertRaises(BridgeRejected):
            bridge.fetch_verified(None)
        self.assertEqual(self.pc.call("read")["revision"],0)


if __name__=="__main__":
    unittest.main()
