"""Synthetic-only local source observation lifecycle; no product import or migration."""
import ast, hashlib, json, os, re, sqlite3, sys, unittest
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
SOURCE=Path(os.environ.get("CM_FIXTURE_DB_SOURCE",Path(__file__).resolve().parents[1]/"courtmon"/"db.py")).resolve()
DB_BLOB="47565e1da8500f834814a78494d1bad0f5edf6af"
BASE="bd2fce11ed5370edd68e73ddae5751e21def88a8"
AUDIT="078c26e3456135ad38c2a4eb2251ea349df10aaa"
DENIED=[]; MEMORY=[]; DB_SHA256=None
def existing_schema_fixture():
    global DB_SHA256
    raw=SOURCE.read_bytes()
    if hashlib.sha1(("blob %d\0"%len(raw)).encode()+raw).hexdigest()!=DB_BLOB:
        raise AssertionError("wrong db.py blob")
    DB_SHA256=hashlib.sha256(raw).hexdigest()
    tree=ast.parse(raw,filename="courtmon/db.py")
    schema=ast.literal_eval(next(n.value for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="SCHEMA" for t in n.targets)))
    conn=sqlite3.connect(":memory:")
    conn.row_factory=sqlite3.Row
    conn.set_authorizer(lambda action,*_:sqlite3.SQLITE_DENY if action in (sqlite3.SQLITE_ATTACH,sqlite3.SQLITE_DETACH) else sqlite3.SQLITE_OK)
    for table in ("courts","cases"):
        conn.execute(re.search(r"CREATE TABLE IF NOT EXISTS "+table+r" \([\s\S]*?\n\);",schema).group())
    db=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=="Database")
    update=next(n for n in db.body if isinstance(n,ast.FunctionDef) and n.name=="update_case_fields")
    namespace={}
    exec(compile(ast.Module(body=[update],type_ignores=[]),"courtmon/db.py:fixture","exec"),namespace)
    return conn,namespace["update_case_fields"]
def insert_fixture_case(conn):
    return conn.execute("INSERT INTO cases(category,number,url,uid,created_at,updated_at) VALUES(?,?,?,?,?,?)",
        ("synthetic","synthetic-number","synthetic-a","uid-a","2000-01-01 00:00:00","2000-01-01 00:00:00")).lastrowid

@dataclass(frozen=True)
class Anchor:
    """Raw row values only for invalidation, not source identity."""
    url:str
    uid:str|None
    court_id:int
    instance:str
    number:str
    monitored:bool=True
@dataclass(frozen=True)
class Identity:
    """Fixture assertion, not an actual source parser or trusted authority."""
    tag:str
    locator:str
    published_uid:str|None=None
    docket_id:str|None=None
    proceeding_id:str|None=None
@dataclass(frozen=True)
class Selection:
    handle:int       # local lookup only
    ref:str          # fixture stand-in for nonreusing local selection token
    epoch:int
    anchor:Anchor
@dataclass(frozen=True)
class Ticket:
    selection:Selection
    serial:int
@dataclass(frozen=True)
class Evidence:
    proof_id:str
    anchor:Anchor
    identity:Identity
    complete:bool
@dataclass(frozen=True)
class Accepted:
    ticket:Ticket
    identity:Identity
    proof_id:str

