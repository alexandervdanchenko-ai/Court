"""Offline personal writs registry read snapshot; no court/network/user DB."""
from datetime import datetime
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from courtmon import writs as WR


NOW = datetime(2027, 1, 20, 12, 0)
SCHEMA = """
CREATE TABLE events (
    id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL,
    event_date TEXT, event_time TEXT, name TEXT, result TEXT, fingerprint TEXT,
    detected_at TEXT, removed INTEGER DEFAULT 0, UNIQUE(case_id, fingerprint)
);
CREATE TABLE writs (
    id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL, kind TEXT NOT NULL DEFAULT 'main',
    source TEXT, site_key TEXT, requested TEXT, request_way TEXT, request_ref TEXT,
    issued TEXT, number TEXT, recipient TEXT, sent TEXT, received TEXT, note TEXT,
    updated_at TEXT, UNIQUE(case_id, site_key)
);
"""


def fixture(count, *, legacy_events=False):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    schema = SCHEMA
    if legacy_events:
        schema = schema.replace("fingerprint TEXT,", "").replace(", UNIQUE(case_id, fingerprint)", "")
    conn.executescript(schema)
    cases = []
    for cid in range(1, count + 1):
        variant = cid % 8
        info = {}
        if cid % 10 == 0:
            info["Дата вступления в законную силу"] = "04.01.2027"
        elif variant == 6:
            info["Дата вступления в законную силу"] = "Вступит в силу 01.02.2027"
        cases.append({"id": cid, "state": "Архив" if cid % 13 == 0 else "В производстве",
                      "status": "Истец", "client": "Синтетический", "parties": "",
                      "result": "Отказано в удовлетворении" if variant == 7 else "Иск удовлетворен",
                      "site_snapshot": json.dumps({"info": info}, ensure_ascii=False)})
        events = [("12.01.2027", "Выдан исполнительный лист", "вручён", "z", 0),
                  ("10.01.2027", "Исполнительный документ", "направлен", "a", 0),
                  ("15.01.2027", "Исполнительный лист", "удалён", "b", 1),
                  ("01.02.2027", "Решение вступило в силу", "", "future", 0),
                  ("03.01.2027", "Другое событие", "", "other", 0)]
        if variant != 6:
            events.append(("05.01.2027", "Решение вступило в законную силу", "", "force", 0))
        for day, name, result, marker, removed in events:
            if legacy_events:
                conn.execute("INSERT INTO events(case_id,event_date,name,result,removed) VALUES(?,?,?,?,?)",
                             (cid,day,name,result,removed))
            else:
                conn.execute("INSERT INTO events(case_id,event_date,name,result,fingerprint,removed) VALUES(?,?,?,?,?,?)",
                             (cid,day,name,result,marker,removed))
        wr = {"kind": "main", "requested": None, "issued": None, "sent": None, "received": None,
              "number": None, "note": "", "request_way": "Почтой", "recipient": ""}
        if variant == 0:
            wr.update(kind="closed", note="fixture closed")
        elif variant == 1:
            wr.update(issued="08.01.2027", sent="09.01.2027", number="fixture 1")
        elif variant == 2:
            wr.update(issued="08.01.2027", number="fixture 2")
        elif variant == 3:
            wr.update(requested="18.01.2027")
        elif variant == 4:
            wr.update(requested="01.01.2027")
        if variant < 5:
            keys = list(wr)
            conn.execute("INSERT INTO writs(case_id,site_key," + ",".join(keys) + ") VALUES(" +
                         ",".join("?" for _ in range(2+len(keys))) + ")",
                         (cid, "main", *[wr[k] for k in keys]))
        if cid % 3 == 0:
            conn.execute("INSERT INTO writs(case_id,site_key,kind,issued,note) VALUES(?,?,?,?,?)",
                         (cid,"duty","duty","02.01.2027","fixture duty"))
    conn.commit()
    return SimpleNamespace(conn=conn), list(reversed(cases))


@pytest.mark.parametrize("count", [170, 500])
def test_registry_writ_batch_exact_legacy_and_two_reads(count):
    db,cases = fixture(count)
    conn=db.conn
    try:
        queries=[]
        conn.set_trace_callback(lambda q: queries.append(q) if q.lstrip().upper().startswith("SELECT") else None)
        before=conn.total_changes
        start=time.perf_counter()
        legacy={c["id"]:WR.state(db,c,NOW) for c in cases}
        old_seconds=time.perf_counter()-start
        n_old=len(queries)
        assert n_old == 3*count-count//10
        queries.clear()
        start=time.perf_counter()
        result=WR.state_many(db,cases,NOW)
        batch_seconds=time.perf_counter()-start
        assert len(queries)==2
        assert result==legacy and list(result)==list(legacy)
        assert conn.total_changes==before
        assert [result[i]["state"] for i in range(1,9)]==[
            "sent","issued","requested","delayed","need_request","not_in_force","none","closed"]
        assert result[3]["days"]==2 and result[4]["template"]=="Не выдан исполнительный лист"
        assert result[5]["force"]=="05.01.2027" and not result[6]["force"]
        assert [e["event_date"] for e in result[1]["events"]]==["10.01.2027","12.01.2027"]
        assert all(e["result"]!="удалён" for r in result.values() for e in r["events"])
        assert [WR.short(result[i]) for i in result] == [WR.short(legacy[i]) for i in legacy]
        print(f"writ registry {count}: legacy {n_old} SELECTs {old_seconds:.6f}s; batch 2 SELECTs {batch_seconds:.6f}s")
    finally:
        conn.close()


def test_subset_archive_empty_and_no_persistent_cache():
    db,cases=fixture(20)
    try:
        queries=[];db.conn.set_trace_callback(queries.append)
        assert WR.state_many(db,[],NOW)=={} and not queries
        chosen=[c for c in cases if c["id"] in (13,3,7)]
        expected={c["id"]:WR.state(db,c,NOW) for c in chosen}
        assert WR.state_many(db,chosen,NOW)==expected
        db.conn.execute("UPDATE writs SET sent='20.01.2027',issued='20.01.2027' WHERE case_id=3 AND kind='main'")
        db.conn.commit()
        assert WR.state_many(db,chosen,NOW)[3]["state"]=="sent"
        assert 13 in WR.state_many(db,chosen,NOW) # archived included, unchanged caller semantics
    finally:
        db.conn.close()


def test_corrupt_case_isolated_without_hiding_other_cases():
    db,cases=fixture(10)
    try:
        cases[0]["site_snapshot"]="[]" # legacy valid JSON, invalid object shape
        expected={}
        for c in cases:
            try: expected[c["id"]]=WR.state(db,c,NOW)
            except Exception: pass
        assert cases[0]["id"] not in expected
        assert WR.state_many(db,cases,NOW)==expected
    finally:
        db.conn.close()


def test_old_event_schema_falls_back_to_independent_legacy_reads():
    db,cases=fixture(10,legacy_events=True)
    try:
        expected={c["id"]:WR.state(db,c,NOW) for c in cases}
        before=db.conn.total_changes
        assert WR.state_many(db,cases,NOW)==expected
        assert db.conn.total_changes==before
    finally:
        db.conn.close()
