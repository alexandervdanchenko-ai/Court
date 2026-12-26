"""UTC period and once-only renewal tests for the storage model only."""
import datetime
import importlib.util
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

_PACKAGE = "_courtmon_trial_period_fixture"
_ROOT = Path(__file__).resolve().parents[1] / "admincenter"
_package = types.ModuleType(_PACKAGE)
_package.__path__ = [str(_ROOT)]
sys.modules[_PACKAGE] = _package
_key = _PACKAGE + ".storage"
_spec = importlib.util.spec_from_file_location(_key, _ROOT / "storage.py")
S = importlib.util.module_from_spec(_spec)
sys.modules[_key] = S
_spec.loader.exec_module(S)

D=datetime.datetime
delta=datetime.timedelta
start=D(2027,1,25,12,34,56)
trial=start+delta(days=7)
fmt=lambda v:v.strftime("%Y-%m-%d %H:%M:%S")
class TrialModel(unittest.TestCase):
 def setUp(self):
  env=patch.dict(os.environ,{},clear=True);env.start();self.addCleanup(env.stop)
  self.st=S.Storage(":memory:");self.addCleanup(self.st.conn.close)
  self.f=self.st._create_firm_locked("fixture",seats=1,days=7,period_days=30,price="2000.00",now=start)
  # The real account creation sets both values to exactly this UTC second.
  # This is a minimal local fixture projection; no account or login code runs.
  self.st.conn.execute("CREATE TABLE personal_accounts(firm_id INTEGER PRIMARY KEY,created_at INTEGER NOT NULL,trial_until INTEGER NOT NULL)")
  self.trial_epoch=int(trial.replace(tzinfo=datetime.timezone.utc).timestamp())
  self.st.conn.execute("INSERT INTO personal_accounts VALUES(?,?,?)",(self.f,self.trial_epoch-7*86400,self.trial_epoch))
  self.st.conn.commit()
  self.assertEqual(self.st.firm(self.f)["paid_until"],fmt(trial))
 def credit(self,when,external="fixture-payment",firm=None):
  with patch.object(S,"_utcnow",return_value=when):
   return self.st.record_payment(firm or self.f,"fixture-only",external,"2000.00",30)
 def ledger(self):
  actual_trial=self.st.conn.execute("SELECT trial_until FROM personal_accounts WHERE firm_id=?",(self.f,)).fetchone()[0]
  self.assertEqual(actual_trial,self.trial_epoch)
  return self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0]
 def test_early_payment_replaces_remaining_free_trial(self):
  actual=self.credit(start+delta(days=2))
  self.assertEqual(actual,fmt(start+delta(days=32)))
  self.assertEqual(self.st.firm(self.f)["paid_until"],actual)
  self.assertEqual(self.ledger(),1)
 def test_entitlement_boundary_and_replacement(self):
  before=self.st.personal_entitlement(self.f,trial-delta(seconds=1))
  self.assertEqual((before["trial_status"],before["subscription_kind"]),("active","trial"))
  self.assertTrue(before["trial_payment_allowed"])
  at_end=self.st.personal_entitlement(self.f,trial)
  self.assertEqual((at_end["trial_status"],at_end["subscription_kind"]),("expired","inactive"))
  self.credit(start+delta(days=2))
  paid=self.st.personal_entitlement(self.f,start+delta(days=2))
  self.assertEqual((paid["trial_status"],paid["subscription_kind"]),("replaced","paid"))
  self.assertEqual(paid["effective_until"],start+delta(days=32))
  self.assertEqual(self.st.personal_entitlement(self.f,start+delta(days=32))["subscription_kind"],"inactive")
 def test_unavailable_state_does_not_create_payment_or_entitlement(self):
  self.st.conn.execute("UPDATE personal_accounts SET trial_until=trial_until-1");self.st.conn.commit()
  self.assertEqual(self.st.personal_entitlement(self.f,start)["subscription_kind"],"unavailable")
  with self.assertRaises(ValueError):self.credit(start+delta(days=1))
  self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)
 def test_exact_trial_end_and_thirty_day_boundary(self):
  self.assertEqual(self.credit(trial),fmt(D(2027,3,3,12,34,56)))
  self.assertEqual((self.st._parse(self.st.firm(self.f)["paid_until"])-trial).total_seconds(),30*86400)
 def test_after_trial_expiry_adds_from_new_credit(self):
  credit=trial+delta(seconds=1)
  self.assertEqual(self.credit(credit),fmt(credit+delta(days=30)))
 def test_active_paid_renewal_and_prior_retry(self):
  first=self.credit(start+delta(days=2),"fixture-first")
  later=self.credit(trial+delta(days=20),"fixture-second")
  self.assertEqual(later,fmt(start+delta(days=62)))
  self.assertEqual(self.credit(trial+delta(days=22),"fixture-first"),first)
  self.assertEqual(self.st.firm(self.f)["paid_until"],later)
  self.assertEqual(self.ledger(),2)
 def test_duplicate_same_payment_never_extends(self):
  first=self.credit(start+delta(days=2))
  self.assertEqual(self.credit(trial+delta(days=40)),first)
  self.assertEqual(self.st.firm(self.f)["paid_until"],first)
  self.assertEqual(self.ledger(),1)
 def test_other_fixture_firm_cannot_reuse_payment_id(self):
  self.credit(start+delta(days=2))
  other=self.st._create_firm_locked("fixture-other",days=7,period_days=30,price="2000.00",now=start);self.st.conn.commit()
  with self.assertRaises(ValueError):self.credit(start+delta(days=3),firm=other)
  self.assertEqual(self.st.firm(other)["paid_until"],fmt(trial))
  self.assertEqual(self.ledger(),1)
 def test_rollback_of_credit_does_not_consume_trial(self):
  self.st.conn.execute("BEGIN IMMEDIATE")
  with patch.object(S,"_utcnow",return_value=start+delta(days=2)):
   self.st._record_payment_locked(self.f,"fixture-only","fixture-rollback","2000.00",30)
  self.st.conn.rollback()
  self.assertEqual(self.st.firm(self.f)["paid_until"],fmt(trial));self.assertEqual(self.ledger(),0)
  self.assertEqual(self.credit(start+delta(days=2),"fixture-rollback"),fmt(start+delta(days=32)))

if __name__ == "__main__":
    unittest.main()
