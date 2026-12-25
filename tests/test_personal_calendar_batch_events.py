"""Actual local calendar projection, in-memory SQLite only; no application/profile."""
import sqlite3
from datetime import date
from time import perf_counter

import pytest

from courtmon.db import Database
from courtmon.calendar_projection import collect_internal

TODAY = date(2027, 1, 1)


class ScalarAdapter:
    """The original per-case read path, as used by older adapters."""
    def __init__(self, db):
        self.db = db

    def __getattr__(self, name):
        if name == "iter_calendar_events":
            raise AttributeError(name)
        return getattr(self.db, name)


def fixture_database(count):
    # The real Database query methods on a synthetic minimal in-memory
    # schema; bypass constructor/migration/secretstore and all real paths.
    db = Database.__new__(Database)
    db.conn = sqlite3.connect(":memory:")
    db.conn.row_factory = sqlite3.Row
    db.conn.executescript("""
      CREATE TABLE courts(id INTEGER PRIMARY KEY,name TEXT,region TEXT,level TEXT);
      CREATE TABLE cases(id INTEGER PRIMARY KEY,court_id INTEGER,number TEXT,uid TEXT,
        url TEXT,client TEXT,parties TEXT,opponent TEXT,judge TEXT,instance TEXT,
        state TEXT,next_hearing TEXT,last_ok TEXT,check_status TEXT,site_snapshot TEXT);
      CREATE TABLE events(id INTEGER PRIMARY KEY,case_id INTEGER NOT NULL,
        event_date TEXT,event_time TEXT,name TEXT,result TEXT,place TEXT,removed INTEGER,
        missing_since TEXT,detected_at TEXT,ekey TEXT);
      CREATE INDEX events_case ON events(case_id);
      CREATE TABLE deadlines(id INTEGER PRIMARY KEY,case_id INTEGER,done INTEGER,
        due_date TEXT,title TEXT,basis TEXT,note TEXT);
      INSERT INTO courts VALUES (1,'Synthetic court','','district');
      INSERT INTO courts VALUES (2,'Synthetic arbitrazh court','','arbitrazh');
    """)
    cases = [(i, 1, f"SYN-{i}", "", "", "", "", "", "", "Первая инстанция",
              "В производстве", "2027-01-03", "", "ok", "") for i in range(1, count+1)]
    # An archived case and KAD scalar case must not load their ordinary rows.
    cases.extend([
        (count+1, 1, "ARCHIVE", "", "", "", "", "", "", "", "Архив", "2027-01-03", "", "ok", ""),
        (count+2, 2, "А40-1/2027", "", "https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000001",
         "", "", "", "", "", "В производстве", "2027-01-04", "", "ok", ""),
    ])
    db.conn.executemany("INSERT INTO cases VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", cases)
    rows=[]
    for cid in range(1,count+3):
        for day,clock,name,removed,missing in [
            ("03.01.2027","","Беседа",0,None),
            ("02.01.2027","00:00","Судебное заседание",0,None),
            ("02.01.2027","10:30","Предварительное заседание",0,None),
            ("02.01.2027","10:30","Судебное заседание",None,"2027-01-01"),
            ("02.01.2027","11:30","Судебное заседание",1,None),
            ("01.11.2026","12:00","Судебное заседание",0,None),
            ("02.01.2027","14:00","Вынесено определение о заседании",0,None),
        ]:
            rows.append((cid,day,clock,name,"","Зал 1",removed,missing,"2027-01-01",""))
    db.conn.executemany("INSERT INTO events(case_id,event_date,event_time,name,result,place,removed,missing_since,detected_at,ekey) VALUES (?,?,?,?,?,?,?,?,?,?)",rows)
    db.conn.execute("INSERT INTO deadlines VALUES (1,1,0,'2026-12-30','Synthetic deadline','','')")
    db.conn.commit()
    db.conn.execute("PRAGMA query_only=ON")
    return db


def measured(source, db):
    queries=[]
    db.conn.set_trace_callback(lambda sql: queries.append(sql) if "FROM events WHERE case_id" in sql else None)
    try:
        start=perf_counter()
        events=collect_internal(source,today=TODAY)
        elapsed=perf_counter()-start
    finally:
        db.conn.set_trace_callback(None)
    return events,queries,elapsed


