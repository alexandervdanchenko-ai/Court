"""Offline in-memory transactional acceptance for dormant KAD mobile writer."""
import json
import sqlite3
from datetime import datetime

import pytest

from courtmon import kad_mobile_observation_fixture as W
from courtmon.kad_mobile_public_details import CAPABILITY, project_kad_public_details

CID = "aaaa1111-2222-3333-4444-555566667777"
URL = f"https://kad.arbitr.ru/Card/{CID}"
NUM = "А40-1/2027"
STAMP = "2026-12-24 13:15"


@pytest.fixture
def db():
    conn=sqlite3.connect(":memory:")
    conn.execute("""CREATE TABLE cases(id INTEGER PRIMARY KEY,url TEXT,number TEXT,
      site_snapshot TEXT,last_checked TEXT,last_ok TEXT,check_status TEXT,check_error TEXT,
      client TEXT,notes TEXT)""")
    conn.execute("INSERT INTO cases VALUES(1,?,?,?,?,?,?,?,?,?)",(
        URL,NUM,json.dumps({"arb_parties":[["Кредитор","OLD","123"]],"unrelated":"LOCAL"}),
        "2026-12-24 12:00","2026-12-24 12:00","ok",None,"PRIVATE_CLIENT","PRIVATE_NOTE"))
    conn.commit()
    yield conn
    conn.close()


def source(**kw):
    d={"source_url": URL,"card_id":CID,"number":NUM,"checked_at":STAMP,
       "observation_id":"check-run-1","identity_verified":True,
       "party_coverage_verified":True,"appointments_coverage_verified":True,
       "scope_coverage_verified":True,
       "participants":[{"role":"Кредитор (заявитель)","name":"ООО Публичное",
                        "inn":"1234567890","note":"PRIVATE_PARTY"}],
       "hearings":[{"hearing_date":"2026-12-25","hearing_time":None,"hearing_type":"hearing",
                    "room":"зал 303","court":"Арбитражный суд","proceeding_id":"inst-a",
                    "proceeding":"первая инстанция","source_event_ids":["ev-1"],
                    "incoming_id":"","observed":True,"file":"PRIVATE_FILE"}],
       "token":"PRIVATE_TOKEN"}
    d.update(kw)
    return d


def projection(db):
    b=W.capture_before(db,1)
    return project_kad_public_details(source_url=b.url,case_number=b.number,
        check_status=b.check_status,last_checked=b.last_checked,last_ok=b.last_ok,
        snapshot_raw=b.site_snapshot,capability=CAPABILITY,explicit_details_grant=True,
        now=datetime(2026,12,24,13,16),max_age_minutes=60)


def test_atomic_status_snapshot_only_public_allowlist_and_old_local_fields_untouched(db):
    before=W.capture_before(db,1)
    assert W.commit_verified_fixture(db,before,source())=="committed"
    after=W.capture_before(db,1)
    assert after.last_ok==after.last_checked==STAMP and after.check_status=="ok"
    raw=json.loads(after.site_snapshot)
    assert raw["unrelated"]=="LOCAL" and raw["arb_parties"]==json.loads(before.site_snapshot)["arb_parties"]
    envelope=raw["kad_mobile_public"]
    assert envelope["observation_id"]=="check-run-1"
    assert "PRIVATE" not in str(envelope) and "1234567890" not in str(envelope)
    assert db.execute("SELECT client,notes FROM cases WHERE id=1").fetchone()==("PRIVATE_CLIENT","PRIVATE_NOTE")
    details=projection(db)
    assert details["participants"][0]["role"]=="creditor_applicant"
    assert details["hearings"][0]["hearing_time"] is None


@pytest.mark.parametrize("flag",W._PROOFS)
def test_missing_evidence_no_change_even_if_previous_status_ok(db,flag):
    before=W.capture_before(db,1)
    assert W.commit_verified_fixture(db,before,source(**{flag:False}))=="rejected"
    assert W.capture_before(db,1)==before and projection(db) is None


def test_wrong_card_number_and_invalid_url_leave_previous(db):
    before=W.capture_before(db,1)
    for observation in [source(card_id="wrong"),source(number="А40-2/2027"),
                        source(source_url=URL+"?token=private"),source(checked_at="bad")]:
        assert W.commit_verified_fixture(db,before,observation)=="rejected"
        assert W.capture_before(db,1)==before


