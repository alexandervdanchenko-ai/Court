from types import SimpleNamespace
import pytest
from courtmon import monitor as M, chains, sudrf, highcourts as H
from test_highcourts_exact_selection import _base_chain, _vs_card

FI_COURT="Первый районный суд города Москвы"
FI_NUM="2-100/2026"
NUMBER_FIELD="Номер дела в первой инстанции"

def lower_card(court,number=FI_NUM):
    return SimpleNamespace(lower=lambda field:number if field==NUMBER_FIELD else court)

@pytest.mark.parametrize("court,number",[
    ("",FI_NUM),
    ("Первый районный суд другого региона",FI_NUM),
    (FI_COURT,"2-100/2026-А"),
    (FI_COURT,"чужой текст 2-100/2026"),
])
def test_lower_identity_requires_full_court_and_exact_number(court,number):
    assert not M._same_lower(lower_card(court,number),FI_COURT,FI_NUM)

def test_lower_identity_accepts_presentation_only():
    assert M._same_lower(lower_card("  "+FI_COURT.upper()+"  ","02-100/2026"),FI_COURT,FI_NUM)

def test_chain_identity_prefers_selected_and_rejects_conflict():
    case={"instance":"Кассация","fi_court":FI_COURT,"fi_number":FI_NUM,"number":"8Г-100/2026"}
    other={**case,"fi_court":"Другой суд","fi_number":"2-999/2026"}
    assert M._known_lower_identity(case,[other,case])==(FI_COURT,FI_NUM)
    blank={**case,"fi_court":"","fi_number":""}
    assert M._known_lower_identity(blank,[other,case])==("","")
    assert M._known_lower_identity(blank,[case,{**case,"fi_number":"02-100/2026"}])==(FI_COURT,FI_NUM)
    assert M._known_lower_identity(blank,[{**case,"fi_number":"2-999/2025 (2-100/2026)"},case])==(FI_COURT,FI_NUM)

def test_lower_search_reports_unconfirmed_court_and_preserves_partial(monkeypatch):
    court=dict(id=9,name="Fixture cassation",url="https://fixture.sudrf.ru")
    base=court["url"]+"/modules.php?name=sud_delo&name_op=case&case_id="
    rows=[SimpleNamespace(url=base+str(i)) for i in range(4)]
    cards={rows[0].url:lower_card(FI_COURT),rows[1].url:lower_card(""),
           rows[2].url:sudrf.SudrfError("fixture unavailable"),rows[3].url:lower_card(FI_COURT)}
    class S:
        def get(self,url):
            if isinstance(cards.get(url),Exception): raise cards[url]
            return "fixture"
    monkeypatch.setattr(sudrf,"search_form_url",lambda *a,**kw:"form")
    monkeypatch.setattr(sudrf,"extract_captcha",lambda *a,**kw:(None,None))
    monkeypatch.setattr(sudrf,"complete_kartoteka",lambda *a,**kw:{})
    monkeypatch.setattr(sudrf,"search_url",lambda *a,**kw:"results")
    monkeypatch.setattr(sudrf,"parse_search",lambda *a:rows)
    monkeypatch.setattr(sudrf,"parse_card",lambda html,url:cards[url])
    notes=[]
    found=M._search_by_lower(S(),court,{},FI_COURT,FI_NUM,notes=notes)
    assert [u for u,_ in found]==[rows[0].url,rows[3].url]
    assert len(notes)==2

def test_actual_related_vs_uses_selected_case_and_client(monkeypatch):
    lo=_base_chain()
    lo["court_level"]="district"
    cas=_base_chain(id=2,instance="Кассация",court_level="cassation",
                    fi_number=lo["number"],fi_court=lo["court_name"])
    wrong=dict(cas,id=3,fi_number="2-999/2026",fi_court="Другой суд",client="Другой Иван Иванович")
    vs={"id":77,"name":H.VSRF_NAME,"enabled":True,"platform":"vsrf","level":"supreme"}
    db=SimpleNamespace(courts=lambda:[vs])
    monkeypatch.setattr(M,"load_v4",lambda *a:None)
    monkeypatch.setattr(chains,"members",lambda *a:([wrong,lo,cas],{}))
    monkeypatch.setattr(M,"known_keys",lambda *a:(set(),set()))
    monkeypatch.setattr(M,"is_known",lambda *a:False)
    wrong["url"]=lo["url"]=cas["url"]=""
    url=H.VSRF+"/lk/practice/claims/one"
    number="5-КГ26-1-К2"
    calls=[]
    def find(*a,**kw):
        calls.append(kw)
        return [(url,number,{})]
    monkeypatch.setattr(H,"vsrf_find",find)
    found,notes=M.find_all_instances(SimpleNamespace(get=lambda *a,**kw:_vs_card()),db,lo)
    assert calls==[{"fio":lo["client"].strip(),"fi_number":lo["number"]}]
    assert len(found)==1 and not notes
