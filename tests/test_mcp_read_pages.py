"""Offline commercial MCP pagination: generated records/files only, no real profile."""
import io
import json
import os
from pathlib import Path
from contextlib import contextmanager
import pytest
from courtmon import license as LIC, build_config, paths, mcp_policy as P, mcp_server as M, mcp_read_pages as R
from courtmon.db import Database

def call(db,name,args=None):
    msg={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":name,"arguments":args or {}}}
    result=M.handle(msg,lambda:db)
    if "error" in result or result["result"]["isError"]:
        return None,result
    return json.loads(result["result"]["content"][0]["text"]),result

def page(db,name,args=None):
    out,raw=call(db,name,args)
    assert out is not None,raw
    return out

@pytest.fixture
def fixture(tmp_path,monkeypatch):
    home=tmp_path/"app";home.mkdir()
    folder=home/"Дела"/"fixture";folder.mkdir(parents=True)
    monkeypatch.setattr(paths,"app_dir",lambda:home)
    monkeypatch.setattr(paths,"cases_root",lambda:home/"Дела")
    monkeypatch.setattr(paths,"documents_dir",lambda:tmp_path/"docs")
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"local"))
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    token=["fixture-session"]
    monkeypatch.setattr(LIC,"_secure_account_token",lambda _:token[0])
    monkeypatch.setattr(LIC,"background_allowed",lambda _:True)
    @contextmanager
    def paid(_):yield
    monkeypatch.setattr(LIC,"paid_operation",paid)
    monkeypatch.setattr(M,"_log",lambda _:None)
    monkeypatch.setattr(R,"_CURSORS",R._Store(256))
    monkeypatch.setattr(R,"_DOCUMENTS",R._Store(4096))
    db=Database(home/"fixture.db")
    P.set_policy(db,"documents",False)
    yield db,folder,token
    db.conn.close()

def cases(db,n,folder=None):
    for i in range(n):
        db.conn.execute("INSERT INTO cases(category,number,client,state,folder,monitored) VALUES (?,?,?,?,?,1)",
                        ("Civil",f"FIXTURE-{i:04d}","Synthetic","Архив" if i%7==0 else "В производстве",
                         str(folder) if i==0 and folder else None))
    db.conn.commit()

def traverse(db,name,key,args):
    out=[];cursor=None
    for _ in range(300):
        request=dict(args)
        if cursor is not None:request["cursor"]=cursor
        result=page(db,name,request)
        assert result["status"]=="ok",result
        out.extend(result[key])
        cursor=result["next_cursor"]
        if cursor is None:return out
    pytest.fail("Pagination did not terminate")

def test_empty_mixed_registry_and_stable_high_water(fixture):
    db,_,_=fixture
    empty=page(db,"list_cases_page")
    # Seed only our fixture's own registry.
    assert empty["cases"]==[] and empty["next_cursor"] is None
    cases(db,207)
    first=page(db,"list_cases_page",{"limit":100})
    assert len(first["cases"])==100 and first["next_cursor"]
    assert any(c["state"]=="Архив" for c in first["cases"])
    # New rows after high-water never silently enter a continuation.
    db.conn.execute("INSERT INTO cases(category,number,state) VALUES ('Civil','NEW','Архив')")
    db.conn.commit()
    second=page(db,"list_cases_page",{"limit":100,"cursor":first["next_cursor"]})
    again=page(db,"list_cases_page",{"limit":100,"cursor":first["next_cursor"]})
    assert second["cases"]==again["cases"]
    last=page(db,"list_cases_page",{"limit":100,"cursor":second["next_cursor"]})
    combined=first["cases"]+second["cases"]+last["cases"]
    assert len(combined)==207 and last["next_cursor"] is None
    assert [r["case_id"] for r in combined]==sorted({r["case_id"] for r in combined})
    assert len(traverse(db,"list_cases_page","cases",{"limit":99}))==208
    # Legacy default preserved (active, capped).
    legacy=page(db,"list_cases",{"state":"all"})
    assert len(legacy["cases"])==200 and legacy["total"]==208

