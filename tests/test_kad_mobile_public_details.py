"""Offline contract-only KAD detail tests. No LAN, source or production data."""
import copy
from datetime import datetime
import json

import pytest

from courtmon.kad_mobile_public_details import CAPABILITY, project_kad_public_details
from courtmon.public_case_details import project_details
from courtmon.personal_lan import _validated_public_details, PublicDetailError

CID = "aaaa1111-2222-3333-4444-555566667777"
URL = f"https://kad.arbitr.ru/Card/{CID}"
NUM = "А40-1/2027"
STAMP = "2026-12-24 13:15"
NOW = datetime(2026,12,24,13,30)


def slot(eid="event-a", proceeding="instance-a", incoming="", **kw):
    return {"hearing_date": "2026-12-25", "hearing_time": "12:30",
            "hearing_type": "hearing", "room": "зал 303", "court": "Арбитражный суд",
            "proceeding": "первая инстанция", "proceeding_id": proceeding,
            "incoming_id": incoming, "source_event_ids": [eid], "observed": True, **kw}


def envelope(**kw):
    obj = {"version":1,"source_url": URL,"card_id":CID,"number":NUM,"checked_at":STAMP,"observation_id":"check-run-1",
           "participants":[{"role":"Кредитор (заявитель)","name":"ООО Публичное",
                            "inn":"1234567890","client":True,"note":"PRIVATE"},
                           {"role":"Должник","name":"ООО Должник"},
                           {"role":"Третье лицо","name":"Публичное третье лицо"},
                           {"role":"Иное лицо","name":"Публичное иное лицо"}],
           "participants_complete":True,"hearings_complete":True,
           "hearings":[slot(),slot("event-b","instance-b",hearing_time=None)],
           "notes":"PRIVATE","file_path":"PRIVATE","token":"PRIVATE"}
    obj.update(kw)
    return {"kad_mobile_public":obj, "kad_mobile_observation":{"version":1,"observation_id":"check-run-1",
        "checked_at":STAMP,"result":"complete"}}


def project(data=None, **kw):
    args=dict(source_url=URL,case_number=NUM,check_status="ok",last_checked=STAMP,last_ok=STAMP,
              snapshot_raw=json.dumps(envelope() if data is None else data),
              capability=CAPABILITY,explicit_details_grant=True,
              now=NOW,max_age_minutes=60)
    args.update(kw)
    return project_kad_public_details(**args)


def test_all_published_roles_slots_and_no_private_fields():
    result=project()
    assert result["participants_complete"] and result["hearings_complete"]
    assert {p["role"] for p in result["participants"]} == {
        "creditor_applicant","debtor","third_party","other_party"}
    assert len(result["hearings"]) == 2
    assert {h["proceeding_id"] for h in result["hearings"]} == {"instance-a","instance-b"}
    assert result["hearings"][1]["hearing_time"] is None
    assert "PRIVATE" not in str(result) and "1234567890" not in str(result)
    assert all(set(p)=={"role","name"} for p in result["participants"])


def test_litigation_roles_exact_and_namesakes_not_merged():
    parts=[{"role":"Истец/заявитель","name":"Одинаковое имя"},
           {"role":"Ответчик/должник","name":"Одинаковое имя"},
           {"role":"Истец/заявитель","name":"Одинаковое имя"}]
    result=project(envelope(participants=parts))
    assert [p["role"] for p in result["participants"]]==[
        "plaintiff_applicant","defendant_debtor","plaintiff_applicant"]


def test_redacted_contacts_and_unknown_roles_not_exported():
    parts=[{"role":"Кредитор (заявитель)","name":"Данные скрыты"},
           {"role":"Должник","name":"Иванов адрес 123"},
           {"role":"Локальный доверитель","name":"PRIVATE_PERSON"},
           {"role":[],"name":"PRIVATE_PERSON"},
           {"role":"Иное лицо","name":"ООО Публичное"}]
    result=project(envelope(participants=parts))
    assert not result["participants_complete"]
    assert len(result["participants"])==1
    assert "PRIVATE_PERSON" not in str(result)


def test_grant_and_future_capability_required_v5_never_accepts_schema():
    assert project(explicit_details_grant=False) is None
    assert project(explicit_details_grant=1) is None
    assert project(capability=5) is None
    assert project(capability="v5") is None
    with pytest.raises(PublicDetailError):
        _validated_public_details(project())
    assert project_details(source_url=URL,case_number=NUM,next_hearing="2026-12-25",
                           snapshot_raw=json.dumps(envelope()),check_status="ok",
                           last_checked=STAMP,last_ok=STAMP) is None