def test_same_minute_failure_retains_payload_but_revokes_fresh_projection(db):
    before=W.capture_before(db,1)
    assert W.commit_verified_fixture(db,before,source())=="committed"
    good=W.capture_before(db,1)
    assert projection(db) is not None
    assert W.commit_failure_fixture(db,good,checked_at=STAMP,status="partial")=="committed"
    failure=W.capture_before(db,1)
    assert failure.site_snapshot==good.site_snapshot and failure.last_ok==good.last_ok
    assert failure.check_status=="partial" and projection(db) is None
    assert W.commit_verified_fixture(db,good,source(observation_id="check-run-2"))=="conflict"


def test_concurrent_case_update_cas_no_overwrite(db):
    before=W.capture_before(db,1)
    db.execute("UPDATE cases SET site_snapshot=? WHERE id=1",(json.dumps({"new_local":True}),))
    db.commit()
    changed=W.capture_before(db,1)
    assert W.commit_verified_fixture(db,before,source())=="conflict"
    assert W.capture_before(db,1)==changed


def test_concurrent_reassignment_and_deletion_cas(db):
    before=W.capture_before(db,1)
    db.execute("UPDATE cases SET number=? WHERE id=1",("А40-2/2027",))
    db.commit()
    after=W.capture_before(db,1)
    assert W.commit_verified_fixture(db,before,source())=="conflict"
    assert W.capture_before(db,1)==after
    db.execute("DELETE FROM cases WHERE id=1"); db.commit()
    assert W.commit_failure_fixture(db,after,checked_at=STAMP,status="error")=="conflict"


def test_same_minute_generation_cas_and_replay(db):
    before=W.capture_before(db,1)
    assert W.commit_verified_fixture(db,before,source())=="committed"
    current=W.capture_before(db,1)
    assert W.commit_verified_fixture(db,before,source(observation_id="second"))=="conflict"
    assert W.commit_verified_fixture(db,current,source())=="rejected"
    assert W.commit_verified_fixture(db,current,source(observation_id="second"))=="committed"
    assert json.loads(W.capture_before(db,1).site_snapshot)["kad_mobile_public"]["observation_id"]=="second"


def test_invalid_rows_and_empty_unproven_fail_closed(db):
    before=W.capture_before(db,1)
    for observation in [source(participants=[]),source(hearings=[]),
                        source(participants=[{"role":"Кредитор (заявитель)","name":"Данные скрыты"}]),
                        source(hearings=[{"hearing_date":"2026-12-25","hearing_time":"25:00"}])]:
        assert W.commit_verified_fixture(db,before,observation)=="rejected"
    assert W.capture_before(db,1)==before


def test_explicit_source_empty_can_commit_only_with_coverage_proof(db):
    before=W.capture_before(db,1)
    assert W.commit_verified_fixture(db,before,source(participants=[],hearings=[],
        participants_explicit_empty=True,hearings_explicit_empty=True))=="committed"
    d=projection(db)
    assert d["participants_complete"] and d["hearings_complete"]
    assert not d["participants"] and not d["hearings"]


def test_invalid_old_snapshot_is_not_overwritten(db):
    db.execute("UPDATE cases SET site_snapshot='malformed' WHERE id=1"); db.commit()
    before=W.capture_before(db,1)
    assert W.commit_verified_fixture(db,before,source())=="rejected"
    assert W.capture_before(db,1)==before


def test_older_observation_rejected(db):
    before=W.capture_before(db,1)
    assert W.commit_verified_fixture(db,before,source(checked_at="2026-12-24 11:00"))=="rejected"
    assert W.commit_failure_fixture(db,before,checked_at="2026-12-24 11:00",status="error")=="rejected"
    assert W.capture_before(db,1)==before


def test_trigger_failure_rolls_back_both_payload_and_timestamps(db):
    before=W.capture_before(db,1)
    db.execute("""CREATE TRIGGER fail_update BEFORE UPDATE ON cases
                  BEGIN SELECT RAISE(ABORT,'PRIVATE_VALUE'); END""")
    with pytest.raises(W.ObservationError) as err:
        W.commit_verified_fixture(db,before,source())
    assert "PRIVATE_VALUE" not in str(err.value)
    assert W.capture_before(db,1)==before and not db.in_transaction


def test_reject_on_disk_and_caller_owned_transaction(db,tmp_path):
    disk=sqlite3.connect(tmp_path/"synthetic.db")
    try:
        with pytest.raises(W.ObservationError):
            W.capture_before(disk,1)
    finally:
        disk.close()
    before=W.capture_before(db,1)
    db.execute("BEGIN")
    with pytest.raises(W.ObservationError):
        W.commit_verified_fixture(db,before,source())
    assert db.in_transaction
    db.rollback()
