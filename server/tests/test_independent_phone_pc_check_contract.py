# REVIEW ONLY: no runtime integration or device transport. Reference state machine.
# Request admission and local user confirmation are trusted inputs, not wire fields.
# Actual implementation requires atomic durable idempotency, exact authenticated
# scope and replay protection, encrypted bounded queue, separate authenticated
# status response, one-shot local UI dispatch, crash recovery with uncertain
# operations not restarted automatically, no arbitrary arguments or raw file access.
# This lab never executes a check, connects to a court, or sends a network request.
"""Synthetic phone-to-PC check-request contract; no I/O, network or execution."""
from dataclasses import dataclass
from enum import Enum
from uuid import UUID

class State(str, Enum):
    WAITING = "waiting"
    CONFIRM = "confirmation_required"
    RUNNING = "running"
    COMPLETE = "complete"
    DECLINED = "declined"
    EXPIRED = "expired"
    REVOKED = "revoked"
    RATE_LIMITED = "rate_limited"
    FAILED = "failed"

@dataclass(frozen=True)
class Admission:
    # Produced only by a separate authenticated authority, never by request JSON.
    account: str
    phone: str
    pc: str
    generation: int
    expires_at: int
    active: bool = True

@dataclass(frozen=True)
class Request:
    command_id: str
    action: str
    issued_at: int
    expires_at: int

@dataclass(frozen=True)
class Record:
    request: Request
    admission: Admission
    status: State

class Contract:
    """Reference state machine only; caller must use durable atomic storage."""
    def __init__(self):
        self.records = {}
        self.last_started = {}
        self.active_id = {}

    @staticmethod
    def _valid(r, now):
        try:
            canonical = str(UUID(r.command_id)) == r.command_id
        except (ValueError, TypeError, AttributeError):
            return False
        return (canonical and r.action == "check_cases_on_pc"
                and type(r.issued_at) is int and type(r.expires_at) is int
                and r.issued_at <= now < r.expires_at <= r.issued_at + 900)

    @staticmethod
    def _same_scope(a, b, now):
        return (a.active and b.active and now < min(a.expires_at, b.expires_at)
                and (a.account,a.phone,a.pc,a.generation) ==
                    (b.account,b.phone,b.pc,b.generation))

    def _prune(self, now):
        for k,row in list(self.records.items()):
            if row.status != State.RUNNING and now >= row.request.expires_at+900:
                self.records.pop(k)

    def submit(self, r, admitted, current, now):
        if not self._same_scope(admitted,current,now):
            raise ValueError("not admitted")
        k = (admitted.account,r.command_id)
        prior = self.records.get(k)
        if prior is not None:
            if prior.request != r or not self._same_scope(prior.admission,current,now):
                raise ValueError("replay mismatch")
            # Advance expiry/revocation even when the offline phone repeats the
            # exact immutable request; a PC arrival must not be required.
            return self._record(admitted.account,r.command_id,current,now)[1].status
        if not self._valid(r,now):
            raise ValueError("invalid action or age")
        self._prune(now)
        if len(self.records) >= 256 or sum(k[0]==admitted.account for k in self.records) >= 8:
            raise ValueError("queue capacity")
        # No args, URLs, credentials or program names are part of Request.
        self.records[k] = Record(r,admitted,State.WAITING)
        return State.WAITING

    def _record(self, account, command_id, current, now):
        if account != current.account:
            raise ValueError("foreign account")
        k=(account,command_id)
        row=self.records[k]
        if row.status in (State.WAITING,State.CONFIRM,State.RUNNING):
            if not self._same_scope(row.admission,current,now):
                row=self._set(k,row,State.REVOKED)
            elif now >= row.request.expires_at and row.status != State.RUNNING:
                row=self._set(k,row,State.EXPIRED)
        return k,row

    def _set(self,k,row,state):
        row=Record(row.request,row.admission,state)
        self.records[k]=row
        return row

    def status(self,account,command_id,current,now):
        """Authenticated status inquiry; caller supplies current authority, not wire fields.

        Terminal history remains immutable and is not disclosed after scope loss.
        Pending delivery expires even when the PC never arrives.
        """
        _,row=self._record(account,command_id,current,now)
        if not self._same_scope(row.admission,current,now):
            return State.REVOKED
        return row.status

    def pc_arrived(self,account,command_id,current,now):
        k,row=self._record(account,command_id,current,now)
        if row.status == State.WAITING:
            row=self._set(k,row,State.CONFIRM)
        return row.status

    def pc_decision(self,account,command_id,current,now,*,local_confirmed):
        k,row=self._record(account,command_id,current,now)
        if row.status != State.CONFIRM:
            return row.status
        if local_confirmed is not True:
            return self._set(k,row,State.DECLINED).status
        if account in self.active_id or now-self.last_started.get(account,-10**9)<300:
            return self._set(k,row,State.RATE_LIMITED).status
        self.last_started[account]=now
        self.active_id[account]=command_id
        # A local user-approved UI may consume this state once. No process runs here.
        return self._set(k,row,State.RUNNING).status

    def finish(self,account,command_id,current,now,*,success):
        k,row=self._record(account,command_id,current,now)
        if self.active_id.get(account)==command_id:
            del self.active_id[account]
        if row.status == State.RUNNING:
            row=self._set(k,row,State.COMPLETE if success is True else State.FAILED)
        return row.status

