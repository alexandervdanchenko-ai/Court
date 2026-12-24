"""Offline money registry batch regression: exact amounts and SELECT budget."""
from datetime import date
import sqlite3
import time
import pytest
from courtmon import calc236 as C
TODAY=date(2026,12,24)

class FixtureDB:
 def __init__(self,count,*,dynamic=False):
  self.conn=sqlite3.connect(":memory:")
  self.conn.row_factory=sqlite3.Row
  self.conn.executescript("""
  CREATE TABLE cases(id INTEGER PRIMARY KEY,state TEXT);
  CREATE TABLE case_money(id INTEGER PRIMARY KEY,case_id INTEGER NOT NULL,status TEXT,kind TEXT,
    mode TEXT,amount_kop INTEGER,rate REAL,units REAL,date_from TEXT,date_to TEXT,
    interest236 INTEGER,interest_from TEXT,manual_amount REAL,manual_interest REAL,included INTEGER);
  CREATE TABLE case_money_received(id INTEGER PRIMARY KEY,case_id INTEGER NOT NULL,amount_kop INTEGER NOT NULL);
  """)
  self.conn.executemany("INSERT INTO cases VALUES(?,?)",
    ((i,"Архив" if i==1 else "В производстве") for i in range(1,count+2)))
  # Reverse first appearance of case_id deliberately: global folding order
  # must remain the legacy DISTINCT order, irrespective of streamed SQL grouping.
  for cid in range(count,0,-1):
   self.conn.execute("INSERT INTO case_money(case_id,status,kind,mode,amount_kop,included) VALUES(?,?,?,?,?,?)",
    (cid,"awarded","salary","fixed",10000+cid,1))
   self.conn.execute("INSERT INTO case_money(case_id,status,kind,mode,amount_kop,manual_amount,included) VALUES(?,?,?,?,?,?,?)",
    (cid,"planned","legacy" if cid%2 else "moral","fixed",20000+cid,123.45 if cid%3==0 else None,0 if cid%7==0 else 1))
   self.conn.execute("INSERT INTO case_money_received(case_id,amount_kop) VALUES(?,?)",(cid,100+cid))
  self.conn.execute("INSERT INTO case_money_received(case_id,amount_kop) VALUES(?,?)",(count+1,333))
  if dynamic:
   self.conn.execute("INSERT INTO case_money(case_id,status,kind,mode,rate,date_from,date_to,included) VALUES(?,?,?,?,?,?,?,?)",
    (1,"planned","average","workdays",5000,"2026-01-12","2026-02-01",1))
   self.conn.execute("INSERT INTO case_money(case_id,status,kind,mode,amount_kop,interest236,interest_from,manual_interest,included) VALUES(?,?,?,?,?,?,?,?,?)",
    (2,"awarded","salary","fixed",1000000,1,"2026-01-01",None,1))
   self.conn.execute("INSERT INTO case_money(case_id,status,kind,mode,amount_kop,interest236,interest_from,manual_interest,included) VALUES(?,?,?,?,?,?,?,?,?)",
    (2,"planned","salary","fixed",1000000,1,"2026-01-01",12.34,1))
  self.conn.commit()
 def case(self,cid):
  return self.conn.execute("SELECT id,state FROM cases WHERE id=?",(cid,)).fetchone()
 def get_setting(self,key,default=""):
  return default

def legacy(db,today,active_only=False):
 # Reference: original d18af2f totals algorithm, retaining case_totals' same
 # public legal computation and exact DISTINCT/id iteration/rounding behavior.
 out={"awarded":C._empty(),"planned":C._empty(),"cases":{}}
 ids=[r[0] for r in db.conn.execute("SELECT DISTINCT case_id FROM case_money")]
 for cid in ids:
  if active_only:
   c=db.case(cid)
   if c is None or (c["state"] or "")=="Архив":continue
  t=C.case_totals(db,cid,today)
  for g in ("awarded","planned"):
   for k,v in t[g].items():out[g][k]+=v
  out["cases"][cid]={g:round(sum(t[g].values()),2) for g in ("awarded","planned")}
 for g in ("awarded","planned"):
  out[g]={k:round(v,2) for k,v in out[g].items()}
 rec=C.received_by_case(db);total_rec=0.0
 for cid,v in rec.items():
  if active_only:
   c=db.case(cid)
   if c is None or (c["state"] or "")=="Архив":continue
  out["cases"].setdefault(cid,{"awarded":0.0,"planned":0.0})["received"]=round(v,2)
  total_rec+=v
 out["received"]=round(total_rec,2);rem_total=0.0
 for cid,v in out["cases"].items():
  v.setdefault("received",0.0)
  v["remaining"]=round(max((v.get("awarded") or 0)-v["received"],0),2)
  rem_total+=v["remaining"]
 out["remaining"]=round(rem_total,2)
 return out

@pytest.mark.parametrize("count",[170,500])
def test_money_registry_batch_exact_output_and_select_budget(count):
 db=FixtureDB(count)
 try:
  queries=[]
  db.conn.set_trace_callback(lambda q:queries.append(q) if q.lstrip().upper().startswith("SELECT") else None)
  before=db.conn.total_changes
  start=time.perf_counter();expected=legacy(db,TODAY);old_seconds=time.perf_counter()-start
  assert len(queries)==count+2
  queries.clear()
  start=time.perf_counter();got=C.totals(db,TODAY);new_seconds=time.perf_counter()-start
  assert len(queries)==3
  assert got==expected and list(got["cases"])==list(expected["cases"])
  assert db.conn.total_changes==before
  assert got["cases"][count+1]=={"awarded":0.0,"planned":0.0,"received":3.33,"remaining":0}
  assert got["cases"][1]["awarded"]==100.01
  print(f"money {count}: legacy {count+2} SELECTs {old_seconds:.6f}s; batch 3 SELECTs {new_seconds:.6f}s")
 finally:db.conn.close()

def test_workdays_interest_manual_and_active_only_unchanged():
 db=FixtureDB(3,dynamic=True)
 try:
  got=C.totals(db,TODAY)
  assert got==legacy(db,TODAY)
  assert got["planned"]["average"]==75000
  assert got["planned"]["comp236"]==12.34
  assert got["awarded"]["comp236"]>0
  filtered=C.totals(db,TODAY,active_only=True)
  assert filtered==legacy(db,TODAY,active_only=True)
  assert 1 not in filtered["cases"] and 1 in got["cases"]
 finally:db.conn.close()

def test_no_money_rows_receipt_only_and_no_unneeded_batch():
 db=FixtureDB(0)
 try:
  queries=[];db.conn.set_trace_callback(lambda q:queries.append(q) if q.lstrip().upper().startswith("SELECT") else None)
  got=C.totals(db,TODAY)
  assert len(queries)==2
  assert got["cases"][1]=={"awarded":0.0,"planned":0.0,"received":3.33,"remaining":0}
 finally:db.conn.close()