def test_case_history_pages_and_redaction(fixture):
    db,folder,_=fixture;cases(db,2,folder)
    for i in range(107):
        db.conn.execute("INSERT INTO events(case_id,event_date,event_time,name,result,fingerprint,removed) VALUES (1,'01.01.2030','10:00','Fixture event','Result',?,?)",
                        (f"event-{i}",1 if i==106 else 0))
        db.conn.execute("INSERT INTO changes(case_id,detected_at,kind,description) VALUES (1,'2030-01-01','fixture','PRIVATE-DESCRIPTION')")
        db.conn.execute("INSERT INTO acts(case_id,name,url,saved_path) VALUES (1,'Fixture Act',?,?)",
                        (f"https://court.example.invalid/?token=SYNTHETIC-{i}",str(folder/"not-opened.txt")))
    db.conn.execute("INSERT INTO deadlines(case_id,title,due_date,basis,note) VALUES (1,'Deadline','2030-01-01','PRIVATE-BASIS','PRIVATE-NOTE')")
    db.conn.execute("INSERT INTO hearing_plan(case_id,kind,text,due,source) VALUES (1,'fixture','PRIVATE-TEXT','2030-01-01','PRIVATE-SOURCE')")
    db.conn.execute("INSERT INTO arb_acts(case_id,ext_id,name,act_date,saved_path) VALUES (1,'fixture','Arbitration','01.01.2030',?)",(str(folder/"do-not-return.txt"),))
    db.conn.execute("INSERT INTO gas_appeals(case_id,number,kind,status,history,process_id) VALUES (1,'fixture','appeal','ok','PRIVATE-HISTORY','PRIVATE-ID')")
    db.conn.execute("INSERT INTO mos_lk(case_id,kind,ext_id,number,status,url,comment) VALUES (1,'doc','fixture','fixture','ok','PRIVATE-URL','PRIVATE-COMMENT')")
    db.conn.execute("INSERT INTO writs(case_id,kind,requested,issued,note) VALUES (1,'main','2030-01-01','2030-01-02','PRIVATE-WRIT')")
    from courtmon.bot_views import SERVICE_KINDS
    if SERVICE_KINDS:
        db.conn.execute("INSERT INTO changes(case_id,kind,description) VALUES (1,?,'PRIVATE-TECH')",(next(iter(SERVICE_KINDS)),))
    db.conn.commit()
    for kind,count in (("events",106),("changes",107),("acts",107),("deadlines",1),("hearing_plan",1),
                       ("arbitration_acts",1),("gas_appeals",1),("mos_lk",1),("writs",1)):
        rows=traverse(db,"case_records_page","records",{"case_id":1,"kind":kind,"limit":35})
        assert len(rows)==count,kind
        text=json.dumps(rows,ensure_ascii=False)
        assert "PRIVATE-" not in text and "SYNTHETIC-" not in text and str(folder) not in text
    legacy=page(db,"get_case",{"case_id":1,"events":100})
    assert len(legacy["events"])==100

