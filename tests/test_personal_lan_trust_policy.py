"""Synthetic policy contract only; never creates actual grant or storage."""
import unittest
from courtmon.personal_lan_trust_policy import GrantPolicy, GrantPolicyError

def record(**changes):
    value=dict(v=1,grant_id="1"*32,edition="personal",profile="2"*64,account=None,
               source="3"*64,all_cases=False,case_refs=["4"*64],public_links=True,public_details=False)
    value.update(changes);return value

def ask(grant,**changes):
    context=dict(edition="personal",profile="2"*64,account=None,source="3"*64,
                 current_commercial_allowed=False,revoked=False,requested="registry",case_ref="4"*64)
    context.update(changes);return grant.admits(**context)

class DurableGrantPolicyTests(unittest.TestCase):
    def test_canonical_roundtrip_digest_and_scope(self):
        p=GrantPolicy.parse(record())
        self.assertEqual(p.as_record(),record())
        self.assertEqual(p.digest(),GrantPolicy.parse(dict(reversed(list(record().items())))).digest())
        self.assertNotEqual(p.digest(),GrantPolicy.parse(record(public_details=True)).digest())
        self.assertTrue(ask(p))
        self.assertTrue(ask(p,requested="public_link"))
        self.assertFalse(ask(p,requested="public_details"))
        self.assertFalse(ask(p,case_ref="5"*64))
        for action in ("desktop","payment","file","write","submit","documents"):
            self.assertFalse(ask(p,requested=action))
    def test_changed_context_or_revoke_no_access(self):
        p=GrantPolicy.parse(record(public_details=True))
        self.assertTrue(ask(p,requested="public_details"))
        for args in (dict(revoked=True),dict(revoked=None),dict(profile="5"*64),
                     dict(edition="commercial"),dict(account="6"*64),dict(source="7"*64),
                     dict(case_ref=None)):
            self.assertFalse(ask(p,**args))
    def test_commercial_require_fresh_seat_guard_and_mobile_read_only(self):
        p=GrantPolicy.parse(record(edition="commercial",account="6"*64))
        ctx=dict(edition="commercial",account="6"*64)
        self.assertFalse(ask(p,**ctx))
        self.assertTrue(ask(p,current_commercial_allowed=True,**ctx))
        self.assertFalse(ask(p,current_commercial_allowed=1,**ctx))
        self.assertFalse(ask(p,current_commercial_allowed=True,requested="desktop",**ctx))
        self.assertFalse(ask(p,account="7"*64,edition="commercial",current_commercial_allowed=True))
    def test_test_edition_remains_hard_blocked(self):
        p=GrantPolicy.parse(record(edition="test"))
        self.assertFalse(ask(p,edition="test"))
    def test_explicit_all_future_cases_without_count_cap(self):
        refs=[f"{i:064x}" for i in range(2000)]
        p=GrantPolicy.parse(record(case_refs=refs))
        self.assertTrue(ask(p,case_ref=refs[-1]))
        q=GrantPolicy.parse(record(all_cases=True,case_refs=[]))
        self.assertTrue(ask(q,case_ref="9"*64))
        self.assertFalse(ask(q,source="8"*64,case_ref="9"*64))
    def test_bad_shape_ambiguous_or_unsafe_fields_rejected(self):
        for changes in (dict(v=True),dict(grant_id="x"),dict(edition="legacy"),dict(source="/real/path"),
                        dict(account="5"*64),dict(edition="commercial"),dict(public_details=True,public_links=False),
                        dict(case_refs=[]),dict(all_cases=True),dict(all_cases=1),
                        dict(case_refs=["4"*64,"4"*64]),dict(case_refs=["5"*64,"4"*64]),
                        dict(token="private"),dict(case_refs=["http://private"])):
            with self.subTest(fields=tuple(changes)):
                with self.assertRaises(GrantPolicyError):GrantPolicy.parse(record(**changes))
