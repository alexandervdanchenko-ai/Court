import pytest
from admincenter.admin_console_navigation import ReadGrant,Observation,navigation,render_navigation
NOW=2000
P=ReadGrant('product','owner-1',True,NOW+3600)
I=ReadGrant('infrastructure','owner-1',True,NOW+3600)
W=ReadGrant('website','owner-1',True,NOW+3600)
def n(**kw):
    inp=dict(enabled=True,operator_binding='owner-1',now=NOW,grants=(P,),observations=());inp.update(kw);return navigation(**inp)

def test_disabled_and_no_grants(): assert n(enabled=False) is None and n(grants=()) is None

def test_domains_independent():
    rows=n(observations=(Observation('infrastructure','verified',NOW),Observation('product','verified',NOW),Observation('website','verified',NOW)))
    assert [r[2] for r in rows]==['locked','verified','locked']
    assert rows[0][3]==rows[2][3]==() and rows[1][3]

@pytest.mark.parametrize('grant',[ReadGrant('product','wrong',True,NOW+100),ReadGrant('product','owner-1',False,NOW+100),ReadGrant('product','owner-1',1,NOW+100),ReadGrant('product','owner-1',True,NOW),ReadGrant('product','owner-1',True,True),ReadGrant('unknown','owner-1',True,NOW+100),{'domain':'product'}])
def test_invalid_scope(grant): assert n(grants=(grant,)) is None

def test_duplicates_fail_closed():
    assert n(grants=(P,P)) is None
    assert n(observations=(Observation('product','verified',NOW),Observation('product','verified',NOW))) is None

@pytest.mark.parametrize('observed,state,expect',[(NOW,'verified','verified'),(NOW-300,'verified','verified'),(NOW-301,'verified','stale'),(NOW+1,'verified','unknown'),(True,'verified','unknown'),(NOW,'made-up','unknown')])
def test_freshness(observed,state,expect): assert n(observations=(Observation('product',state,observed),))[1][2]==expect

def test_render_only_disabled_controls_and_no_operator():
    marker='<script>bad</script>'
    grants=tuple(ReadGrant(x,marker,True,NOW+1) for x in ('infrastructure','product','website'))
    html=render_navigation(enabled=True,operator_binding=marker,now=NOW,grants=grants)
    assert '<script>' not in html and marker not in html and '<form' not in html
    assert html.count('type="button" disabled')==9
    assert 'Сервер' in html and 'CourtMonitor' in html and 'Сайт' in html