def test_cursor_validation_case_deleted_and_revoke_restart(fixture,monkeypatch):
    db,_,token=fixture;cases(db,3)
    for i in range(4):
        db.conn.execute("INSERT INTO events(case_id,event_date,name,fingerprint) VALUES (1,'01.01.2030','fixture',?)",(str(i),))
    db.conn.commit()
    a=page(db,"case_records_page",{"case_id":1,"kind":"events","limit":1})
    c=a["next_cursor"];assert c
    for args in ({"case_id":2,"kind":"events","cursor":c},{"case_id":1,"kind":"acts","cursor":c},
                 {"case_id":1,"kind":"events","cursor":"malformed"}):
        assert page(db,"case_records_page",args)["status"]=="invalid_cursor"
    args={"case_id":1,"kind":"events","cursor":c}
    P.set_policy(db,"off",False);assert call(db,"case_records_page",args)[0] is None
    P.set_policy(db,"metadata",False);assert page(db,"case_records_page",args)["status"]=="invalid_cursor"
    monkeypatch.setattr(LIC,"background_allowed",lambda _:False)
    assert call(db,"case_records_page",args)[0] is None
    monkeypatch.setattr(LIC,"background_allowed",lambda _:True)
    token[0]="changed-fixture-session";P.set_policy(db,"metadata",False)
    assert page(db,"case_records_page",args)["status"]=="invalid_cursor"
    fresh=page(db,"case_records_page",{"case_id":1,"kind":"events","limit":1})
    c=fresh["next_cursor"]
    monkeypatch.setattr(R,"_CURSORS",R._Store(256))
    assert page(db,"case_records_page",{"case_id":1,"kind":"events","cursor":c})["status"]=="invalid_cursor"
    again=page(db,"case_records_page",{"case_id":1,"kind":"events","limit":1})
    db.conn.execute("DELETE FROM cases WHERE id=1");db.conn.commit()
    assert page(db,"case_records_page",{"case_id":1,"kind":"events","cursor":again["next_cursor"]})["status"]=="case_unavailable"

def test_expiring_cursor_and_invalid_limit(fixture,monkeypatch):
    db,_,_=fixture;cases(db,3)
    clock=[100.]
    monkeypatch.setattr(R.time,"monotonic",lambda:clock[0])
    a=page(db,"list_cases_page",{"limit":1});clock[0]+=R.TTL_SECONDS+1
    assert page(db,"list_cases_page",{"cursor":a["next_cursor"]})["status"]=="invalid_cursor"
    for bad in (0,-1,101,True,"100"):
        assert call(db,"list_cases_page",{"limit":bad})[0] is None

def test_case_document_binding_paged_text_and_revocation(fixture,monkeypatch):
    db,folder,_=fixture;cases(db,2,folder)
    good=folder/"fixture.txt";good.write_text("synthetic-body-"*5000,encoding="utf-8")
    (folder/"credentials.txt").write_text("PRIVATE-FIXTURE",encoding="utf-8")
    (folder/"private.pem").write_text("PRIVATE-FIXTURE",encoding="utf-8")
    (folder/"other.bin").write_bytes(b"fixture")
    nested=folder/"sub";nested.mkdir();(nested/"nested.md").write_text("nested fictional text",encoding="utf-8")
    private=folder/".ssh";private.mkdir();(private/"hidden.txt").write_text("PRIVATE-FIXTURE",encoding="utf-8")
    out=traverse(db,"case_documents_page","documents",{"case_id":1,"limit":1})
    assert {d["name"] for d in out}=={"fixture.txt","nested.md"}
    assert str(folder) not in json.dumps(out)
    ref=next(x["document_id"] for x in out if x["name"]=="fixture.txt")
    args={"case_id":1,"document_id":ref,"max_chars":1000}
    first=page(db,"read_case_document_page",args)
    assert first["next_offset"]==1000 and first["text"]==good.read_text()[:1000]
    second=page(db,"read_case_document_page",{**args,"offset":1000})
    assert second["text_sha256"]==first["text_sha256"] and second["text"]==good.read_text()[1000:2000]
    end=page(db,"read_case_document_page",{**args,"offset":first["total_chars"]-1})
    assert end["next_offset"] is None and len(end["text"])==1
    assert page(db,"read_case_document_page",{**args,"case_id":2})["status"]=="document_unavailable"
    assert call(db,"read_case_document_page",{**args,"path":str(good)})[0] is None
    P.set_policy(db,"metadata",False);assert call(db,"read_case_document_page",args)[0] is None
    P.set_policy(db,"documents",False)
    good.write_text("updated fictional text",encoding="utf-8")
    assert page(db,"read_case_document_page",args)["status"]=="document_unavailable"
    monkeypatch.setattr(R,"_DOCUMENTS",R._Store(4096))
    assert page(db,"read_case_document_page",args)["status"]=="document_unavailable"