class LocalFixture:
    """Pure event model; committed events assumed complete and ordered, not proven."""
    def __init__(self):
        self.by_handle={}; self.refs=set(); self.pending={}; self.confirmed={}
        self.history=[]; self.proofs=set(); self.epoch=0; self.serial=0
    def invalidate(self,handle):
        sel=self.by_handle.pop(handle,None)
        if sel is not None:
            self.pending.pop(sel.ref,None); self.confirmed.pop(sel.ref,None)
    def choose(self,handle,anchor,ref):
        """Explicit selection; never deduced from handle/number/order."""
        if (type(ref) is not str or not ref or ref in self.refs or
                type(anchor) is not Anchor or not anchor.monitored or not anchor.url):
            raise ValueError("fixture requires fresh explicit selection")
        self.invalidate(handle); self.epoch+=1; self.refs.add(ref)
        sel=Selection(handle,ref,self.epoch,anchor); self.by_handle[handle]=sel
        return sel
    def edit(self,handle,anchor):
        sel=self.by_handle.get(handle)
        if sel is not None and anchor!=sel.anchor: self.invalidate(handle)
    def remove(self,handle):
        self.invalidate(handle)
    def coverage_lost(self,handle):
        self.invalidate(handle)
    def begin(self,handle):
        sel=self.by_handle.get(handle)
        if sel is None: raise ValueError("no selection")
        self.serial+=1; ticket=Ticket(sel,self.serial); self.pending[sel.ref]=ticket
        return ticket
    def current(self,handle):
        sel=self.by_handle.get(handle)
        return None if sel is None or sel.ref in self.pending else self.confirmed.get(sel.ref)
    @staticmethod
    def _valid(identity,anchor):
        # Synthetic locators assert already validated exact binding, NOT URL parsing.
        if type(identity) is not Identity or identity.locator!=anchor.url: return False
        if identity.tag=="mgs":
            return bool(identity.published_uid and identity.published_uid==anchor.uid and
                        identity.docket_id is None and identity.proceeding_id is None)
        if identity.tag=="kad":
            # Never confuse docket/proceeding IDs with a judicial UID.
            return bool(identity.published_uid is None and identity.docket_id and identity.proceeding_id)
        return False
    def finish(self,ticket,evidence):
        sel=ticket.selection
        if self.by_handle.get(sel.handle)!=sel or self.pending.get(sel.ref)!=ticket: return False
        self.pending.pop(sel.ref)
        if type(evidence) is not Evidence or evidence.complete is not True or not evidence.proof_id or evidence.proof_id in self.proofs:
            self.confirmed.pop(sel.ref,None)
            return False
        if evidence.anchor!=sel.anchor or not self._valid(evidence.identity,sel.anchor):
            self.invalidate(sel.handle); return False
        prior=[x for x in self.history if x.ticket.selection==sel]
        if prior and prior[-1].identity!=evidence.identity:
            self.invalidate(sel.handle); return False
        conflicts=[other for other in self.by_handle.values() if other!=sel and any(
            x.ticket.selection==other and x.identity==evidence.identity for x in self.history)]
        if conflicts:
            for other in conflicts: self.invalidate(other.handle)
            self.invalidate(sel.handle); return False
        observed=Accepted(ticket,evidence.identity,evidence.proof_id)
        self.confirmed[sel.ref]=observed; self.proofs.add(evidence.proof_id); self.history.append(observed)
        return True

A=Anchor("synthetic-a","uid-a",1,"First","synthetic-number")
B=replace(A,url="synthetic-b",uid="uid-b")
M=Identity("mgs",A.url,published_uid=A.uid)
K=Anchor("synthetic-kad",None,2,"First","synthetic-number")
K1=Identity("kad",K.url,docket_id="docket",proceeding_id="p1")
K2=replace(K1,proceeding_id="p2")
class ExistingSchema(unittest.TestCase):
    def test_existing_aba_invisible(self):
        conn,update=existing_schema_fixture()
        try:
            cols={x["name"] for x in conn.execute("PRAGMA table_info(cases)")}
            self.assertTrue({"id","url","uid","created_at","updated_at"}<=cols)
            self.assertFalse({"selection_epoch","observation_id","anchor_revision"}&cols)
            cid=insert_fixture_case(conn); conn.commit()
            query="SELECT id,url,uid,created_at,updated_at FROM cases WHERE id=?"
            old=tuple(conn.execute(query,(cid,)).fetchone())
            update(SimpleNamespace(conn=conn),cid,url=B.url,uid=B.uid)
            update(SimpleNamespace(conn=conn),cid,url=A.url,uid=A.uid)
            self.assertEqual(old,tuple(conn.execute(query,(cid,)).fetchone()))
        finally: conn.close()
    def test_existing_rowid_reuse(self):
        conn,_=existing_schema_fixture()
        try:
            cid=insert_fixture_case(conn); conn.commit()
            old=tuple(conn.execute("SELECT * FROM cases WHERE id=?",(cid,)).fetchone())
            # Direct synthetic SQLite operation demonstrates the schema property;
            # not a call to application deletion or any actual user data.
            conn.execute("DELETE FROM cases WHERE id=?",(cid,));conn.commit()
            new=insert_fixture_case(conn);conn.commit()
            self.assertEqual(cid,new)
            self.assertEqual(old,tuple(conn.execute("SELECT * FROM cases WHERE id=?",(new,)).fetchone()))
        finally:conn.close()

