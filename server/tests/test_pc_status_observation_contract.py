"""TEST ONLY: a decision matrix for already-authenticated foreground PC status.

No wire format, signature algorithm, endpoint, transport, command dispatcher or
real credential. The typed observation and trusted current binding must come
from a future separately reviewed authority. The TSV is only a shared fixture.
"""
from dataclasses import dataclass, replace
from pathlib import Path
import re
import unittest
from uuid import UUID

from test_independent_phone_pc_check_contract import Admission, Contract, Request, State

ID = "abcdef01-2222-4333-8444-555555555555"
ISSUED, DEADLINE, GRANT_EXPIRY = 100, 500, 1000
# Synthetic acceptance age, not a delivery or Android background guarantee.
MAX_AGE = 60

@dataclass(frozen=True)
class Scope:
    account: str
    phone: str
    pc: str
    pair: str
    generation: str

EXPECTED = Scope("a"*64,"b"*64,"c"*64,"d"*32,"e"*32)

@dataclass(frozen=True)
class FixtureAuthority:
    scope: Scope
    active: bool
    expires: int

@dataclass(frozen=True)
class FixtureObservation:
    scope: Scope
    command: str
    observed: int
    state: str
    # Test fixture only: never a wire-controlled authenticity flag.
    authenticated_by_fixture: bool

def canonical_scope(scope):
    return all(re.fullmatch(r"[0-9a-f]{64}",v) for v in (scope.account,scope.phone,scope.pc)) and all(
        re.fullmatch(r"[0-9a-f]{32}",v) for v in (scope.pair,scope.generation)
    )

def admit(value, authority, last, now):
    """Pure fixture gate; no actual authority establishment or dispatch."""
    if not value.authenticated_by_fixture or not authority.active or now >= authority.expires:
        return None
    if not canonical_scope(value.scope) or value.scope != EXPECTED or authority.scope != EXPECTED:
        return None
    try:
        if str(UUID(value.command)) != value.command or value.command != ID:
            return None
        state = State(value.state)
    except ValueError:
        return None
    if not (ISSUED <= value.observed <= now and value.observed > last and now-value.observed <= MAX_AGE):
        return None
    if state in (State.WAITING,State.CONFIRM) and value.observed >= DEADLINE:
        return None
    if state == State.EXPIRED and value.observed < DEADLINE:
        return None
    return state

def case(variant, observed, state):
    scope, current = EXPECTED, EXPECTED
    active, auth = True, True
    command = ID
    if variant in ("account","phone","pc","pair","generation"):
        scope=replace(scope,**{variant:"f"*len(getattr(scope,variant))})
    elif variant=="upper_account":
        scope=replace(scope,account=scope.account.upper())
    elif variant=="noncanonical_id":
        command=ID.upper()
    elif variant=="wrong_id":
        command="11111111-2222-4333-8444-555555555555"
    elif variant=="current_generation":
        current=replace(current,generation="f"*32)
    elif variant=="revoked_authority":
        active=False
    elif variant=="unverified":
        auth=False
    else:
        assert variant=="normal"
    return FixtureObservation(scope,command,observed,state,auth),FixtureAuthority(current,active,GRANT_EXPIRY)

class Tests(unittest.TestCase):
    def test_shared_matrix(self):
        fixture=Path(__file__).resolve().parents[2]/"android/core/src/test/resources/commercial_pc_status_observation_cases.tsv"
        rows=[line.split("\t") for line in fixture.read_text(encoding="ascii").splitlines() if not line.startswith("#")]
        self.assertEqual(len(rows),31)
        for name,decision,state,observed,last,now,variant in rows:
            with self.subTest(name=name):
                value,authority=case(variant,int(observed),state)
                self.assertEqual(admit(value,authority,int(last),int(now)) is not None,decision=="accept")

    def test_approved_server_reference_supplies_verified_expiry_observation(self):
        c=Contract()
        a=Admission(EXPECTED.account,EXPECTED.phone,EXPECTED.pc,1,GRANT_EXPIRY)
        request=Request(ID,"check_cases_on_pc",ISSUED,DEADLINE)
        self.assertEqual(c.submit(request,a,a,ISSUED),State.WAITING)
        self.assertEqual(c.status(EXPECTED.account,ID,a,DEADLINE),State.EXPIRED)
        value,authority=case("normal",DEADLINE,c.status(EXPECTED.account,ID,a,DEADLINE).value)
        self.assertEqual(admit(value,authority,DEADLINE-1,DEADLINE),State.EXPIRED)

    def test_complete_only_after_reference_actual_terminal_finish_in_fixture(self):
        c=Contract()
        a=Admission(EXPECTED.account,EXPECTED.phone,EXPECTED.pc,1,GRANT_EXPIRY)
        request=Request(ID,"check_cases_on_pc",ISSUED,DEADLINE)
        c.submit(request,a,a,ISSUED)
        self.assertEqual(c.status(EXPECTED.account,ID,a,110),State.WAITING)
        c.pc_arrived(EXPECTED.account,ID,a,111)
        c.pc_decision(EXPECTED.account,ID,a,112,local_confirmed=True)
        self.assertEqual(c.status(EXPECTED.account,ID,a,520),State.RUNNING)
        c.finish(EXPECTED.account,ID,a,530,success=True)
        value,authority=case("normal",530,c.status(EXPECTED.account,ID,a,530).value)
        self.assertEqual(admit(value,authority,520,530),State.COMPLETE)

if __name__=="__main__":
    unittest.main()