def test_document_scan_budget_explicit_partial_and_continuation(fixture,monkeypatch):
    db,folder,_=fixture;cases(db,1,folder)
    for n in ("a.pem","b.bin","c.txt","d.txt"):
        (folder/n).write_text("fixture",encoding="utf-8")
    monkeypatch.setattr(R,"MAX_EXAMINED",2)
    first=page(db,"case_documents_page",{"case_id":1})
    assert first["documents"]==[] and first["next_cursor"] and first["excluded"]==2
    second=page(db,"case_documents_page",{"case_id":1,"cursor":first["next_cursor"]})
    assert {x["name"] for x in second["documents"]}=={"c.txt","d.txt"} and second["next_cursor"] is None
    monkeypatch.setattr(R,"MAX_DIRECTORY_ENTRIES",2)
    result=page(db,"case_documents_page",{"case_id":1})
    assert result["status"]=="incomplete" and result["incomplete_reason"]=="directory_entry_limit"

def test_document_handles_expire_missing_and_hardlink(fixture,monkeypatch):
    db,folder,_=fixture;cases(db,1,folder)
    p=folder/"one.txt";p.write_text("fictional",encoding="utf-8")
    ref=page(db,"case_documents_page",{"case_id":1})["documents"][0]["document_id"]
    args={"case_id":1,"document_id":ref}
    p.unlink();assert page(db,"read_case_document_page",args)["status"]=="document_unavailable"
    p.write_text("fictional",encoding="utf-8")
    try:
        os.link(p,folder/"another.txt")
    except OSError:
        pass
    else:
        assert page(db,"case_documents_page",{"case_id":1})["documents"]==[]
        (folder/"another.txt").unlink()
    clock=[100.]
    monkeypatch.setattr(R.time,"monotonic",lambda:clock[0])
    ref=page(db,"case_documents_page",{"case_id":1})["documents"][0]["document_id"]
    clock[0]+=R.TTL_SECONDS+1
    assert page(db,"read_case_document_page",{"case_id":1,"document_id":ref})["status"]=="document_unavailable"

def test_large_document_listing_keyset_without_real_files(fixture,monkeypatch):
    db,folder,_=fixture;cases(db,1,folder)
    # 5105 invented directory entries. Real small-file scope tested above;
    # large fixture verifies iteration/order without disk churn or real files.
    class Entry:
        def __init__(self,n):self.name=n
        def is_dir(self,follow_symlinks=False):return False
    class Scandir:
        def __enter__(self):return iter([Entry(f"doc-{i:05d}.txt") for i in reversed(range(5105))])
        def __exit__(self,*_):pass
    monkeypatch.setattr(R.os,"scandir",lambda p:Scandir())
    monkeypatch.setattr(M,"_local_path",lambda p:Path(p))
    monkeypatch.setattr(M,"_document_roots",lambda *_:[folder])
    monkeypatch.setattr(M,"_inside_case_folders",lambda *_:True)
    monkeypatch.setattr(R,"_identity",lambda p:(1,int(p.stem.split("-")[1]),10,1))
    records=traverse(db,"case_documents_page","documents",{"case_id":1,"limit":100})
    assert len(records)==5105 and [x["name"] for x in records]==[f"doc-{i:05d}.txt" for i in range(5105)]

