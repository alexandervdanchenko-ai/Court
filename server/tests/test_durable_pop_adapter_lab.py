"""Synthetic dual-nonce PoP and durable paged channel composition.

Real SQLite transactions on two shared in-memory Storage connections, actual
Flask test-client only. No file DB, socket, production route, actual token.
"""
import sqlite3
import unittest
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter import keys, storage
from admincenter.accounts import Accounts
from admincenter.mobile_authority import MobileAuthority, Unavailable
from admincenter.keys import canonical
from courtmon import sync
from durable_pop_adapter_lab import DurablePagedReadOnlyLab, DurablePoPLinkHTTP
from shared_link_http_lab import binding
import shared_link_page_lab as pages
from test_shared_link_http import Peer
from test_shared_link_sync import A, B, PHONE, PC_A, PC_B
from test_mobile_reader_authority_boundary import NOW, register, login, pair


class DualPeer(Peer):
    def challenge(self):
        return self.http.challenge(self.scope, self.private.public_key())

    def with_pair(self, challenge, *args, inner=None):
        return canonical({"nonce": challenge.outer_nonce,
                          "packet": sync.seal(self.key,
                              [challenge.inner_nonce if inner is None else inner, list(args)])})

    def body(self, *args):
        return self.with_pair(self.challenge(), *args)


