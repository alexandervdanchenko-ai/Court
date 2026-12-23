"""Pure synthetic startup-health contract tests, not an installed program."""
from dataclasses import replace
import unittest

from courtmon.commercial_health_contract import (
    FailureObservation, HealthChallenge, HealthContractError, HealthObservation,
    PreparedSwitch, ProcessIdentity, SignedVersionIdentity, StartupHealthFixture, health_ok_proof,
)

PREVIOUS = SignedVersionIdentity("1.2.3-b100", "22"*32, "33"*32, "44"*32)
TARGET = SignedVersionIdentity("1.2.4-b101", "55"*32, "66"*32, "77"*32)
PLAN = PreparedSwitch("11"*32, PREVIOUS, TARGET, "88"*32)
PROCESS = ProcessIdentity(42, 123456789, TARGET.executable_sha256)
HEALTH = HealthObservation(TARGET, PROCESS, True, True, True, True)
FAILURE = FailureObservation(PROCESS, True, "verified_startup_crash", TARGET, PREVIOUS,
    True, True, True, True, True, PLAN.pre_switch_backup_sha256, True, True, True, True)


class StartupHealthContractTests(unittest.TestCase):
    def setUp(self):
        self.clock=1000.0
        self.f=StartupHealthFixture(PLAN,now=lambda:self.clock)
        self.challenge=self.f.launch(PROCESS)
        self.proof=health_ok_proof(self.challenge)

    def fresh(self):
        f=StartupHealthFixture(PLAN,now=lambda:self.clock)
        c=f.launch(PROCESS)
        return f,c

    def test_canonical_fixed_hmac_vector(self):
        c=HealthChallenge("aa"*16,PLAN,PROCESS,bytes(range(32)))
        self.assertEqual(health_ok_proof(c).hex(),
                         "7330f41574231e935e64072f724557806071e94c8bf01ecd6a74c92c52452938")
        self.assertNotIn("secret",repr(c))

    def test_healthy_once_and_no_rollback_afterward(self):
        self.assertTrue(self.f.accept_health(self.proof,HEALTH))
        self.assertEqual(self.f.phase,"healthy")
        self.assertFalse(self.f.accept_health(self.proof,HEALTH))
        with self.assertRaises(HealthContractError):
            self.f.authorize_recovery(FAILURE)
        with self.assertRaises(HealthContractError):
            self.f.launch(PROCESS)

    def test_proof_wrong_nonce_key_scope_version_manifest_archive_backup(self):
        variants=[
            replace(self.challenge,attempt_id="ff"*16),
            replace(self.challenge,secret=b"x"*32),
            replace(self.challenge,prepared=replace(PLAN,scope_digest="99"*32)),
            replace(self.challenge,prepared=replace(PLAN,previous=replace(PREVIOUS,signed_manifest_sha256="99"*32))),
            replace(self.challenge,prepared=replace(PLAN,target=replace(TARGET,vid="1.2.5-b102"))),
            replace(self.challenge,prepared=replace(PLAN,target=replace(TARGET,signed_manifest_sha256="99"*32))),
            replace(self.challenge,prepared=replace(PLAN,target=replace(TARGET,archive_sha256="99"*32))),
            replace(self.challenge,prepared=replace(PLAN,pre_switch_backup_sha256="99"*32)),
            replace(self.challenge,successor=replace(PROCESS,pid=43)),
        ]
        for variant in variants:
            with self.subTest(category="proof binding"):
                self.assertFalse(self.f.accept_health(health_ok_proof(variant),HEALTH))
        self.assertFalse(self.f.accept_health(b"x"*32,HEALTH))
        self.assertTrue(self.f.accept_health(self.proof,HEALTH))

    def test_same_pid_reused_after_exit_and_wrong_peer_rejected(self):
        for candidate in (replace(PROCESS,pid=43),replace(PROCESS,created_ticks=PROCESS.created_ticks+1),
                          replace(PROCESS,image_sha256="99"*32)):
            self.assertFalse(self.f.accept_health(self.proof,replace(HEALTH,observed_peer=candidate)))
        self.assertTrue(self.f.accept_health(self.proof,HEALTH))

    def test_health_requires_verified_image_gui_db_closed_admission(self):
        for name in ("signed_target_verified","gui_event_loop_ready","database_ready","admission_closed_until_health"):
            with self.subTest(gate=name):
                self.assertFalse(self.f.accept_health(self.proof,replace(HEALTH,**{name:False})))
                self.assertFalse(self.f.accept_health(self.proof,replace(HEALTH,**{name:1})))
        self.assertFalse(self.f.accept_health(self.proof,replace(HEALTH,current_target=PREVIOUS)))
        self.assertTrue(self.f.accept_health(self.proof,HEALTH))

    def test_timeout_ignores_late_proof_and_never_rolls_back_live_process(self):
        self.clock+=90
        self.assertFalse(self.f.accept_health(self.proof,HEALTH))
        self.assertEqual(self.f.phase,"timed_out")
        with self.assertRaises(HealthContractError):
            self.f.authorize_recovery(replace(FAILURE,exact_process_exited=False))
        self.assertEqual(self.f.phase,"timed_out")
        with self.assertRaises(HealthContractError):
            self.f.authorize_recovery(replace(FAILURE,observed_successor=replace(PROCESS,created_ticks=1)))
        self.assertEqual(self.f.phase,"timed_out")
        permit=self.f.authorize_recovery(FAILURE)
        self.assertEqual(permit.permitted_previous,PREVIOUS)
        self.assertEqual(self.f.phase,"recovery_consumed")

    def test_each_recovery_gate_strict_requires_true(self):
        names=("previous_signed_history_verified","target_signed_history_verified","previous_not_rejected",
               "exclusive_gui_lock","maintenance_authorized","pre_switch_backup_verified",
               "current_db_compatible","no_mutations_before_health","fresh_backup_verified")
        for name in names:
            for bad in (False,1):
                with self.subTest(gate=name,bad=bad):
                    f,_=self.fresh()
                    with self.assertRaises(HealthContractError):
                        f.authorize_recovery(replace(FAILURE,**{name:bad}))
                    self.assertEqual(f.phase,"blocked")
                    with self.assertRaises(HealthContractError):
                        f.authorize_recovery(FAILURE)

    def test_unsigned_changed_pointer_or_backup_denial(self):
        for obs in (replace(FAILURE,current_target=PREVIOUS),
                    replace(FAILURE,previous=replace(PREVIOUS,archive_sha256="99"*32)),
                    replace(FAILURE,previous=replace(PREVIOUS,signed_manifest_sha256="99"*32)),
                    replace(FAILURE,pre_switch_backup_sha256="99"*32)):
            f,_=self.fresh()
            with self.assertRaises(HealthContractError):
                f.authorize_recovery(obs)
            self.assertEqual(f.phase,"blocked")

    def test_no_auto_downgrade_on_user_exit_login_environment_or_unknown(self):
        for kind in ("normal_exit","license_locked","network_error","manual_cancel","unknown","",None):
            f,_=self.fresh()
            with self.assertRaises(HealthContractError):
                f.authorize_recovery(replace(FAILURE,failure_kind=kind))
            self.assertEqual(f.phase,"blocked")

    def test_one_consumed_signed_recovery_and_wrong_result_denied(self):
        permit=self.f.authorize_recovery(FAILURE)
        self.assertEqual(permit.expected_current,TARGET)
        self.assertEqual(permit.permitted_previous,PREVIOUS)
        self.assertEqual(permit.backup_sha256,PLAN.pre_switch_backup_sha256)
        with self.assertRaises(HealthContractError):
            self.f.authorize_recovery(FAILURE)
        self.f.finish_recovery(permit,PREVIOUS)
        self.assertEqual(self.f.phase,"recovered")
        with self.assertRaises(HealthContractError):
            self.f.authorize_recovery(FAILURE)
        f,_=self.fresh()
        p=f.authorize_recovery(FAILURE)
        with self.assertRaises(HealthContractError):
            f.finish_recovery(p,TARGET)
        self.assertEqual(f.phase,"blocked")
        with self.assertRaises(HealthContractError):
            f.authorize_recovery(FAILURE)

    def test_new_attempt_rejects_old_health_proof(self):
        f,c=self.fresh()
        self.assertNotEqual(c.attempt_id,self.challenge.attempt_id)
        self.assertFalse(f.accept_health(self.proof,HEALTH))
        self.assertTrue(f.accept_health(health_ok_proof(c),HEALTH))

    def test_bad_clock_blocks_automatic_recovery(self):
        self.clock-=1
        with self.assertRaises(HealthContractError):
            self.f.accept_health(self.proof,HEALTH)
        self.assertEqual(self.f.phase,"blocked")
        with self.assertRaises(HealthContractError):
            self.f.authorize_recovery(FAILURE)
        self.clock=1000
        f,_=self.fresh()
        self.clock=float("nan")
        with self.assertRaises(HealthContractError):
            f.observe_deadline()
        self.assertEqual(f.phase,"blocked")

    def test_invalid_target_build_and_image_refused_before_health(self):
        for version in ("../previous","1.2.3-b0","1.2.3-b2147483648"):
            with self.assertRaises(HealthContractError):
                SignedVersionIdentity(version,"11"*32,"22"*32,"33"*32)
        with self.assertRaises(HealthContractError):
            replace(PLAN,target=PREVIOUS)
        f=StartupHealthFixture(PLAN,now=lambda:self.clock)
        with self.assertRaises(HealthContractError):
            f.launch(replace(PROCESS,image_sha256="99"*32))
        self.assertEqual(f.phase,"blocked")


if __name__ == "__main__":
    unittest.main()