@pytest.mark.parametrize("count,expected_batches",[(170,2),(500,5)])
def test_calendar_snapshot_batch_query_count_exact_output(count,expected_batches):
    db=fixture_database(count)
    try:
        original,old_queries,old_time=measured(ScalarAdapter(db),db)
        result,queries,new_time=measured(db,db)
        assert result==original  # exact ordered list, all fields/UIDs/statuses
        assert len(old_queries)==count and len(queries)==expected_batches
        assert all("case_id IN (" in q for q in queries)
        selected=[]
        for q in queries:
            ids=q.split("case_id IN (",1)[1].split(")",1)[0].split(",")
            assert 0<len(ids)<=100
            selected.extend(int(cid) for cid in ids)
        assert selected==list(range(1,count+1))
        first=[e for e in result if e.get("case_ref")=="1" and e["kind"]=="hearing"]
        assert len(first)==4
        assert len({e["uid"] for e in first})==4
        assert sum("all_day" in e for e in first)==1
        assert any(e.get("start") and e["start"].hour==0 for e in first)
        assert any(e["procedural_type"]=="preliminary" for e in first)
        assert any(e["status"]=="unconfirmed" for e in first)
        assert not any(e.get("case_ref")==str(count+1) for e in result)
        kad=[e for e in result if e.get("case_ref")==str(count+2)]
        assert len(kad)==1 and kad[0]["all_day"]==date(2027,1,4)
        assert any(e["kind"]=="deadline" for e in result)
        print(f"synthetic {count} cases: event SELECTs {len(old_queries)} -> {len(queries)}; local collect {old_time*1000:.2f} -> {new_time*1000:.2f} ms")
    finally:
        db.conn.close()


def test_batch_empty_order_boundaries_duplicates_and_invalid_ids():
    db=fixture_database(101)
    try:
        trace=[]
        db.conn.set_trace_callback(trace.append)
        assert list(db.iter_calendar_events([]))==[] and trace==[]
        for invalid in [(1,1),(True,),(0,),(-1,),("1",),(2**63,),("1 OR 1=1",)]:
            with pytest.raises(ValueError):
                list(db.iter_calendar_events(invalid))
        assert trace==[]
        # Reverse ordering and include one absent case; same per-case sort.
        ids=[102]+list(range(101,0,-1))+[9999]
        batches=list(db.iter_calendar_events(ids))
        assert [x[0] for x in batches]==ids
        assert len([q for q in trace if "case_id IN (" in q])==2
        for cid,rows in batches:
            assert [tuple(r) for r in rows]==[tuple(r) for r in db.events(cid)]
        assert batches[-1][1]==[]
    finally:
        db.conn.close()


def test_incomplete_or_wrong_batch_identity_is_not_silently_empty():
    db=fixture_database(2)
    try:
        class Broken(ScalarAdapter):
            def iter_calendar_events(self, ids):
                return iter([])
        with pytest.raises(ValueError,match="Incomplete"):
            collect_internal(Broken(db),today=TODAY)
        class Wrong(ScalarAdapter):
            def iter_calendar_events(self, ids):
                return iter([(999,[])])
        with pytest.raises(ValueError,match="identity mismatch"):
            collect_internal(Wrong(db),today=TODAY)
        class Extra(ScalarAdapter):
            def iter_calendar_events(self, ids):
                return iter(list(db.iter_calendar_events(ids))+[(999,[])])
        with pytest.raises(ValueError,match="Unexpected"):
            collect_internal(Extra(db),today=TODAY)
    finally:
        db.conn.close()


def test_inherited_adapter_honors_overridden_scalar_event_rows():
    db=fixture_database(2)
    try:
        class Override(Database):
            def events(self, cid):
                self.reads.append(cid)
                source=next(r for r in super().events(cid) if r["event_date"]=="02.01.2027" and r["event_time"]=="10:30")
                row=dict(source)
                row.pop("id")
                return [row,row.copy()]

        adapter=Override.__new__(Override)
        adapter.conn=db.conn
        adapter.reads=[]
        baseline=collect_internal(ScalarAdapter(adapter),today=TODAY)
        assert adapter.reads==[1,2]
        adapter.reads.clear()
        actual,queries,_=measured(adapter,db)
        assert actual==baseline and adapter.reads==[1,2]
        assert len(queries)==2 and all("case_id IN (" not in q for q in queries)
        for cid in ("1","2"):
            rows=[r for r in actual if r.get("case_ref")==cid and r.get("source_identity")=="snapshot_only"]
            assert len(rows)==2 and len({r["uid"] for r in rows})==2
        # An instance-level override also must not be bypassed.
        from unittest.mock import patch
        row=dict(next(r for r in db.events(1) if r["event_date"]=="02.01.2027" and r["event_time"]=="10:30"))
        row.pop("id")
        with patch.object(db,"events",return_value=[row,row.copy()]) as overridden:
            actual=collect_internal(db,today=TODAY)
            assert overridden.call_count==2
            assert len([r for r in actual if r.get("case_ref")=="1" and r.get("source_identity")=="snapshot_only"])==2
    finally:
        db.conn.close()


def test_same_case_ids_in_different_database_are_never_shared():
    first=fixture_database(2)
    second=fixture_database(2)
    try:
        before=collect_internal(first,today=TODAY)
        second.conn.execute("PRAGMA query_only=OFF")
        second.conn.execute("UPDATE events SET place='Synthetic second profile room' WHERE case_id=1")
        second.conn.commit()
        second.conn.execute("PRAGMA query_only=ON")
        other=collect_internal(second,today=TODAY)
        assert before!=other
        assert collect_internal(first,today=TODAY)==before
        assert not any("second profile room" in e["location"] for e in before)
        assert any("second profile room" in e["location"] for e in other)
    finally:
        first.conn.close()
        second.conn.close()