def test_real_stdio_discovery_legacy_personal_and_metadata_scope(fixture,monkeypatch):
    db,_,_=fixture;cases(db,2)
    P.set_policy(db,"metadata",False)
    payload=[{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}},
             {"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}},
             {"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"list_cases_page","arguments":{"limit":1}}},
             {"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"case_documents_page","arguments":{"case_id":1}}}]
    inp=io.BytesIO(("\n".join(json.dumps(x) for x in payload)+"\n").encode())
    out=io.BytesIO();M.serve(inp,out,db_factory=lambda:db,srv=M.COURT)
    r=[json.loads(line) for line in out.getvalue().splitlines()]
    names={x["name"] for x in r[1]["result"]["tools"]}
    assert {"list_cases_page","case_records_page","case_documents_page","read_case_document_page","list_cases"}<=names
    assert not r[2]["result"]["isError"] and r[3]["result"]["isError"]
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",False)
    assert "list_cases_page" not in {x["name"] for x in M.COURT.tools_list()}
    assert call(db,"list_cases_page")[0] is None

def test_descriptor_mismatch_does_not_read_other_fixture(fixture,monkeypatch):
    db,folder,_=fixture;cases(db,1,folder)
    p=folder/"one.txt";p.write_text("fixture original",encoding="utf-8")
    other=folder.parent/"other.txt";other.write_text("UNRELATED_FIXTURE",encoding="utf-8")
    ref=page(db,"case_documents_page",{"case_id":1})["documents"][0]["document_id"]
    real_open=os.open
    def changed(path,flags,*a,**kw):
        return real_open(other if Path(path)==p else path,flags,*a,**kw)
    monkeypatch.setattr(R.os,"open",changed)
    monkeypatch.setattr(R,"_extract",lambda *_:pytest.fail("Unexpected parser call"))
    result=page(db,"read_case_document_page",{"case_id":1,"document_id":ref})
    assert result["status"]=="document_unavailable" and "UNRELATED_FIXTURE" not in repr(result)

def test_recheck_permission_and_file_limits(fixture,monkeypatch):
    import stat
    from types import SimpleNamespace
    db,folder,_=fixture;cases(db,1,folder)
    attrs=dict(st_mode=stat.S_IFREG,st_dev=1,st_ino=1,st_nlink=1,st_size=41*1024*1024,st_mtime_ns=1)
    assert R._stat_identity(SimpleNamespace(**attrs)) is None
    attrs.update(st_size=1,st_ino=0)
    assert R._stat_identity(SimpleNamespace(**attrs)) is None
    verdict=iter((True,False))
    monkeypatch.setattr(P,"allowed",lambda *_:next(verdict))
    out,raw=call(db,"list_cases_page")
    assert out is None and "FIXTURE-0000" not in repr(raw)


def test_generation_revoke_reenable_all_capabilities(fixture,monkeypatch):
    db,folder,_=fixture;cases(db,3,folder)
    for n in ("a.txt","b.txt"):
        (folder/n).write_text("normal fixture",encoding="utf-8")
    a=page(db,"list_cases_page",{"limit":1})
    d=page(db,"case_documents_page",{"case_id":1,"limit":1})
    doc=d["documents"][0]["document_id"]
    original=P.grant_generation(db)
    P.set_policy(db,"off",False)
    assert P.grant_generation(db) is None
    assert call(db,"list_cases_page",{"cursor":a["next_cursor"]})[0] is None
    P.set_policy(db,"documents",False)
    assert P.grant_generation(db)!=original
    assert page(db,"list_cases_page",{"cursor":a["next_cursor"]})["status"]=="invalid_cursor"
    assert page(db,"case_documents_page",{"case_id":1,"cursor":d["next_cursor"]})["status"]=="invalid_cursor"
    assert page(db,"read_case_document_page",{"case_id":1,"document_id":doc})["status"]=="document_unavailable"
    fresh=page(db,"case_documents_page",{"case_id":1})["documents"][0]["document_id"]
    assert page(db,"read_case_document_page",{"case_id":1,"document_id":fresh})["text"]=="normal fixture"
    # Applying permission anew conservatively also invalidates existing handles.
    P.set_policy(db,"documents",False)
    assert page(db,"read_case_document_page",{"case_id":1,"document_id":fresh})["status"]=="document_unavailable"
    assert page(db,"list_cases")["cases"]

def test_legacy_generation_and_recheck_after_result(fixture,monkeypatch):
    db,_,_=fixture;cases(db,3)
    db.set_setting(P.SETTING,json.dumps({"scope":"metadata","consultant":False,"session":P._tag(db)}))
    assert P.current(db)==("metadata",False)
    first=page(db,"list_cases_page",{"limit":1})
    P.set_policy(db,"metadata",False)
    assert page(db,"list_cases_page",{"cursor":first["next_cursor"]})["status"]=="invalid_cursor"
    # Simulate trusted permission changing between execution and return.
    original=P.grant_generation
    g=original(db);calls=[0]
    def changed(d):
        calls[0]+=1
        return g if calls[0]<3 else "different-fixture-generation"
    monkeypatch.setattr(P,"grant_generation",changed)
    out,raw=call(db,"list_cases_page")
    assert out is None and "FIXTURE-0000" not in repr(raw)

def test_bounded_extract_normal_formats_and_low_limits(fixture,monkeypatch):
    import zipfile
    db,folder,_=fixture;cases(db,1,folder)
    (folder/"a.txt").write_text("normal plain fixture",encoding="utf-8")
    (folder/"b.html").write_text("<html><p>Normal HTML</p><p>Second</p></html>",encoding="utf-8")
    # ordinary benign small Office fixture, only main document XML.
    x=('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
       '<w:body><w:p><w:r><w:t>Normal DOCX</w:t></w:r></w:p></w:body></w:document>')
    with zipfile.ZipFile(folder/"c.docx","w",zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml",x)
    from pypdf import PdfWriter
    writer=PdfWriter();writer.add_blank_page(width=100,height=100)
    with (folder/"d.pdf").open("wb") as stream:writer.write(stream)
    docs={d["name"]:d["document_id"] for d in page(db,"case_documents_page",{"case_id":1})["documents"]}
    def read(name):return page(db,"read_case_document_page",{"case_id":1,"document_id":docs[name]})
    assert read("a.txt")["text"]=="normal plain fixture"
    assert read("b.html")["text"]=="Normal HTML\nSecond"
    assert read("c.docx")["text"]=="Normal DOCX"
    assert read("d.pdf")["status"]=="unsupported"
    monkeypatch.setattr(R,"MAX_DOCX_XML_BYTES",10)
    r=read("c.docx");assert r["status"]=="incomplete" and "text" not in r and r["next_offset"] is None
    monkeypatch.setattr(R,"MAX_PLAIN_BYTES",3)
    assert read("a.txt")["status"]=="incomplete"

def test_archive_budget_and_text_limit_artificial_low_limits(fixture,monkeypatch):
    import zipfile
    db,folder,_=fixture;cases(db,1,folder)
    (folder/"a.txt").write_text("normal fixture",encoding="utf-8")
    with zipfile.ZipFile(folder/"b.docx","w",zipfile.ZIP_STORED) as z:
        z.writestr("word/document.xml","normal fixture")
        z.writestr("fixture.txt","normal fixture")
    docs={d["name"]:d["document_id"] for d in page(db,"case_documents_page",{"case_id":1})["documents"]}
    def read(n):return page(db,"read_case_document_page",{"case_id":1,"document_id":docs[n]})
    monkeypatch.setattr(R,"MAX_DOCX_ENTRIES",1)
    assert read("b.docx")["status"]=="incomplete"
    monkeypatch.setattr(R,"MAX_DOCX_ARCHIVE_BYTES",10)
    assert read("b.docx")["status"]=="incomplete"
    monkeypatch.setattr(R,"MAX_EXTRACTED_CHARS",3)
    assert read("a.txt")["status"]=="incomplete"


def test_pdf_bytes_page_explicit_selected_file_and_eof(fixture,monkeypatch):
    import base64,hashlib
    from pypdf import PdfWriter
    db,folder,_=fixture;cases(db,2,folder)
    p=folder/"fixture.pdf"
    writer=PdfWriter();writer.add_blank_page(width=100,height=100)
    with p.open("wb") as stream:writer.write(stream)
    (folder/"passwords.txt").write_text("protected fixture",encoding="utf-8")
    (folder.parent/"unrelated.pdf").write_bytes(p.read_bytes())
    docs=page(db,"case_documents_page",{"case_id":1})["documents"]
    assert [d["name"] for d in docs]==["fixture.pdf"]
    ref=docs[0]["document_id"]
    args={"case_id":1,"document_id":ref}
    tool="read_case_document_bytes_page"
    monkeypatch.setattr(R,"MAX_BINARY_CHUNK",61)
    original=p.read_bytes()
    chunks=[];offset=0
    for _ in range(100):
        r=page(db,tool,{**args,"offset":offset,"max_bytes":61})
        assert r["status"]=="ok" and r["mime_type"]=="application/pdf"
        assert r["total_bytes"]==len(original) and r["offset"]==offset
        b=base64.b64decode(r["data_base64"],validate=True)
        assert len(b)==r["byte_count"]<=61 and hashlib.sha256(b).hexdigest()==r["chunk_sha256"]
        chunks.append(b)
        if r["eof"]:
            assert r["next_offset"] is None
            break
        assert r["next_offset"]==offset+len(b)
        offset=r["next_offset"]
    else:pytest.fail("Fixture pagination did not end")
    assert b"".join(chunks)==original
    assert page(db,tool,{**args,"offset":len(original)})["eof"] is True
    assert page(db,tool,{**args,"offset":len(original)+1})["status"]=="invalid_offset"
    assert call(db,tool,{**args,"offset":-1})[0] is None
    assert call(db,tool,{**args,"max_bytes":62})[0] is None
    assert call(db,tool,{**args,"path":str(p)})[0] is None
    assert page(db,tool,{**args,"case_id":2})["status"]=="document_unavailable"
    assert page(db,"read_case_document_page",args)["status"]=="unsupported"
    names={x["name"]:x for x in M.COURT.tools_list()}
    assert names[tool]["annotations"]["readOnlyHint"] is True and names[tool]["inputSchema"]["additionalProperties"] is False

def test_binary_revoke_change_and_descriptor_identity(fixture,monkeypatch):
    db,folder,_=fixture;cases(db,1,folder)
    p=folder/"fixture.txt";p.write_text("original fixture",encoding="utf-8")
    other=folder.parent/"other.txt";other.write_text("unrelated fixture",encoding="utf-8")
    tool="read_case_document_bytes_page"
    def args():
        return {"case_id":1,"document_id":page(db,"case_documents_page",{"case_id":1})["documents"][0]["document_id"]}
    a=args()
    P.set_policy(db,"metadata",False);assert call(db,tool,a)[0] is None
    P.set_policy(db,"documents",False);assert page(db,tool,a)["status"]=="document_unavailable"
    a=args()
    real_open=os.open
    with monkeypatch.context() as mp:
        def other_open(path,flags,*a,**kw):
            return real_open(other if Path(path)==p else path,flags,*a,**kw)
        mp.setattr(R.os,"open",other_open)
        raw=page(db,tool,a);assert raw["status"]=="document_unavailable" and "data_base64" not in raw
    p.write_text("additional normal fixture data",encoding="utf-8")
    assert page(db,tool,a)["status"]=="document_unavailable"
    a=args();monkeypatch.setattr(LIC,"background_allowed",lambda _:False)
    assert call(db,tool,a)[0] is None
    monkeypatch.setattr(LIC,"background_allowed",lambda _:True)
    p.unlink();assert page(db,tool,a)["status"]=="document_unavailable"

def test_binary_post_result_permission_recheck(fixture,monkeypatch):
    db,folder,_=fixture;cases(db,1,folder)
    (folder/"fixture.txt").write_text("normal fixture",encoding="utf-8")
    ref=page(db,"case_documents_page",{"case_id":1})["documents"][0]["document_id"]
    verdict=iter((True,False));monkeypatch.setattr(P,"allowed",lambda *_:next(verdict))
    out,raw=call(db,"read_case_document_bytes_page",{"case_id":1,"document_id":ref})
    assert out is None and "data_base64" not in repr(raw)


def test_legacy_commercial_read_tools_share_bounds(fixture,monkeypatch):
    from pypdf import PdfWriter
    import zipfile
    db,folder,_=fixture;cases(db,1,folder)
    p=folder/"fictional.md";p.write_text("# Fixture heading\nNormal fixture text",encoding="utf-8")
    a={"case_id":1,"path":str(p)}
    result=page(db,"read_file",a)
    assert result=={"file":str(p),"text":p.read_text()}
    assert page(db,"read_document",a)["text"]==p.read_text()
    outline=page(db,"document_outline",a)
    section=outline["sections"][0]["id"]
    assert "Normal fixture text" in page(db,"read_section",{**a,"section":section})["text"]
    db.conn.execute("INSERT INTO acts(case_id,name,url,saved_path) VALUES (1,'Fixture Act','https://fixture.invalid',?)",(str(p),))
    db.conn.commit()
    act_id=db.conn.execute("SELECT id FROM acts").fetchone()[0]
    assert page(db,"read_act",{"act_id":act_id})["text"]==p.read_text()
    d=folder/"fictional.docx"
    x=('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
       '<w:body><w:p><w:r><w:t>Normal DOCX</w:t></w:r></w:p></w:body></w:document>')
    with zipfile.ZipFile(d,"w",zipfile.ZIP_DEFLATED) as z:z.writestr("word/document.xml",x)
    assert page(db,"read_file",{"case_id":1,"path":str(d)})["text"]=="Normal DOCX"
    pdf=folder/"fictional.pdf";w=PdfWriter();w.add_blank_page(width=100,height=100)
    with pdf.open("wb") as stream:w.write(stream)
    for tool in ("read_file","read_document","document_outline","read_section"):
        out,raw=call(db,tool,{"case_id":1,"path":str(pdf),"section":"fixture"})
        assert out is None and "read_case_document_bytes_page" in repr(raw) and str(pdf) not in repr(raw)
    monkeypatch.setattr(R,"MAX_PLAIN_BYTES",3)
    for tool in ("read_file","read_document","document_outline","read_section"):
        out,raw=call(db,tool,{**a,"section":section})
        assert out is None and "read_case_document_bytes_page" in repr(raw)
    out,raw=call(db,"read_act",{"act_id":act_id})
    assert out is None and "read_case_document_bytes_page" in repr(raw)

def test_legacy_post_result_generation_change_denies(fixture,monkeypatch):
    db,folder,_=fixture;cases(db,1,folder)
    p=folder/"fictional.txt";p.write_text("NORMAL_FIXTURE_TEXT",encoding="utf-8")
    real=P.grant_generation
    g=real(db);counter=[0]
    def changed(d):
        counter[0]+=1
        return g if counter[0]==1 else "different-fixture-generation"
    monkeypatch.setattr(P,"grant_generation",changed)
    out,raw=call(db,"read_file",{"case_id":1,"path":str(p)})
    assert out is None and "NORMAL_FIXTURE_TEXT" not in repr(raw)

def test_docx_accumulation_budget_and_personal_parser_unchanged(fixture,monkeypatch):
    import zipfile
    db,folder,_=fixture;cases(db,1,folder)
    d=folder/"fictional.docx"
    x=('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
       '<w:body><w:p><w:r><w:t>Normal</w:t></w:r></w:p><w:p><w:r><w:t>DOCX</w:t></w:r></w:p></w:body></w:document>')
    with zipfile.ZipFile(d,"w",zipfile.ZIP_DEFLATED) as z:z.writestr("word/document.xml",x)
    monkeypatch.setattr(R,"MAX_EXTRACTED_CHARS",6)
    ref=page(db,"case_documents_page",{"case_id":1})["documents"][0]["document_id"]
    assert page(db,"read_case_document_page",{"case_id":1,"document_id":ref})["status"]=="incomplete"
    out,raw=call(db,"read_document",{"case_id":1,"path":str(d)})
    assert out is None and "read_case_document_bytes_page" in repr(raw)
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",False)
    monkeypatch.setattr(M,"_text_of",lambda _: "personal legacy fixture")
    assert M._text_or_index(db,d)=="personal legacy fixture"