class DurablePoPCompatibilityTests(unittest.TestCase):
    def setUp(self):
        # Shared in-memory URI, no OS files. Preserve actual Storage connect
        # initialization/transaction/row policy; only connection target differs.
        uri = "file:durable-pop-synthetic-" + uuid4().hex + "?mode=memory&cache=shared"
        def open_memory(path, existing_identity=None):
            assert str(path) == ":memory:" and existing_identity is None
            conn = sqlite3.connect(uri, uri=True, timeout=30)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=30000")
            return conn
        p = patch.object(storage, "_open_connection", side_effect=open_memory)
        p.start()
        self.addCleanup(p.stop)
        private = Ed25519PrivateKey.generate()
        p = patch.object(keys, "load_private", return_value=private)
        p.start()
        self.addCleanup(p.stop)
        s1, s2 = storage.Storage(":memory:"), storage.Storage(":memory:")
        self.addCleanup(s1.conn.close)
        self.addCleanup(s2.conn.close)
        self.clock = [NOW]
        self.accounts = Accounts(s1, clock=lambda: self.clock[0])
        self.mobile = MobileAuthority(self.accounts, enabled=True)
        self.mobile2 = MobileAuthority(Accounts(s2, clock=lambda: self.clock[0]), enabled=True)
        self.web = register(self.accounts)
        self.pc_token = login(self.accounts, kind="desktop", install=PC_A)
        assert self.accounts.desktop_lease(self.pc_token, PC_A)["state"] == "active"
        self.phone_token, _ = pair(self.mobile, self.web, PHONE)
        self.first = DurablePagedReadOnlyLab(self.mobile, enabled=True)
        self.second = DurablePagedReadOnlyLab(self.mobile2, enabled=True)
        self.http = DurablePoPLinkHTTP(self.first, self.accounts.now, enabled=True)
        self.http2 = DurablePoPLinkHTTP(self.second, self.accounts.now, enabled=True)
        self.pc = DualPeer(self.http, self.pc_token, PC_A)
        self.phone = DualPeer(self.http2, self.phone_token, PHONE)

    def test_exact_dual_nonce_signed_read_and_pc_write_across_storage(self):
        body = self.pc.body("add", 0, A)
        response = self.pc.post(body)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(A.encode(), body+response.data)
        self.assertEqual(self.pc.verify(body,response), {"accepted":1})
        self.assertEqual(self.pc.post(body).status_code,409)
        result = self.phone.call("page/1", None)
        self.assertEqual(result["links"], [A])
        self.assertTrue(result["complete"])

    def test_outer_and_inner_nonce_cannot_be_substituted(self):
        old = self.phone.challenge()
        new = self.phone.challenge()
        # Current PoP signature and outer nonce, stale inner: durable deny.
        wrong = self.phone.with_pair(new, "page/1", None, inner=old.inner_nonce)
        self.assertEqual(self.phone.post(wrong).status_code,409)
        # Outer nonce is spent even though durable operation was denied.
        correct = self.phone.with_pair(new, "page/1", None)
        self.assertEqual(self.phone.post(correct).status_code,409)
        # Old outer cannot overwrite current pair.
        self.assertEqual(self.phone.post(self.phone.with_pair(old, "page/1", None)).status_code,409)
        self.assertTrue(self.phone.call("page/1",None)["complete"])

    def test_wrong_public_key_cannot_replace_current_pair(self):
        current = self.phone.challenge()
        alien = Ed25519PrivateKey.generate()
        with self.assertRaises(Unavailable):
            self.http2.challenge(self.phone.scope, alien.public_key())
        body = self.phone.with_pair(current,"page/1",None)
        response = self.phone.post(body)
        self.assertEqual(response.status_code,200)
        self.assertTrue(self.phone.verify(body,response)["complete"])

    def test_phone_read_only_operation_rejected_before_history(self):
        self.pc.call("add",0,A)
        before = self.accounts.db.execute("SELECT COUNT(*) FROM shared_link_changes").fetchone()[0]
        body = self.phone.body("remove",1,A)
        self.assertEqual(self.phone.post(body).status_code,403)
        self.assertEqual(self.phone.post(body).status_code,409)
        self.phone.call("add",1,B,status=403)
        self.phone.call("read",status=403)  # only page/1 for phone
        after = self.accounts.db.execute("SELECT COUNT(*) FROM shared_link_changes").fetchone()[0]
        self.assertEqual(before,after)
        self.assertEqual(self.phone.call("page/1",None)["links"],[A])

    def test_replacement_across_storage_discards_retained_peer_and_cursor(self):
        with patch.object(pages,"PAGE_ITEMS",1):
            self.pc.call("add",0,A)
            self.pc.call("add",1,B)
            partial=self.phone.call("page/1",None)
            cursor=partial["next"]
            pending=self.phone.body("page/1",cursor)
            replacement=DualPeer(self.http,self.phone_token,PHONE)
            self.assertEqual(self.phone.post(pending).status_code,403)
            with self.assertRaises(Unavailable):
                self.phone.challenge()
            replacement.call("page/1",cursor,status=409)
            new=replacement.call("page/1",None)
            self.assertNotEqual(new["snapshot"],partial["snapshot"])
            self.assertEqual(new["links"],[A])
            self.assertEqual(replacement.call("page/1",new["next"])["links"],[B])

    def test_pc_transfer_keeps_phone_independent_and_status_read_only(self):
        with patch.object(pages,"PAGE_ITEMS",1):
            self.pc.call("add",0,A); self.pc.call("add",1,B)
            partial=self.phone.call("page/1",None)
            old_pc_body=self.pc.body("read")
            new_pc=login(self.accounts,kind="desktop",install=PC_B,transfer=True)
            self.assertEqual(self.accounts.desktop_lease(new_pc,PC_B)["state"],"waiting_for_previous")
            with self.assertRaises(Unavailable):
                DualPeer(self.http,new_pc,PC_B)
            self.assertEqual(self.pc.post(old_pc_body).status_code,403)
            self.accounts.desktop_release(self.pc_token,PC_A)
            self.assertEqual(self.accounts.desktop_lease(new_pc,PC_B)["state"],"active")
            new_peer=DualPeer(self.http,new_pc,PC_B)
            self.assertEqual(new_peer.call("read")["links"],[A,B])
            before=self.mobile2.db.total_changes
            status=self.mobile2.authorize(self.phone_token,PHONE)
            self.assertGreater(status.access_until,self.clock[0])
            self.assertEqual(self.mobile2.db.total_changes,before)
            # Internal identity only; not a signed status protocol.
            self.assertEqual(self.phone.call("page/1",partial["next"])["links"],[B])
            with self.assertRaises(Unavailable):
                self.mobile2.authorize(new_pc,PHONE)

    def test_explicit_consent_revocation_and_paid_session_recheck(self):
        with self.assertRaises(Unavailable):
            self.mobile.begin_pair(self.web,"synthetic_other_device",consent=False)
        with self.assertRaises(Unavailable):
            self.mobile.revoke_phone(self.web,consent=False)
        self.assertTrue(self.phone.call("page/1",None)["complete"])
        pending=self.phone.body("page/1",None)
        self.mobile.revoke_phone(self.web,consent=True)
        with self.assertRaises(Unavailable):
            self.mobile2.authorize(self.phone_token,PHONE)
        self.assertEqual(self.phone.post(pending).status_code,403)
        self.assertEqual(self.pc.call("read"),{"revision":0,"links":[]})

    def test_paid_expiry_and_foreign_credential_deny_status_and_data(self):
        for wrong in ("ps1_"+"L"*43, self.pc_token):
            with self.assertRaises(Unavailable):
                self.mobile2.authorize(wrong,PHONE)
        with self.assertRaises(Unavailable):
            self.mobile2.authorize(self.phone_token,"synthetic_other_device")
        old_phone=self.phone.body("page/1",None)
        old_pc=self.pc.body("read")
        self.accounts.db.execute("UPDATE firms SET paid_until='2001-01-01 00:00:00'")
        self.accounts.db.commit()
        self.assertEqual(self.phone.post(old_phone).status_code,403)
        self.assertEqual(self.pc.post(old_pc).status_code,403)
        with self.assertRaises(Unavailable):
            self.mobile2.authorize(self.phone_token,PHONE)

    def test_channel_expiry_does_not_make_phone_status_a_data_grant(self):
        pending=self.phone.body("page/1",None)
        self.clock[0]+=901
        self.assertEqual(self.phone.post(pending).status_code,403)
        self.assertGreater(self.mobile2.authorize(self.phone_token,PHONE).access_until,self.clock[0])
        with self.assertRaises(Unavailable):
            self.phone.challenge()
        # Only explicit synthetic reprovision issues a fresh generation.
        replacement=DualPeer(self.http2,self.phone_token,PHONE)
        self.assertTrue(replacement.call("page/1",None)["complete"])

    def test_lost_response_retry_exact_operation_new_dual_challenge(self):
        body=self.pc.body("add",0,A)
        self.assertEqual(self.pc.post(body).status_code,200)  # discard response
        self.assertEqual(self.pc.post(body).status_code,409)
        self.assertEqual(self.pc.call("add",0,A),{"accepted":1})
        self.assertEqual(self.phone.call("page/1",None)["links"],[A])
        self.assertEqual(self.accounts.db.execute("SELECT COUNT(*) FROM shared_link_changes").fetchone()[0],1)


if __name__ == "__main__":
    unittest.main()
