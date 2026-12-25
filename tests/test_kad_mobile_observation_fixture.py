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


DOC = "bbbb1111-2222-3333-4444-555566667777"
DOC_URL = f"https://kad.arbitr.ru/Kad/PdfDocument/{CID}/{DOC}/act.pdf"


def ordinary_slot(**kw):
    base = source()["hearings"][0].copy()
    base["source_event_ids"] = []
    base["ordinary_source_rows"] = [{"source_instance_id": "inst-a",
        "source_court": "Арбитражный суд", "source_row_data_id": "raw-document-marker",
        "source_document_id": DOC, "source_document_url": DOC_URL + "?example=PRIVATE_QUERY",
        "source_event_id": "", "private": "PRIVATE_NOTE"}]
    base.update(kw)
    return base


def test_ordinary_row_document_evidence_atomic_and_not_public_event(db):
    first = ordinary_slot()
    second = ordinary_slot(hearing_date="2026-12-26", hearing_time="12:30")
    before = W.capture_before(db,1)
    assert W.commit_verified_fixture(db,before,source(hearings=[first,second])) == "committed"
    after = W.capture_before(db,1)
    obj = json.loads(after.site_snapshot)["kad_mobile_public"]
    assert obj["observation_id"] == "check-run-1"
    assert after.last_ok == STAMP
    evidence = obj["ordinary_source_evidence"]
    assert [s["hearing_index"] for s in evidence] == [0,1]
    expected = {"source_instance_id":"inst-a","source_court":"Арбитражный суд",
                "source_row_data_id":"raw-document-marker","source_document_id":DOC,
                "source_event_id":""}
    assert [s["rows"] for s in evidence] == [[expected],[expected]]
    assert "PRIVATE" not in str(obj)
    result = projection(db)
    assert len(result["hearings"]) == 2 and result["hearings_complete"]
    assert all(not h["source_event_ids"] for h in result["hearings"])
    assert "ordinary_source_evidence" not in str(result) and DOC not in str(result)


def test_same_slot_evidence_retains_distinct_source_rows(db):
    first = ordinary_slot()
    second = ordinary_slot()
    second["ordinary_source_rows"][0]["source_row_data_id"] = "another-marker"
    before = W.capture_before(db,1)
    assert W.commit_verified_fixture(db,before,source(hearings=[first,second])) == "committed"
    obj = json.loads(W.capture_before(db,1).site_snapshot)["kad_mobile_public"]
    assert len(obj["hearings"]) == 1
    assert [r["source_row_data_id"] for r in obj["ordinary_source_evidence"][0]["rows"]] == [
        "raw-document-marker","another-marker"]


@pytest.mark.parametrize(("key","value"), [
    ("source_instance_id","wrong-instance"), ("source_court","Wrong court"),
    ("source_document_id","cccc1111-2222-3333-4444-555566667777"),
    ("source_document_url",DOC_URL.replace(CID,DOC)),
    ("source_document_url",DOC_URL.replace("kad.arbitr.ru","foreign.invalid")),
    ("source_document_url",""), ("source_row_data_id","bad row"),
    ("source_event_id","raw-document-marker"), ("incoming_id","invented"),
])
def test_bad_ordinary_provenance_rejected_without_new_stamp(db,key,value):
    before = W.capture_before(db,1)
    h = ordinary_slot()
    h["ordinary_source_rows"][0][key] = value
    assert W.commit_verified_fixture(db,before,source(hearings=[h])) == "rejected"
    assert W.capture_before(db,1) == before


def test_ordinary_evidence_never_substitutes_for_coverage_or_real_event(db):
    before = W.capture_before(db,1)
    h = ordinary_slot()
    assert W.commit_verified_fixture(db,before,source(hearings=[h],party_coverage_verified=False)) == "rejected"
    assert W.commit_verified_fixture(db,before,source(hearings=[h],scope_coverage_verified=False)) == "rejected"
    h["source_event_ids"] = ["raw-document-marker"]
    assert W.commit_verified_fixture(db,before,source(hearings=[h])) == "rejected"
    h["source_event_ids"]=[]
    h["incoming_id"]="unproven"
    assert W.commit_verified_fixture(db,before,source(hearings=[h])) == "rejected"
    assert W.capture_before(db,1) == before