def test_existing_legacy_kad_snapshot_not_identity_fresh_envelope():
    old={"arb_parties":[["Кредитор (заявитель)","ООО Старое","123"]],
         "arb_hearings":{"version":1,"card_id":CID,"number":NUM,"items":[]}}
    assert project(old) is None
    assert project({}) is None


def test_source_url_wrong_identity_query_credentials_or_http_fail_closed():
    for url in [URL+"?token=private",URL+"#fragment",URL.replace("https:","http:"),
                URL.replace("kad.arbitr.ru","kad.arbitr.ru.evil"),
                URL.replace("kad.arbitr.ru","user@kad.arbitr.ru"),
                URL.replace(CID,"bbbb1111-2222-3333-4444-555566667777")]:
        assert project(source_url=url) is None
    assert project(case_number="А40-2/2027") is None
    assert project(envelope(card_id="wrong")) is None
    assert project(envelope(source_url=URL+"?x=1")) is None


def test_exact_atomic_timestamp_and_freshness_not_just_status_ok():
    assert project(check_status="partial") is None
    assert project(check_status="error") is None
    assert project(last_ok="2026-12-24 13:16") is None
    assert project(envelope(checked_at="2026-12-24 13:14")) is None
    assert project(now=datetime(2026,12,24,14,16)) is None
    assert project(now=datetime(2026,12,24,13,14)) is None
    assert project(max_age_minutes=True) is None


def test_publication_date_never_appointment_and_unknown_time_not_midnight():
    bad=slot("bad",hearing_date=None,event_date="2026-12-25")
    good=slot("good",hearing_time=None)
    result=project(envelope(hearings=[bad,good]))
    assert not result["hearings_complete"]
    assert len(result["hearings"])==1 and result["hearings"][0]["hearing_time"] is None


def test_distinct_nested_proceedings_and_same_event_identity_shared():
    result=project(envelope(hearings=[slot("shared","instance-a","incoming-a"),
                                     slot("shared","instance-a","incoming-b"),
                                     slot("shared","instance-b","incoming-a")]))
    assert result["hearings_complete"] and len(result["hearings"])==3
    assert len({(h["proceeding_id"],h["incoming_id"]) for h in result["hearings"]})==3


def test_conflicting_same_source_scope_no_arbitrary_winner():
    result=project(envelope(hearings=[slot(),slot(room="зал 304"),slot("other","instance-b")]))
    assert not result["hearings_complete"]
    assert len(result["hearings"])==1 and result["hearings"][0]["proceeding_id"]=="instance-b"


def test_invalid_metadata_and_previous_unconfirmed_appointments_do_not_leak():
    rows=[slot("1",observed=False),slot("2",hearing_type=[]),slot("3",hearing_time="25:00"),
          slot("4",proceeding="",source_event_ids=[]),slot("5",room="PRIVATE@example.org"),
          slot("6",incoming="BAD ID")]
    result=project(envelope(hearings=rows))
    assert not result["hearings_complete"] and len(result["hearings"])==1
    assert result["hearings"][0]["room"]=="" and "PRIVATE" not in str(result)


def test_explicit_empty_required_for_complete_empty_arrays():
    result=project(envelope(participants=[],hearings=[]))
    assert not result["participants_complete"] and not result["hearings_complete"]
    result=project(envelope(participants=[],hearings=[],participants_explicit_empty=True,
                            hearings_explicit_empty=True))
    assert result["participants_complete"] and result["hearings_complete"]


def test_malformed_snapshot_fails_closed():
    assert project(snapshot_raw="{oops") is None
    assert project(snapshot_raw=None) is None
    assert project(envelope(version=True)) is None
    assert project(envelope(participants={})) is None


def test_generation_marker_required_and_never_exported():
    data=envelope()
    assert "kad_mobile_observation" not in project(data)
    assert "observation_id" not in project(data)
    without=copy.deepcopy(data);without.pop("kad_mobile_observation")
    assert project(without) is None
    for changes in ({"observation_id":"another"}, {"checked_at":"2026-12-24 13:16"},
                    {"result":"unavailable"}, {"version":True}, {"extra":"PRIVATE"}):
        altered=copy.deepcopy(data);altered["kad_mobile_observation"].update(changes)
        assert project(altered) is None
