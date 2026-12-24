"""Pure synthetic marker/state machine; no filesystem, network or process launches."""
import json
from dataclasses import replace
import pytest
from courtmon import commercial_update_health as H

M = H.Marker("a"*32, "0.69.3-b211", "0.69.3-b212", "b"*64, "c"*64, "d"*64)
S = H.Snapshot(M.candidate, M.previous, M.candidate_manifest, M.previous_manifest,
               M.pre_switch_backup, True, True, True, True, True, True,
               True, True, True, True, True, True, False)
P = H.ProcessIdentity(123, 123456789012345)
O = H.Observation(M.attempt, M.candidate, M.candidate_manifest, H.Status.STARTUP_CRASH,
                  True, P, P, False, False)
READY = H.Readiness(True, True, True, True, True, True)


def test_marker_roundtrip_and_strict_validation():
    encoded = H.encode_marker(M)
    assert H.parse_marker(encoded) == M
    assert H.encode_marker(H.parse_marker(encoded)) == encoded
    for bad in (b"", b"{}", b"x"*2049, b"\xff", encoded.replace(b'"attempt":',b'"attempt":"x","attempt":'),
                encoded.replace(b'"schema":',b'"extra":1,"schema":')):
        with pytest.raises(H.InvalidMarker):
            H.parse_marker(bad)
    for m in (replace(M,candidate="0.69.3-b210"), replace(M,candidate="../x"),
              replace(M,attempt="bad"),replace(M,previous_manifest="x")):
        with pytest.raises(H.InvalidMarker):
            H.encode_marker(m)
        assert H.decide(m,S,O) is H.Decision.HOLD


def test_before_pointer_activation_not_rollback():
    assert H.decide(M,replace(S,current=M.previous),O) is H.Decision.NOT_ACTIVATED


@pytest.mark.parametrize("field,value",[
    ("previous","0.69.3-b200"),("candidate_manifest","x"),("previous_manifest","x"),
    ("pre_switch_backup","x"),("candidate_history_verified",False),("previous_history_verified",False)])
def test_wrong_pointer_history_or_backup_is_hold(field,value):
    assert H.decide(M,replace(S,**{field:value}),O) is H.Decision.HOLD


def test_correlated_alive_ready_ack_healthy_without_payment():
    o=replace(O,status=H.Status.READY,process_alive=True,readiness=READY)
    assert H.decide(M,S,o) is H.Decision.HEALTHY
    # License state is intentionally not an input; a real responsive account gate can be ready.
    assert H.decide(M,S,replace(o,readiness=replace(READY,event_loop_heartbeat=False))) is H.Decision.HOLD
    assert H.decide(M,S,replace(o,readiness=replace(READY,real_gui_launch=False))) is H.Decision.HOLD


@pytest.mark.parametrize("field,value",[("attempt","f"*32),("candidate","0.69.3-b213"),
    ("candidate_manifest","e"*64),("supervised",False),("observed_process",H.ProcessIdentity(123,999)),
    ("expected_process",H.ProcessIdentity(True,123))])
def test_untrusted_or_reused_process_ack_denied(field,value):
    assert H.decide(M,S,replace(O,**{field:value})) is H.Decision.HOLD


def test_normal_clean_license_and_unknown_do_not_trigger():
    for state in (H.Status.CLEAN_EXIT,H.Status.LICENSE_EXIT,H.Status.UNKNOWN):
        assert H.decide(M,S,replace(O,status=state)) is H.Decision.HOLD
    assert H.decide(M,S,replace(O,status=H.Status.STARTING)) is H.Decision.WAIT


@pytest.mark.parametrize("alive",[True,None,0])
def test_alive_unknown_or_nonbool_process_never_recover(alive):
    assert H.decide(M,S,replace(O,process_alive=alive)) is H.Decision.WAIT


def test_only_confirmed_spawn_failure_or_exact_crash_eligible():
    assert H.decide(M,S,O) is H.Decision.RECOVERY_ELIGIBLE
    spawn=replace(O,status=H.Status.SPAWN_FAILED,expected_process=None,observed_process=None)
    assert H.decide(M,S,spawn) is H.Decision.RECOVERY_ELIGIBLE
    assert H.decide(M,S,replace(spawn,observed_process=P)) is H.Decision.HOLD
    assert H.decide(M,S,replace(O,observed_process=None)) is H.Decision.HOLD


@pytest.mark.parametrize("field",["previous_installed_verified","current_db_compatible","fresh_backup_verified",
                                  "no_pending_restore_or_move"])
def test_failed_recovery_prechecks_hold(field):
    assert H.decide(M,replace(S,**{field:False}),O) is H.Decision.HOLD


@pytest.mark.parametrize("field",["recovery_gui_lock_owned","previous_process_exited","admitted_operations_idle",
                                  "workers_idle","qthreads_idle","editors_closed"])
def test_idle_drain_gate_waits(field):
    assert H.decide(M,replace(S,**{field:False}),O) is H.Decision.WAIT_FOR_DRAIN


def test_possible_writes_or_repeated_attempt_never_recover():
    for writes in (True,None,0):
        assert H.decide(M,S,replace(O,writes_possible=writes)) is H.Decision.HOLD
    assert H.decide(M,replace(S,recovery_already_attempted=True),O) is H.Decision.HOLD