def test_missing_document_and_row_marker_stay_explicitly_unknown(db):
    before = W.capture_before(db,1)
    h = ordinary_slot()
    evidence = h["ordinary_source_rows"][0]
    evidence.update(source_row_data_id="", source_document_id="", source_document_url="")
    assert W.commit_verified_fixture(db,before,source(hearings=[h])) == "committed"
    stored = json.loads(W.capture_before(db,1).site_snapshot)["kad_mobile_public"]
    row = stored["ordinary_source_evidence"][0]["rows"][0]
    assert not row["source_row_data_id"] and not row["source_document_id"] and not row["source_event_id"]


def test_ordinary_evidence_previous_generation_retained_on_same_minute_failure(db):
    before = W.capture_before(db,1)
    assert W.commit_verified_fixture(db,before,source(hearings=[ordinary_slot()])) == "committed"
    current = W.capture_before(db,1)
    assert W.commit_failure_fixture(db,current,checked_at=STAMP,status="partial") == "committed"
    assert W.capture_before(db,1).site_snapshot == current.site_snapshot
    assert projection(db) is None


def test_mixed_missing_evidence_and_transaction_failure_preserve_previous(db):
    before = W.capture_before(db,1)
    h = ordinary_slot()
    missing = ordinary_slot(hearing_date="2026-12-26")
    del missing["ordinary_source_rows"]
    assert W.commit_verified_fixture(db,before,source(hearings=[h,missing])) == "rejected"
    assert W.capture_before(db,1) == before
    db.execute("CREATE TRIGGER reject_source BEFORE UPDATE ON cases BEGIN SELECT RAISE(ABORT,'test'); END")
    with pytest.raises(W.ObservationError):
        W.commit_verified_fixture(db,before,source(hearings=[h]))
    assert W.capture_before(db,1) == before and not db.in_transaction


def test_desktop_ok_mobile_incomplete_same_minute_never_freshens_old_payload(db):
    first=W.capture_before(db,1)
    assert W.commit_verified_fixture(db,first,source())=="committed"
    good=W.capture_before(db,1)
    previous=json.loads(good.site_snapshot)
    assert projection(db) is not None
    assert W.commit_desktop_only_ok_fixture(db,good,checked_at=STAMP,observation_id="check-run-2")=="committed"
    missing=W.capture_before(db,1)
    assert missing.last_ok==missing.last_checked==STAMP and missing.check_status=="ok"
    raw=json.loads(missing.site_snapshot)
    assert raw["kad_mobile_public"]==previous["kad_mobile_public"] and raw["unrelated"]=="LOCAL"
    assert raw["kad_mobile_observation"]=={"version":1,"checked_at":STAMP,
        "observation_id":"check-run-2","result":"unavailable"}
    assert projection(db) is None
    assert W.commit_verified_fixture(db,good,source(observation_id="late"))=="conflict"
    assert W.commit_verified_fixture(db,missing,source(observation_id="check-run-1"))=="rejected"
    assert W.commit_verified_fixture(db,missing,source(observation_id="check-run-2"))=="rejected"
    assert W.commit_verified_fixture(db,missing,source(observation_id="check-run-3"))=="committed"
    assert projection(db) is not None
    assert "observation_id" not in projection(db)


def test_desktop_only_generation_write_failure_rolls_back_old_freshness_and_payload(db):
    first=W.capture_before(db,1)
    assert W.commit_verified_fixture(db,first,source())=="committed"
    good=W.capture_before(db,1)
    db.execute("""CREATE TRIGGER reject_generation BEFORE UPDATE ON cases
                  BEGIN SELECT RAISE(ABORT,'PRIVATE_VALUE'); END""")
    with pytest.raises(W.ObservationError) as err:
        W.commit_desktop_only_ok_fixture(db,good,checked_at=STAMP,observation_id="check-run-2")
    assert "PRIVATE_VALUE" not in str(err.value)
    assert W.capture_before(db,1)==good and not db.in_transaction
    assert projection(db) is not None


def test_unknown_local_generation_state_not_overwritten(db):
    first=W.capture_before(db,1)
    assert W.commit_verified_fixture(db,first,source())=="committed"
    good=W.capture_before(db,1)
    data=json.loads(good.site_snapshot)
    data["kad_mobile_observation"]["unexpected"]="PRIVATE"
    db.execute("UPDATE cases SET site_snapshot=? WHERE id=1",(json.dumps(data),));db.commit()
    corrupted=W.capture_before(db,1)
    assert projection(db) is None
    assert W.commit_verified_fixture(db,corrupted,source(observation_id="check-run-2"))=="rejected"
    assert W.commit_desktop_only_ok_fixture(db,corrupted,checked_at=STAMP,observation_id="check-run-2")=="rejected"
    assert W.capture_before(db,1)==corrupted