class Lifecycle(unittest.TestCase):
    def confirmed(self):
        m=LocalFixture(); sel=m.choose(1,A,"selection-a"); t=m.begin(1)
        self.assertTrue(m.finish(t,Evidence("proof-a",A,M,True)))
        self.assertIsNotNone(m.current(1))
        return m,sel,t
    def test_no_inferred_selection_or_unverified_current(self):
        m=LocalFixture();self.assertIsNone(m.current(1))
        with self.assertRaises(ValueError): m.begin(1)
        m.choose(1,A,"selection-a");self.assertIsNone(m.current(1))
        m.begin(1);self.assertIsNone(m.current(1))
    def test_url_or_uid_edit_aba_never_rebind(self):
        for changed in (replace(A,url=B.url),replace(A,uid=B.uid)):
            with self.subTest(changed=changed):
                m,sel,_=self.confirmed();t=m.begin(1)
                m.edit(1,changed);m.edit(1,A)
                self.assertIsNone(m.current(1));self.assertFalse(m.finish(t,Evidence("late",A,M,True)))
                new=m.choose(1,A,"selection-b")
                self.assertGreater(new.epoch,sel.epoch);self.assertIsNone(m.current(1));self.assertEqual(len(m.history),1)
    def test_delete_readd_same_handle_cannot_reuse_ref_or_proof(self):
        m,sel,t=self.confirmed();m.remove(1)
        with self.assertRaises(ValueError):m.choose(1,A,sel.ref)
        new=m.choose(1,A,"selection-b")
        self.assertGreater(new.epoch,sel.epoch)
        self.assertFalse(m.finish(t,Evidence("late",A,M,True)))
        self.assertFalse(m.finish(m.begin(1),Evidence("proof-a",A,M,True)))
        self.assertIsNone(m.current(1));self.assertEqual(len(m.history),1)
    def test_newest_ticket_wins_no_replay(self):
        m=LocalFixture();m.choose(1,A,"selection-a")
        old=m.begin(1);new=m.begin(1)
        self.assertFalse(m.finish(old,Evidence("old",A,M,True)));self.assertIsNone(m.current(1))
        self.assertTrue(m.finish(new,Evidence("new",A,M,True)))
        self.assertFalse(m.finish(new,Evidence("replay",A,M,True)))
        self.assertEqual(m.current(1).proof_id,"new")
    def test_partial_refresh_retains_old_history_inactive(self):
        m,_,_=self.confirmed();old=m.current(1);t=m.begin(1)
        self.assertIsNone(m.current(1))
        self.assertFalse(m.finish(t,Evidence("partial",A,M,False)))
        self.assertIsNone(m.current(1));self.assertEqual(m.history,[old])
    def test_mismatch_observed_anchor_invalidates(self):
        m,_,_=self.confirmed()
        self.assertFalse(m.finish(m.begin(1),Evidence("wrong",B,M,True)))
        self.assertIsNone(m.current(1))
        with self.assertRaises(ValueError):m.begin(1)
        self.assertEqual(len(m.history),1)
    def test_duplicate_identity_fails_both_selections(self):
        m,_,_=self.confirmed();m.choose(2,A,"selection-b")
        self.assertFalse(m.finish(m.begin(2),Evidence("proof-b",A,M,True)))
        self.assertIsNone(m.current(1));self.assertIsNone(m.current(2));self.assertEqual(len(m.history),1)
    def test_distinct_kad_proceedings_not_collapsed(self):
        m=LocalFixture();m.choose(1,K,"selection-a");m.choose(2,K,"selection-b")
        self.assertTrue(m.finish(m.begin(1),Evidence("proof-1",K,K1,True)))
        self.assertTrue(m.finish(m.begin(2),Evidence("proof-2",K,K2,True)))
        self.assertNotEqual(m.current(1).identity,m.current(2).identity)
    def test_no_fake_uid_or_missing_proceeding(self):
        for anchor,identity in ((A,replace(M,published_uid=None)),(K,replace(K1,published_uid=K1.docket_id)),(K,replace(K1,proceeding_id=None)),(A,replace(M,tag="unknown"))):
            with self.subTest(identity=identity):
                m=LocalFixture();m.choose(1,anchor,"selection-a")
                self.assertFalse(m.finish(m.begin(1),Evidence("proof",anchor,identity,True)))
                self.assertIsNone(m.current(1))
    def test_other_anchor_edits_invalidate_noop_does_not(self):
        for changed in (replace(A,court_id=2),replace(A,instance="Appeal"),replace(A,number="Other"),replace(A,monitored=False)):
            with self.subTest(changed=changed):
                m,_,_=self.confirmed();m.edit(1,A);self.assertIsNotNone(m.current(1))
                m.edit(1,changed);self.assertIsNone(m.current(1))
    def test_coverage_loss_rejects_pending_even_if_row_unchanged(self):
        m,_,_=self.confirmed();t=m.begin(1);m.coverage_lost(1)
        self.assertFalse(m.finish(t,Evidence("late",A,M,True)))
        self.assertIsNone(m.current(1));self.assertEqual(len(m.history),1)
    def test_later_changed_proceeding_requires_reselection_even_after_partial(self):
        m=LocalFixture();m.choose(1,K,"selection-a")
        self.assertTrue(m.finish(m.begin(1),Evidence("proof-1",K,K1,True)))
        self.assertFalse(m.finish(m.begin(1),Evidence("partial",K,K1,False)))
        self.assertFalse(m.finish(m.begin(1),Evidence("proof-2",K,K2,True)))
        self.assertIsNone(m.current(1))
        with self.assertRaises(ValueError):m.begin(1)
        self.assertEqual(len(m.history),1)

