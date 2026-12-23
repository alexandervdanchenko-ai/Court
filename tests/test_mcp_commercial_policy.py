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
    home=tmp_path/"app"
    cases=home/"Дела"
    cases.mkdir(parents=True)
    (home/"ГАС Правосудие").mkdir()
    monkeypatch.setattr(paths,"app_dir",lambda:home)
    monkeypatch.setattr(paths,"cases_root",lambda:home) # mistakenly broad user setting
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"local"))
    db.cases=lambda:[]
    assert M._inside_case_folders(db,cases/"document.pdf")
    for p in (home/"profile"/"session.txt",cases/"secrets.txt",cases/"token.json",cases/"private.pem",cases/"test.log"):
        assert not M._inside_case_folders(db,p)
    assert M._inside_case_folders(db,home/"ГАС Правосудие"/"answer.pdf")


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
    result=call(database,M.COURT,"read_file",{"path":str(folder/"акт.txt")})
    assert not result["isError"] and "synthetic document" in str(result)
    assert call(database,M.COURT,"read_file",{"path":str(folder/"credentials.txt")})["isError"]
    assert database.conn.total_changes==before