import unittest
from dataclasses import replace
from uuid import UUID
class Tests(unittest.TestCase):
    def setUp(self):
        self.c=Contract(); self.a=Admission("A","P","D",1,10000)
        self.r=Request(str(UUID(int=1)),"check_cases_on_pc",100,500)
    def submit(self):
        return self.c.submit(self.r,self.a,self.a,100)
    def start(self):
        self.submit(); self.c.pc_arrived("A",self.r.command_id,self.a,101)
        return self.c.pc_decision("A",self.r.command_id,self.a,102,local_confirmed=True)
    def test_wait_then_confirm(self):
        self.assertEqual(self.submit(),State.WAITING)
        self.assertEqual(self.c.pc_arrived("A",self.r.command_id,self.a,102),State.CONFIRM)
    def test_no_start_before_pc_confirmation(self):
        self.submit()
        self.assertEqual(self.c.pc_decision("A",self.r.command_id,self.a,101,local_confirmed=True),State.WAITING)
    def test_replay_same(self):
        self.submit(); self.assertEqual(self.submit(),State.WAITING)
        self.assertEqual(len(self.c.records),1)
    def test_replay_changed(self):
        self.submit()
        with self.assertRaises(ValueError):
            self.c.submit(replace(self.r,expires_at=400),self.a,self.a,101)
    def test_wrong_action(self):
        with self.assertRaises(ValueError):
            self.c.submit(replace(self.r,action="arbitrary"),self.a,self.a,100)
    def test_wrong_scope(self):
        for other in (replace(self.a,account="B"),replace(self.a,phone="Q"),replace(self.a,pc="E"),replace(self.a,generation=2)):
            with self.assertRaises(ValueError): self.c.submit(self.r,self.a,other,100)
    def test_expired_pending(self):
        self.submit(); self.assertEqual(self.c.pc_arrived("A",self.r.command_id,self.a,500),State.EXPIRED)
    def test_revoked_after_wait(self):
        self.submit(); self.assertEqual(self.c.pc_arrived("A",self.r.command_id,replace(self.a,active=False),101),State.REVOKED)
    def test_declined(self):
        self.submit(); self.c.pc_arrived("A",self.r.command_id,self.a,101)
        self.assertEqual(self.c.pc_decision("A",self.r.command_id,self.a,102,local_confirmed=False),State.DECLINED)
    def test_complete(self):
        self.assertEqual(self.start(),State.RUNNING)
        self.assertEqual(self.c.finish("A",self.r.command_id,self.a,120,success=True),State.COMPLETE)
        self.assertEqual(self.c.finish("A",self.r.command_id,self.a,121,success=False),State.COMPLETE)
    def test_containment(self):
        self.start(); second=replace(self.r,command_id=str(UUID(int=2)))
        self.c.submit(second,self.a,self.a,102); self.c.pc_arrived("A",second.command_id,self.a,103)
        self.assertEqual(self.c.pc_decision("A",second.command_id,self.a,104,local_confirmed=True),State.RATE_LIMITED)
    def test_revoked_running_cannot_complete(self):
        self.start()
        self.assertEqual(self.c.finish("A",self.r.command_id,replace(self.a,generation=2),120,success=True),State.REVOKED)
    def test_bound_and_prune(self):
        for i in range(1,9):
            self.c.submit(replace(self.r,command_id=str(UUID(int=i))),self.a,self.a,100)
        with self.assertRaises(ValueError):
            self.c.submit(replace(self.r,command_id=str(UUID(int=9))),self.a,self.a,100)
        later=replace(self.r,command_id=str(UUID(int=9)),issued_at=1400,expires_at=1500)
        self.assertEqual(self.c.submit(later,self.a,self.a,1400),State.WAITING)
        self.assertEqual(len(self.c.records),1)
    def test_foreign_pc_call_no_mutation(self):
        self.submit()
        with self.assertRaises(ValueError):
            self.c.pc_arrived("A",self.r.command_id,replace(self.a,account="B"),101)
        self.assertEqual(self.submit(),State.WAITING)
    def test_ttl_bound(self):
        with self.assertRaises(ValueError): self.c.submit(replace(self.r,expires_at=1001),self.a,self.a,100)
    def test_duplicate_updates_offline_expiry_at_boundary(self):
        self.submit()
        self.assertEqual(self.c.submit(self.r,self.a,self.a,499),State.WAITING)
        self.assertEqual(self.c.submit(self.r,self.a,self.a,500),State.EXPIRED)
        self.assertEqual(self.c.submit(self.r,self.a,self.a,501),State.EXPIRED)
        self.assertEqual(len(self.c.records),1)
    def test_status_updates_offline_expiry_at_boundary(self):
        self.submit()
        self.assertEqual(self.c.status("A",self.r.command_id,self.a,499),State.WAITING)
        self.assertEqual(self.c.status("A",self.r.command_id,self.a,500),State.EXPIRED)
        self.assertEqual(self.c.status("A",self.r.command_id,self.a,501),State.EXPIRED)
        self.assertEqual(self.c.pc_arrived("A",self.r.command_id,self.a,502),State.EXPIRED)
    def test_status_updates_revoked_and_replaced_pending(self):
        for changed in (replace(self.a,active=False),replace(self.a,generation=2),
                        replace(self.a,phone="Q"),replace(self.a,pc="E"),
                        replace(self.a,expires_at=101)):
            c=Contract()
            c.submit(self.r,self.a,self.a,100)
            self.assertEqual(c.status("A",self.r.command_id,changed,101),State.REVOKED)
            self.assertEqual(c.status("A",self.r.command_id,changed,102),State.REVOKED)
            self.assertEqual(c.status("A",self.r.command_id,self.a,103),State.REVOKED)
    def test_status_revoked_terminal_does_not_disclose_or_rewrite(self):
        self.start()
        self.assertEqual(self.c.finish("A",self.r.command_id,self.a,120,success=True),State.COMPLETE)
        self.assertEqual(self.c.status("A",self.r.command_id,replace(self.a,generation=2),121),State.REVOKED)
        self.assertEqual(self.c.records[("A",self.r.command_id)].status,State.COMPLETE)
    def test_status_foreign_account_is_rejected_without_mutation(self):
        self.submit()
        with self.assertRaises(ValueError):
            self.c.status("A",self.r.command_id,replace(self.a,account="B"),101)
        self.assertEqual(self.c.status("A",self.r.command_id,self.a,102),State.WAITING)
    def test_running_status_does_not_misrepresent_delivery_expiry(self):
        self.start()
        self.assertEqual(self.c.status("A",self.r.command_id,self.a,500),State.RUNNING)
        self.assertEqual(self.c.submit(self.r,self.a,self.a,501),State.RUNNING)
        self.assertEqual(self.c.finish("A",self.r.command_id,self.a,502,success=True),State.COMPLETE)
        self.assertEqual(self.c.status("A",self.r.command_id,self.a,503),State.COMPLETE)
if __name__=="__main__": unittest.main(verbosity=2)
