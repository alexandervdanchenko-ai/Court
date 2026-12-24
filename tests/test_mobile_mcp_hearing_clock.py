from datetime import datetime
import json
from courtmon import mobile, personal_mobile, mcp_server as M, mcp_policy as P, license as LIC, build_config
from contextlib import contextmanager
import uuid
from courtmon.db import Database

HEARING="\u0421\u0443\u0434\u0435\u0431\u043d\u043e\u0435 \u0437\u0430\u0441\u0435\u0434\u0430\u043d\u0438\u0435"

def fixture(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME",str(tmp_path/"home"))
    monkeypatch.setenv("COURTMON_COMMERCIAL_HOME",str(tmp_path/"commercial-home"))
    db=Database(tmp_path/"fixture.db")
    court=db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()[0]
    def case(n,slot):
        return db.save_case({"category":"fixture","monitored":0,"number":n,"court_id":court,"next_hearing":slot})
    unknown=case("unknown","2026-12-24")
    ambiguous=case("ambiguous","2026-12-24 00:00")
    midnight=case("midnight","2026-12-24 00:00")
    later=case("later","2026-12-24 16:00")
    tomorrow=case("tomorrow","2026-12-25")
    old=case("old","2026-12-23")
    bad=case("bad","2026-12-24 99:99")
    for cid,clock,name,fp in [(unknown,"99:99",HEARING,"badclock"),(ambiguous,"00:00","other","nothearing"),(ambiguous,"",HEARING,"unknownclock"),(midnight,"00:00",HEARING,"realclock")]:
        db.conn.execute("INSERT INTO events(case_id,event_date,event_time,name,result,fingerprint) VALUES (?, ?, ?, ?, ?, ?)",(cid,"24.12.2026",clock,name,"",fp))
    db.conn.commit()
    return db

def test_mobile_snapshot_preserves_clock_precision(tmp_path, monkeypatch):
    db=fixture(tmp_path,monkeypatch)
    snap=mobile.build(db)
    # Test the actual encrypted personal snapshot serialization, no remote sync.
    key=bytes(range(32))
    data=mobile.unpack(key,mobile.pack(key,snap))
    cases={c["number"]:c for c in data["cases"]}
    assert cases["unknown"]["next_hearing"]=="2026-12-24"
    assert cases["ambiguous"]["next_hearing"]=="2026-12-24"
    assert cases["midnight"]["next_hearing"]=="2026-12-24 00:00"
    assert cases["later"]["next_hearing"]=="2026-12-24 16:00"
    assert cases["bad"]["next_hearing"]=="2026-12-24"
    assert cases["unknown"]["events"][0]["time"] is None
    assert next(e for e in cases["ambiguous"]["events"] if e["name"]=="other")["time"]=="00:00"
    assert cases["midnight"]["events"][0]["time"]=="00:00"
    # Projection must not downgrade the original stored source.
    assert db.conn.execute("SELECT next_hearing FROM cases WHERE number='ambiguous'").fetchone()[0]=="2026-12-24 00:00"
    assert db.conn.execute("SELECT event_time FROM events WHERE fingerprint='badclock'").fetchone()[0]=="99:99"

def test_mcp_upcoming_at_noon_keeps_unknown_today(tmp_path, monkeypatch):
    db=fixture(tmp_path,monkeypatch)
    class Frozen(datetime):
        @classmethod
        def now(cls,tz=None):
            return cls(2026,12,24,12,0)
    monkeypatch.setattr(M,"datetime",Frozen)
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(LIC,"_secure_account_token",lambda db:"a"*43)
    monkeypatch.setattr(LIC,"background_allowed",lambda db:True)
    @contextmanager
    def paid(db): yield
    monkeypatch.setattr(LIC,"paid_operation",paid)
    request={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"upcoming","arguments":{"days":1}}}
    assert M.handle(request,lambda:db)["result"]["isError"]
    P.set_policy(db,"metadata",False)
    out=M.handle({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"upcoming","arguments":{"days":1}}},lambda:db)
    res=out["result"]
    assert not res["isError"],res
    items=json.loads(res["content"][0]["text"])["hearings"]
    assert [r["number"] for r in items][0]=="later"
    assert {r["number"] for r in items[1:-1]}=={"unknown","ambiguous","bad"}
    assert items[-1]["number"]=="tomorrow"
    assert all(r["when"]=="2026-12-24" for r in items if r["number"] in {"unknown","ambiguous","bad"})
    def mcp(name,args):
        result=M.handle({"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":name,"arguments":args}},lambda:db)["result"]
        assert not result["isError"],result
        return json.loads(result["content"][0]["text"])
    cards={c["number"]:c for c in mcp("list_cases",{"state":"all"})["cases"]}
    assert cards["ambiguous"]["next_hearing"]=="2026-12-24"
    assert cards["midnight"]["next_hearing"]=="2026-12-24 00:00"
    details=mcp("get_case",{"case_id":cards["unknown"]["case_id"]})
    assert details["next_hearing"]=="2026-12-24"
    assert "time" not in details["events"][0]
    assert "folder" not in details and "notes" not in details and "parties" not in details


def test_commercial_v3_snapshot_only_four_fields_and_clock(tmp_path,monkeypatch):
    db=fixture(tmp_path,monkeypatch)
    node="a"*32
    # Native reference relay schema: preserve scope and encryption.
    uid=str(uuid.uuid4())
    snap=personal_mobile._snapshot(db,node,uid)
    assert all(set(c)=={"number","court_name","instance","next_hearing"} for c in snap["cases"])
    data=personal_mobile.decrypt_snapshot(bytes(range(32)),node,uid,personal_mobile._seal(bytes(range(32)),node,uid,snap))
    cases={c["number"]:c for c in data["cases"]}
    assert cases["ambiguous"]["next_hearing"]=="2026-12-24"
    assert cases["midnight"]["next_hearing"]=="2026-12-24 00:00"
    assert cases["bad"]["next_hearing"]=="2026-12-24"

def test_kad_timeline_not_clock_proof_and_explicit_midnight_retained():
    from courtmon.hearing_slots import projected_next_hearing
    row={"next_hearing":"2026-12-24 00:00","url":"https://kad.arbitr.ru/Card/ebefc06e-5bae-44c0-b278-15d83fe83e29"}
    ev={"name":HEARING,"event_date":"24.12.2026","event_time":""}
    assert projected_next_hearing(row,[ev])=="2026-12-24 00:00"
    row["url"]=""
    assert projected_next_hearing(row,[])=="2026-12-24 00:00"
    assert projected_next_hearing(row,[ev])=="2026-12-24"
    ev["removed"]=1
    assert projected_next_hearing(row,[ev])=="2026-12-24 00:00"
