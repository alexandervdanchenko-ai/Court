"""External MCP permission checks for commercial clients; synthetic operations."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import pytest

from courtmon import license as LIC, mcp_policy as P, mcp_server as M, build_config
from courtmon.mcp_consultant import CONSULTANT,FLASH


class Db:
    def __init__(self):
        self.conn=sqlite3.connect(":memory:")
        self.conn.execute("CREATE TABLE sample(id INTEGER)")
        self.conn.commit()
        self.token="a"*43
        self.settings={}
    def get_setting(self,k,default=None):
        return self.settings.get(k,default)
    def set_setting(self,k,v):
        self.settings[k]=v


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(LIC,"_secure_account_token",lambda db:db.token)
    monkeypatch.setattr(LIC,"background_allowed",lambda db:True)
    @contextmanager
    def paid(db):
        yield
    monkeypatch.setattr(LIC,"paid_operation",paid)
    return Db()


def call(db,srv,name,args=None):
    return M.handle({"id":1,"method":"tools/call","params":{"name":name,"arguments":args or {}}},
                    lambda:db,srv)["result"]


def test_default_deny_explicit_scope_and_revoke(db):
    calls=[]
    def invoke(db,args):
        calls.append(args)
        return {"ok":True}
    names=("list_cases","read_file","set_party","case_parties","consultant_call","consultant_search")
    srv=M.Server("synthetic","synthetic","synthetic",[(n,"",{},invoke,True) for n in names])
    assert call(db,srv,"list_cases")["isError"]
    P.set_policy(db,"metadata",False)
    assert not call(db,srv,"list_cases")["isError"]
    assert call(db,srv,"read_file")["isError"]
    for name in ("set_party","case_parties","consultant_call","consultant_search"):
        assert call(db,srv,name)["isError"]
    P.set_policy(db,"documents",True)
    assert not call(db,srv,"read_file")["isError"]
    assert not call(db,srv,"case_parties")["isError"]
    assert call(db,srv,"case_parties",{"import_from_site":True})["isError"]
    assert not call(db,srv,"consultant_search")["isError"]
    assert call(db,srv,"consultant_call",{"confirm":True})["isError"]
    assert "a"*43 not in db.settings[P.SETTING]
    db.token="b"*43
    assert P.current(db)==("off",False) and call(db,srv,"list_cases")["isError"]
    P.set_policy(db,"metadata",True)
    P.set_policy(db,"off",False)
    assert call(db,srv,"list_cases")["isError"]


def test_catalog_excludes_mutating_and_arbitrary_rpc(db):
    for srv in (M.COURT,CONSULTANT,FLASH):
        names={x["name"] for x in srv.tools_list()}
        assert names and names<=P.CATALOG
        assert not names&{"set_party","delete_case","prepare_mos_document","consultant_call","app_update","consultant_launch"}


def test_readonly_and_sanitized_errors(db,monkeypatch):
    logs=[]
    monkeypatch.setattr(M,"_log",logs.append)
    def bad(db,args):
        db.conn.execute("INSERT INTO sample VALUES (1)")
        return {}
    srv=M.Server("s","s","s",[("list_cases","",{},bad,True)])
    P.set_policy(db,"metadata",False)
    result=call(db,srv,"list_cases")
    assert result["isError"] and "readonly" not in str(result).lower()
    assert db.conn.execute("SELECT COUNT(*) FROM sample").fetchone()[0]==0
    assert db.conn.execute("PRAGMA query_only").fetchone()[0]==0
    assert logs==["MCP: ошибка разрешённого инструмента."]


def test_lease_denial_precedes_scope(db,monkeypatch):
    P.set_policy(db,"documents",True)
    monkeypatch.setattr(LIC,"background_allowed",lambda _:False)
    result=call(db,M.COURT,"list_cases")
    assert result["isError"] and "Доступ заблокирован" in str(result)


def test_commercial_paths_do_not_expose_profile_or_config(db,tmp_path,monkeypatch):
    from courtmon import paths
    from courtmon.db import Database
    home=tmp_path/"app"
    folder=home/"Дела"/"fixture"
    folder.mkdir(parents=True)
    (home/"ГАС Правосудие").mkdir()
    monkeypatch.setattr(paths,"app_dir",lambda:home)
    monkeypatch.setattr(paths,"cases_root",lambda:home) # mistakenly broad user setting
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"local"))
    database=Database(home/"test.db")
    database.add_court("Test Court","Test","sudrf","https://court.example.invalid")
    court=database.conn.execute("SELECT id FROM courts WHERE name='Test Court'").fetchone()[0]
    cid=database.save_case({"court_id":court,"number":"2-TEST/2026","folder":str(folder),"client":"Synthetic","category":"Гражданское","monitored":1})
    roots=M._document_roots(database,database.case(cid))
    assert M._inside_case_folders(database,folder/"document.pdf",roots)
    for p in (home/"profile"/"session.txt",folder/"secrets.txt",folder/"token.json",folder/"private.pem",
              folder/"test.log",home/"ГАС Правосудие"/"answer.pdf",home/"Дела"/"unlinked"/"file.pdf"):
        assert not M._inside_case_folders(database,p,roots)
    assert not M._inside_case_folders(database,folder/".."/"file.pdf",roots)


def test_real_local_read_handlers_and_no_case_write(db,tmp_path,monkeypatch):
    from courtmon.db import Database
    monkeypatch.setenv("COURTMON_COMMERCIAL_HOME",str(tmp_path/"commercial-home"))
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"local"))
    home=tmp_path/"commercial-home"
    home.mkdir()
    folder=home/"Дела"/"fixture"
    folder.mkdir(parents=True)
    (folder/"акт.txt").write_text("synthetic document",encoding="utf-8")
    (folder/"credentials.txt").write_text("not a document",encoding="utf-8")
    database=Database(home/"court_monitor.db")
    monkeypatch.setattr(LIC,"_secure_account_token",lambda _: "x"*43)
    database.add_court("Test Court","Test","sudrf","https://court.example.invalid")
    court=database.conn.execute("SELECT id FROM courts WHERE name='Test Court'").fetchone()[0]
    cid=database.save_case({"court_id":court,"number":"2-TEST/2026","folder":str(folder),"client":"Synthetic","category":"Гражданское","status":"Истец","instance":"Первая инстанция","state":"В производстве","monitored":1})
    P.set_policy(database,"documents",False)
    before=database.conn.total_changes
    assert not call(database,M.COURT,"list_cases")["isError"]
    assert not call(database,M.COURT,"get_case",{"case_id":cid})["isError"]
    files=call(database,M.COURT,"case_files",{"case_id":cid})
    assert not files["isError"] and "акт.txt" in str(files) and "credentials.txt" not in str(files)
    result=call(database,M.COURT,"read_file",{"case_id":cid,"path":str(folder/"акт.txt")})
    assert not result["isError"] and "synthetic document" in str(result)
    assert call(database,M.COURT,"read_file",{"case_id":cid,"path":str(folder/"credentials.txt")})["isError"]
    assert database.conn.total_changes==before

def _decoded(result):
    import json
    assert not result["isError"],result
    return json.loads(result["content"][0]["text"])


def test_commercial_case_parties_projection_and_pagination(db,tmp_path,monkeypatch):
    from courtmon.db import Database
    from courtmon import case_parties as CP
    monkeypatch.setenv("COURTMON_COMMERCIAL_HOME",str(tmp_path/"home"))
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"local"))
    database=Database(tmp_path/"test.db")
    monkeypatch.setattr(LIC,"_secure_account_token",lambda _: "x"*43)
    database.add_court("Test Court","Test","sudrf","https://court.example.invalid")
    court=database.conn.execute("SELECT id FROM courts WHERE name='Test Court'").fetchone()[0]
    cid=database.save_case({"court_id":court,"number":"2-PARTY/2026","client":"Synthetic","category":"Гражданское дело","monitored":1})
    pid=CP.save(database,cid,{"role":"Истец","kind":"person","last_name":"Synthetic","first_name":"Person",
        "passport":"PRIVATE-PASSPORT","passport_issued":"PRIVATE-ISSUER","snils":"PRIVATE-SNILS",
        "inn":"PRIVATE-INN","phone":"PRIVATE-PHONE","email":"private-email@example.invalid",
        "reg_address":"PRIVATE-ADDRESS","birth_date":"32.13.1777","birth_place":"PRIVATE-PLACE",
        "power_of_attorney":"PRIVATE-POA","note":"PRIVATE-NOTE"},source="PRIVATE-SOURCE")
    CP.save(database,cid,{"role":"Ответчик","kind":"org","org_name":"Synthetic Org","ogrn":"PRIVATE-OGRN"})
    # A future schema column must not turn into a newly exported field.
    database.conn.execute("ALTER TABLE case_parties ADD COLUMN site_snapshot TEXT")
    database.conn.execute("UPDATE case_parties SET site_snapshot='PRIVATE-SNAPSHOT' WHERE id=?",(pid,))
    database.conn.commit()
    assert P.set_policy(database,"metadata",False) is None
    assert call(database,M.COURT,"case_parties",{"case_id":cid})["isError"]
    P.set_policy(database,"documents",False)
    before=database.conn.total_changes
    out=_decoded(call(database,M.COURT,"case_parties",{"case_id":cid,"limit":1,"confirm":True}))
    assert out["parties"][0]["name"]=="Synthetic Person"
    assert out["parties"][0]["party_id"]==pid and out["next_after_party_id"]==pid
    assert isinstance(out["parties"][0].get("missing_required",[]),list)
    assert "ИНН: неверное" in str(out["parties"][0]["problems"])
    for secret in ("PRIVATE-","private-email@example.invalid","32.13.1777","site_snapshot","passport_issued"):
        assert secret not in str(out)
    next_page=_decoded(call(database,M.COURT,"case_parties",{"case_id":cid,"after_party_id":pid,"limit":1}))
    assert next_page["parties"][0]["name"]=="Synthetic Org" and next_page["next_after_party_id"] is None
    assert call(database,M.COURT,"case_parties",{"case_id":cid,"import_from_site":True})["isError"]
    assert database.conn.total_changes==before


def test_commercial_case_document_scope_and_disallow_unlinked_paths(db,tmp_path,monkeypatch):
    from courtmon.db import Database
    from courtmon import paths
    home=tmp_path/"home"
    base=home/"Дела"
    first,second,unlinked=(base/"a",base/"b",base/"unlinked")
    for folder in (first,second,unlinked): folder.mkdir(parents=True)
    for folder,text in ((first,"case a text"),(second,"case b text"),(unlinked,"unlinked secret")):
        (folder/"document.txt").write_text(text,encoding="utf-8")
    (first/"password_backup.txt").write_text("private",encoding="utf-8")
    monkeypatch.setattr(paths,"app_dir",lambda:home)
    monkeypatch.setattr(paths,"cases_root",lambda:base)
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"local"))
    database=Database(tmp_path/"test.db")
    monkeypatch.setattr(LIC,"_secure_account_token",lambda _: "x"*43)
    database.add_court("Test Court","Test","sudrf","https://court.example.invalid")
    court=database.conn.execute("SELECT id FROM courts WHERE name='Test Court'").fetchone()[0]
    def case(folder,number):
        return database.save_case({"court_id":court,"number":number,"folder":str(folder),"client":"Synthetic","category":"Гражданское","monitored":1})
    a,b=case(first,"2-A/2026"),case(second,"2-B/2026")
    broad=case(base,"2-ROOT/2026")
    P.set_policy(database,"documents",False)
    assert _decoded(call(database,M.COURT,"read_file",{"case_id":a,"path":str(first/"document.txt")}))["text"]=="case a text"
    for path in (second/"document.txt",unlinked/"document.txt",first/"password_backup.txt",first/".."/"b"/"document.txt"):
        for tool in ("read_file","read_document","document_outline"):
            assert call(database,M.COURT,tool,{"case_id":a,"path":str(path)})["isError"]
    assert call(database,M.COURT,"read_file",{"path":str(first/"document.txt")})["isError"]
    assert call(database,M.COURT,"read_file",{"case_id":broad,"path":str(unlinked/"document.txt")})["isError"]
    listing=_decoded(call(database,M.COURT,"case_files",{"case_id":a}))
    assert {r["name"] for r in listing["files"]}=={"document.txt"}
    assert call(database,M.COURT,"case_files",{"case_id":broad})["isError"]
    try:
        (first/"redirect.txt").symlink_to(second/"document.txt")
    except (OSError,NotImplementedError):
        pass
    else:
        assert call(database,M.COURT,"read_file",{"case_id":a,"path":str(first/"redirect.txt")})["isError"]
    schema={item["name"]:item["inputSchema"] for item in M.COURT.tools_list()}
    for tool in ("read_file","read_document","document_outline","read_section"):
        assert schema[tool]["anyOf"]==[{"required":["case_id"]},{"required":["number"]}]


def test_commercial_case_metadata_hides_private_free_text_and_writ_details(db,tmp_path,monkeypatch):
    from courtmon.db import Database
    from courtmon import writs as WR
    monkeypatch.setenv("COURTMON_COMMERCIAL_HOME",str(tmp_path/"home"))
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"local"))
    database=Database(tmp_path/"test.db")
    monkeypatch.setattr(LIC,"_secure_account_token",lambda _: "x"*43)
    database.add_court("Test Court","Test","sudrf","https://court.example.invalid")
    court=database.conn.execute("SELECT id FROM courts WHERE name='Test Court'").fetchone()[0]
    cid=database.save_case({"court_id":court,"number":"2-META/2026","folder":str(tmp_path/"PRIVATE-FOLDER"),
                            "client":"Synthetic","category":"Гражданское дело","monitored":1,"notes":"PRIVATE-NOTES",
                            "parties":"PRIVATE-PARTIES","url":"https://court.example.invalid/case?token=PRIVATE-TOKEN"})
    database.conn.execute("UPDATE cases SET check_error='PRIVATE-CHECK',site_snapshot='PRIVATE-SNAPSHOT' WHERE id=?",(cid,))
    database.add_change(cid,"PRIVATE-CHANGE","event")
    WR.add(database,cid,kind="main",issued="22.12.2026",number="PRIVATE-WRIT",
           recipient="PRIVATE-RECIPIENT",ref="PRIVATE-REFERENCE",note="PRIVATE-WRIT-NOTE")
    P.set_policy(database,"metadata",False)
    before=database.conn.total_changes
    info=_decoded(call(database,M.COURT,"get_case",{"case_id":cid}))
    assert info["number"]=="2-META/2026" and "privacy_note" in info
    writs=_decoded(call(database,M.COURT,"writs",{"case_id":cid}))
    assert writs["records"][0]["issued"]=="22.12.2026"
    changes=_decoded(call(database,M.COURT,"list_changes",{"case_id":cid}))
    assert changes["changes"]
    results=_decoded(call(database,M.COURT,"list_cases",{"query":"PRIVATE-NOTES","state":"all"}))
    assert results["total"]==0
    assert "PRIVATE-" not in str((info,writs,changes))
    assert database.conn.total_changes==before


@pytest.mark.parametrize("nh,nd,capped", [
    (199, 199, []), (200, 199, ["hearings"]), (199, 200, ["deadlines"]),
    (201, 199, ["hearings"]), (199, 201, ["deadlines"]),
    (200, 200, ["hearings", "deadlines"]), (201, 201, ["hearings", "deadlines"]),
])
def test_upcoming_cap_disclosure(db, monkeypatch, nh, nd, capped):
    from datetime import datetime
    from courtmon import deadlines
    from test_mcp import _call

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 24, 12)

    monkeypatch.setattr(M, "datetime", Clock)
    day = "2026-12-25"
    cases = [dict(id=i, next_hearing=day, number=str(i), court_name="", client="", opponent="")
             for i in range(1, nh + 1)]
    rows = [dict(case_id=i, number=str(i), due_date=day, legal_due=day, title=str(i),
                 court_name="", client="", basis="private") for i in range(1, nd + 1)]
    monkeypatch.setattr(db, "cases", lambda: cases, raising=False)
    monkeypatch.setattr(deadlines, "open_deadlines", lambda db, days: rows)
    assert _call(db, "upcoming") == (
        "Доступ MCP не разрешён. Разрешите нужный режим чтения в настройках CourtMonitor.", True)
    P.set_policy(db, "metadata", False)
    data, error = _call(db, "upcoming")
    assert not error and data["period_days"] == 14
    if capped:
        assert data.pop("may_be_truncated") == capped
    assert set(data) == {"period_days", "hearings", "deadlines"}
    for key, count in (("hearings", nh), ("deadlines", nd)):
        assert [r["case_id"] for r in data[key]] == list(range(1, min(count, 200) + 1))
    assert all("basis" not in row for row in data["deadlines"])
