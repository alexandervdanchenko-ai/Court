"""Synthetic parity, bounded registry SQL, and visible-row integration."""
import json
import sqlite3
from datetime import datetime
from types import SimpleNamespace
import pytest
from courtmon import writs as WR

NOW = datetime(2099, 1, 20, 12, 0)


@pytest.fixture()
def memory():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE events(id INTEGER PRIMARY KEY, case_id INTEGER, event_date TEXT,
                            event_time TEXT, name TEXT, result TEXT, fingerprint TEXT,
                            removed INTEGER, UNIQUE(case_id, fingerprint));
        CREATE TABLE writs(id INTEGER PRIMARY KEY, case_id INTEGER, kind TEXT, source TEXT,
                            site_key TEXT, requested TEXT, request_way TEXT, request_ref TEXT,
                            issued TEXT, number TEXT, recipient TEXT, sent TEXT, received TEXT,
                            note TEXT, updated_at TEXT, UNIQUE(case_id, site_key));
    """)
    yield SimpleNamespace(conn=conn)
    conn.close()


def case(cid, **fields):
    return dict(id=cid, result="Иск удовлетворен", status="Истец", parties="", client="",
                site_snapshot="{}") | fields


def event(db, cid, name, date, finger, removed=None, result=None):
    db.conn.execute("INSERT INTO events(case_id,event_date,name,fingerprint,removed,result) VALUES (?,?,?,?,?,?)",
                    (cid, date, name, finger, removed, result))


def record(db, cid, key, kind="main", requested=None, issued=None, sent=None, note=None):
    db.conn.execute("INSERT INTO writs(case_id,site_key,kind,requested,issued,sent,note,number,request_way) VALUES (?,?,?,?,?,?,?,?,?)",
                    (cid,key,kind,requested,issued,sent,note,key,"synthetic"))


def trace(db, fn):
    q = []
    db.conn.set_trace_callback(q.append)
    try:
        result = fn()
    finally:
        db.conn.set_trace_callback(None)
    selects = [s for s in q if s.lstrip().upper().startswith("SELECT")]
    return result, selects


def test_full_state_parity_and_precedence(memory):
    db = memory
    cases = [case(i) for i in range(1, 11)]
    cases[8] = case(9, result="В иске отказано")
    cases[9] = case(10, result="Восстановление на работе; иск удовлетворен")
    # snapshot force date vs later event: preserve snapshot precedence
    cases[1]["site_snapshot"] = json.dumps({"info":{"Вступление в силу":"01.01.2099"}})
    event(db, 2, "Вступил в законную силу", "02.01.2099", "force")
    for cid in range(2, 9):
        event(db,cid,"Вступил в законную силу","03.01.2099","z")
        event(db,cid,"Выдан исполнительный лист","05.01.2099","b")
        event(db,cid,"Выдан исполнительный лист","04.01.2099","a")
        event(db,cid,"Выдан исполнительный лист","06.01.2099","removed",1)
        event(db,cid,"Вступил в законную силу","19.01.2099","gone",1)
        event(db,cid,"Вступил в законную силу","01.02.2099","future")
    record(db,3,"requested",requested="17.01.2099")
    record(db,4,"delayed",requested="01.01.2099")
    record(db,5,"issued",issued="07.01.2099")
    record(db,6,"old",requested="",issued="09.01.2099")
    record(db,6,"sent",requested="07.01.2099",issued="08.01.2099",sent="09.01.2099")
    record(db,7,"prior",issued="07.01.2099")
    record(db,7,"closed",kind="closed",note="synthetic close")
    record(db,8,"duty",kind="duty",issued="07.01.2099")
    old, old_queries = trace(db, lambda:{c["id"]:WR.state(db,c,NOW) for c in cases})
    new, queries = trace(db, lambda:WR.state_many(db,cases,NOW))
    assert new == old
    assert [new[i]["state"] for i in range(1,11)] == [
        "not_in_force","need_request","requested","delayed","issued","sent","closed","need_request","none","need_request"]
    legacy_order = [dict(e) for e in db.conn.execute(
        "SELECT event_date,name,result FROM events WHERE case_id=? AND COALESCE(removed,0)=0",(3,))
        if WR.WRIT_EVENT_RE.search(f"{e['name']} {e['result'] or ''}")]
    assert new[3]["events"] == legacy_order
    assert new[2]["force"] == "01.01.2099"
    assert new[3]["force"] == "03.01.2099"
    assert [e["event_date"] for e in new[3]["events"]] == ["04.01.2099","05.01.2099"]
    assert len(new[8]["duty"]) == 1
    assert new[6]["main"][-1]["number"] == "sent"
    assert len(old_queries) == 29 and len(queries) == 2


def test_empty_dedup_filter_chunk_count_and_freshness(memory):
    db = memory
    cases = [case(i) for i in range(1,1202)]
    event(db, 1, "Вступил в законную силу", "01.01.2099","first")
    event(db, 1201, "Выдан исполнительный лист", "01.01.2099","outside")
    empty, q = trace(db,lambda:WR.state_many(db,[],NOW))
    assert empty == {} and q == []
    selected = cases[:1200]
    out,q = trace(db,lambda:WR.state_many(db,selected+[selected[0]],NOW))
    assert len(out) == 1200 and 1201 not in out
    assert len(q) == 6
    assert all("IN (" in x for x in q)
    for n, expected in ((170,2),(500,4),(1201,8)):
        got, counted = trace(db,lambda:WR.state_many(db,cases[:n],NOW))
        assert len(got)==n and len(counted)==expected
    assert out[1]["state"] == "need_request"
    record(db,1,"issued",issued="10.01.2099")
    fresh,q = trace(db,lambda:WR.state_many(db,[cases[0]],NOW))
    assert fresh[1]["state"] == "issued" and len(q)==2


def test_malformed_and_batch_failure_keep_individual_cases(memory):
    db=memory
    invalid=case(2,site_snapshot="[]")
    good=case(1)
    assert set(WR.state_many(db,[good,invalid],NOW)) == {1}
    class FailingBatch:
        def execute(self,sql,params):
            if " IN (" in sql:
                raise sqlite3.OperationalError("synthetic batch failure")
            return db.conn.execute(sql,params)
    obj=SimpleNamespace(conn=FailingBatch())
    assert WR.state_many(obj,[good,invalid],NOW) == {1:WR.state(db,good,NOW)}


def test_registry_passes_only_filtered_rows(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from courtmon import paths
    from courtmon.db import Database
    from courtmon.service import Service
    from courtmon.ui_main import CasesTab
    app=QApplication.instance() or QApplication([])
    monkeypatch.setenv("COURTMON_HOME",str(tmp_path))
    monkeypatch.setattr(paths,"documents_dir",lambda:tmp_path)
    db=Database(tmp_path/"court_monitor.db")
    svc=Service(db)
    svc.timer.stop()
    try:
        court=db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
        a=db.save_case({"category":"Гражданское дело (СОЮ)","number":"2-111/2099","client":"FILTER SYNTHETIC A","court_id":court,"monitored":0})
        b=db.save_case({"category":"Гражданское дело (СОЮ)","number":"2-222/2099","client":"OTHER SYNTHETIC B","court_id":court,"monitored":0})
        db.set_setting("cases_state_filter","all")
        seen=[]
        original=WR.state_many
        def observed(db,rows,now=None):
            seen.append([c["id"] for c in rows])
            return original(db,rows,now)
        monkeypatch.setattr(WR,"state_many",observed)
        tab=CasesTab(db,svc)
        assert set(seen[-1]) == {a,b}
        tab.filter.setText("FILTER SYNTHETIC A")
        assert seen[-1] == [a]
        tab.filter.setText("NO MATCH")
        assert seen[-1] == []
        tab.close()
    finally:
        db.conn.close()
