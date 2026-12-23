"""Synthetic explicit dialog controller and isolated EGO ownership tests."""
from pathlib import Path
from courtmon import kad_search as ks
from courtmon.kad_search_controller import ManualKadSearchController
from courtmon.kad_search_session import run_owned_search

URL="https://kad.arbitr.ru/Card/12345678-1234-1234-1234-123456789abc"
MATCH=ks.CaseSearchMatch("А50-5568/2008",URL)
RESULT=ks.CaseSearchResult("match",(MATCH,),1)

def test_confirm_exact_and_one_use():
    c=ManualKadSearchController()
    assert c.begin("not number") is None
    t=c.begin("A50-5568/2008")
    assert c.begin("A50-5568/2008") is None
    assert c.confirm(t,t.query.number) is None
    assert c.complete(t,RESULT,t.query.number).status=="confirm"
    assert c.confirm(t,t.query.number)=={"number":MATCH.number,"url":URL}
    assert c.confirm(t,t.query.number) is None

def test_stale_cancel_and_malicious():
    c=ManualKadSearchController()
    t=c.begin("A50-5568/2008")
    assert c.complete(t,RESULT,"A50-5569/2008").status=="stale"
    assert c.confirm(t,t.query.number) is None
    t=c.begin("A50-5568/2008")
    bad=ks.CaseSearchResult("match",(ks.CaseSearchMatch(MATCH.number,URL+"?x=1"),),1)
    assert c.complete(t,bad,t.query.number).status=="unconfirmed"
    t=c.begin("A50-5568/2008")
    c.cancel()
    assert t.cancel.is_set()
    assert c.complete(t,RESULT,t.query.number).status=="stale"

def test_short_year_needs_explicit_confirmation():
    c=ManualKadSearchController()
    t=c.begin("A50-5568/08")
    assert c.complete(t,RESULT,t.query.number).status=="unconfirmed"
    t=c.begin("A50-5568/08")
    candidate=ks.CaseSearchResult("needs_confirmation",(MATCH,),1)
    assert c.complete(t,candidate,t.query.number).status=="confirm"
    c.reject(t)
    assert c.confirm(t,t.query.number) is None

class FakeEgo:
    def __init__(self,space,state_file,*,bad_owner=False,other_tab=False):
        self.space=space
        self.key="ego-"+space
        self.directory=state_file.parent
        self.bad_owner=bad_owner
        self.other_tab=other_tab
        self.ops=[]
        self.rows=[{"id":"blank","url":"about:blank"}]
    def launch(self,url,wait):
        assert url=="about:blank"
        assert not (self.directory/"bridge.json").exists()
        return True
    def rpc(self,op,**kw):
        self.ops.append((op,kw))
        if op=="ping":
            return {"name":"some-other-space" if self.bad_owner else self.space,"space":"owned"}
        if op=="open":
            assert kw["fresh"] is True
            self.rows.append({"id":"owned-tab","url":"about:blank"})
            return {"label":"owned-tab"}
        if op=="close":
            assert kw["label"]=="owned-tab"
            self.rows=[x for x in self.rows if x["id"]!="owned-tab"]
        if op=="quit":
            return True
    def pages(self):
        return list(self.rows)

class FakeTab:
    def __init__(self,ego,label):
        self.ego=ego
        assert label=="owned-tab"
    def call(self,*args,**kwargs):
        return {"result":{"value":True}}

def run_fake(*,bad_owner=False,other_tab=False,manual=False):
    instances=[]
    def factory(**kw):
        e=FakeEgo(**kw,bad_owner=bad_owner,other_tab=other_tab)
        instances.append(e)
        return e
    def search(tab,number,_cancel):
        assert not _cancel()
        for row in tab.ego.rows:
            if row["id"]=="owned-tab":
                row["url"]=ks.HOME
        if other_tab:
            tab.ego.rows.append({"id":"user-tab","url":"https://example.invalid/"})
        return ks.CaseSearchResult("manual_required") if manual else RESULT
    ticket=ManualKadSearchController().begin("А50-5568/2008")
    result=run_owned_search(ticket,_factory=factory,_tab=FakeTab,_handoff=lambda *_:False,_search=search)
    return result,instances[0]

def test_unique_task_and_owned_cleanup_only():
    result,a=run_fake()
    _,b=run_fake()
    assert result==RESULT and a.space!=b.space and a.directory!=b.directory
    assert [op for op,_ in a.ops if op in ("close","quit")]==["close","quit"]
    assert a.rows==[{"id":"blank","url":"about:blank"}]

def test_unknown_owner_manual_and_extra_tabs_preserved():
    for kwargs in ({"bad_owner":True},{"other_tab":True},{"manual":True}):
        _,e=run_fake(**kwargs)
        assert not any(op in ("close","quit") for op,_ in e.ops)
        if kwargs.get("bad_owner"):
            assert not any(op=="open" for op,_ in e.ops)

def test_cancel_before_launch():
    t=ManualKadSearchController().begin("А50-5568/2008")
    t.cancel.set()
    def forbidden(**kw):
        raise AssertionError("no launch")
    assert run_owned_search(t,_factory=forbidden).status=="cancelled"
