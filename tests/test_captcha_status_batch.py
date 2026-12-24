"""Offline registry CAPTCHA status batch, no browser/permission or live data."""
import sqlite3
import time
from unittest.mock import Mock
import pytest
from courtmon.captcha_center import (
    CAPTCHA, PASSED, WAITING, EXPIRED, SUSPENDED, NONE,
    CaptchaCenter, registry_case_statuses
)

def fixture(count):
    con=sqlite3.connect(":memory:")
    con.row_factory=sqlite3.Row
    center=CaptchaCenter(con)
    con.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY,last_ok TEXT)")
    con.executemany("INSERT INTO cases VALUES(?,?)",
        ((i,"fixture-last-ok" if i%2==0 else "") for i in range(1,count+1)))
    con.commit()
    center.request_manual("a-passed",[1,2],CAPTCHA,checkpoint={"private":"fixture"},now=1)
    center.mark_passed("a-passed",now=2)
    center.request_manual("b-waiting",[1,3,"4"]+list(range(7,count+1,2)),CAPTCHA,now=3)
    center.request_manual("c-expired",[1,4,5],CAPTCHA,now=3)
    center.mark_expired("c-expired",now=4)
    center.request_manual("d-suspended",[5,6],CAPTCHA,now=4)
    center.mark_suspended("d-suspended",now=5)
    return con,center,con.execute("SELECT id,last_ok FROM cases ORDER BY id DESC").fetchall()

@pytest.mark.parametrize("count",[170,500])
def test_registry_batch_matches_exact_legacy_and_query_budget(count):
    con,center,cases=fixture(count)
    try:
        queries=[]
        con.set_trace_callback(lambda q:queries.append(q) if q.lstrip().upper().startswith("SELECT") else None)
        before=con.total_changes
        start=time.perf_counter()
        legacy={c["id"]:center.case_status(c["id"]) for c in cases}
        legacy_seconds=time.perf_counter()-start
        assert len(queries)==2*count
        queries.clear()
        start=time.perf_counter()
        batched=registry_case_statuses(center,cases)
        batch_seconds=time.perf_counter()-start
        assert len(queries)==1
        assert batched==legacy and list(batched)==list(legacy)
        assert con.total_changes==before
        assert batched[1]["site"]=="b-waiting" and batched[1]["state"]==WAITING
        assert batched[2]["state"]==PASSED and batched[2]["last_ok"]=="fixture-last-ok"
        assert batched[4]["site"]=="c-expired" and batched[4]["state"]==EXPIRED # string "4" not integer
        assert batched[5]["site"]=="c-expired" and batched[6]["state"]==SUSPENDED
        assert batched[count]["state"]==NONE
        assert all("checkpoint" not in v and "case_ids" not in v and "fixture" not in str(v.get("checkpoint","")) for v in batched.values())
        print(f"registry {count}: legacy {2*count} SELECTs {legacy_seconds:.6f}s; batch 1 SELECT {batch_seconds:.6f}s")
    finally:
        con.close()

def test_empty_and_absent_center_no_reads():
    con,center,cases=fixture(8)
    try:
        queries=[];con.set_trace_callback(queries.append)
        assert registry_case_statuses(center,[])=={}
        assert registry_case_statuses(None,cases)=={}
        assert queries==[]
    finally:
        con.close()

def test_corrupt_later_row_preserves_legacy_per_case_isolation():
    con,center,cases=fixture(8)
    try:
        con.execute("UPDATE captcha_requests SET case_ids='not-json' WHERE site='c-expired'")
        con.commit()
        legacy={}
        for case in cases:
            try:legacy[case["id"]]=center.case_status(case["id"])
            except (ValueError,TypeError):pass
        assert 1 in legacy and 4 not in legacy
        assert registry_case_statuses(center,cases)==legacy
    finally:
        con.close()

def test_old_center_or_missing_snapshot_column_falls_back():
    con,center,cases=fixture(8)
    try:
        expected={c["id"]:center.case_status(c["id"]) for c in cases}
        old=Mock(spec=["case_status"])
        old.case_status.side_effect=center.case_status
        assert registry_case_statuses(old,cases)==expected
        assert registry_case_statuses(center,[{"id":c["id"]} for c in cases])==expected
    finally:
        con.close()