if __name__=="__main__":
    allowed={os.path.normcase(os.path.abspath(str(SOURCE))),os.path.normcase(os.path.abspath(__file__))}
    prefix=os.path.normcase(os.path.abspath(sys.base_prefix))+os.sep
    def audit(event,args):
        deny=event.startswith(("socket.","subprocess.","winreg.","ctypes.","os.spawn","os.exec","os.startfile")) or event in {"os.system","sqlite3.enable_load_extension","sqlite3.load_extension"}
        if event=="sqlite3.connect":
            deny=args[0]!=":memory:"
            if not deny:MEMORY.append("memory")
        if event=="open":
            f,mode,flags=args
            deny=bool(flags&(os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_APPEND|os.O_TRUNC))
            if isinstance(f,(str,bytes,os.PathLike)):
                p=os.path.normcase(os.path.abspath(os.fsdecode(f)))
                deny=deny or (p not in allowed and not p.startswith(prefix))
            else:deny=True
        if deny:
            DENIED.append(event);raise PermissionError("fixture audit deny: "+event)
    sys.addaudithook(audit)
    suite=unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    print(json.dumps({"base_commit":BASE,"audit_commit":AUDIT,"source_blob":DB_BLOB,"source_sha256":DB_SHA256,
        "tests":result.testsRun,"failures":len(result.failures),"errors":len(result.errors),"skipped":len(result.skipped),
        "guard_denied":DENIED,"memory_connections":MEMORY,"python":sys.version,"sqlite":sqlite3.sqlite_version},sort_keys=True))
    sys.exit(0 if result.wasSuccessful() and not DENIED else 1)
