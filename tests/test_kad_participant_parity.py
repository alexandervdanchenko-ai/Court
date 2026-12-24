import json
from courtmon import kad, arb
from courtmon.db import Database

URL="https://kad.arbitr.ru/Card/11111111-2222-3333-4444-555555555555"
def card(rows,complete=True):
    html='<div class="b-case-header"><span class="js-case-header-case_num">\u041040-123/2026</span></div><div id="gr_case_partps"><table><tbody><tr>'+rows+'</tr></tbody></table></div>'
    if complete:
        html+='<!-- cm-kad-chrono-complete --><div id="cm-chrono-all"><div class="b-chrono-item"></div></div>'
    return kad.parse_card(html,URL)

def cell(css,*rows):
    return '<td class="'+css+'"><ul>'+''.join('<li>'+row+'</li>' for row in rows)+'</ul></td>'

def test_roles_ambiguous_names_and_explicit_inn():
    c=card(cell('plaintiffs','<a>Example</a> \u0418\u041d\u041d: 1000000001','<a>Example</a> \u0418\u041d\u041d: 1000000002','<a>Example</a> \u0418\u041d\u041d: 1000000002')+cell('defendants','<a>Example</a> \u0418\u041d\u041d: 2000000001','<a>Another</a><a>tooltip</a>','Plain Entity'))
    role1,role2=kad._PARTY_ROLES['plaintiffs'],kad._PARTY_ROLES['defendants']
    assert c.parties==[(role1,'Example','1000000001'),(role1,'Example','1000000002'),(role2,'Example','2000000001'),(role2,'Another',''),(role2,'Plain Entity','')]

def db_case():
    db=Database(':memory:')
    cid=db.save_case(dict(number='\u041040-123/2026',category='\u0410\u0440\u0431\u0438\u0442\u0440\u0430\u0436\u043d\u043e\u0435 \u0434\u0435\u043b\u043e',court_id=db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()[0],url=URL,state='',monitored=1))
    return db,cid

def test_missing_partial_shrunken_and_stale_keep_confirmed_parties():
    db,cid=db_case()
    try:
        initial=card(cell('plaintiffs','<a>Alpha</a> \u0418\u041d\u041d: 1000000001')+cell('defendants','<a>Beta</a> \u0418\u041d\u041d: 2000000001'))
        arb._apply_events(db,db.case(cid),initial,True)
        known=db.case(cid)
        for incomplete in [card(cell('plaintiffs','<a>Alpha</a>'),False),card(cell('plaintiffs','<a>Alpha</a>')),card('')]:
            arb._apply_events(db,db.case(cid),incomplete,False)
            assert db.case(cid)['parties']==known['parties']
            assert db.case(cid)['site_snapshot']==known['site_snapshot']
        arb._apply_events(db,db.case(cid),card(cell('plaintiffs','<a>Alpha</a>')+cell('defendants','<a>Beta</a>')),False)
        assert json.loads(db.case(cid)['site_snapshot'])['arb_parties'][0][2]=='1000000001'
        assert db.case(cid)['parties']==known['parties']
        db.update_case_fields(cid,parties='manual edit')
        arb._apply_events(db,known,initial,False)
        assert db.case(cid)['parties']=='manual edit'
    finally: db.conn.close()

def test_no_auto_inn_watch():
    db,cid=db_case()
    try:
        c=card(cell('defendants','<a>Beta</a> \u0418\u041d\u041d: 2000000001'))
        arb.apply_arb_card(db,db.case(cid),c,None,acts_with_analysis=[],appt_list=[])
        assert arb.respondent_inns(db)=={}
        assert json.loads(db.case(cid)['site_snapshot'])['arb_parties'][0][2]=='2000000001'
    finally:db.conn.close()


def test_ambiguous_inn_and_unknown_duplicate_no_guess():
    c=card(cell('plaintiffs','<a>Same</a>','<a>Same</a>','<a>Conflicting</a> \u0418\u041d\u041d: 1000000001 \u0418\u041d\u041d: 1000000002','<a href="/1000000001">Opaque</a>'))
    role=kad._PARTY_ROLES['plaintiffs']
    assert c.parties==[(role,'Same',''),(role,'Same',''),(role,'Conflicting',''),(role,'Opaque','')]

def test_preserve_conflict_local_edit_and_unrelated_snapshot():
    db,cid=db_case()
    try:
        db.update_case_fields(cid,site_snapshot='{"unrelated":{"safe":1}}')
        one=card(cell('plaintiffs','<a>Alpha</a> \u0418\u041d\u041d: 1000000001'))
        arb._apply_events(db,db.case(cid),one,True)
        known=db.case(cid)
        assert json.loads(known['site_snapshot'])['unrelated']=={'safe':1}
        conflict=card(cell('plaintiffs','<a>Alpha</a> \u0418\u041d\u041d: 2000000001'))
        arb._apply_events(db,known,conflict,False)
        assert db.case(cid)['site_snapshot']==known['site_snapshot']
        expanded=card(cell('plaintiffs','<a>Alpha</a> \u0418\u041d\u041d: 1000000001')+cell('defendants','<a>Beta</a>'))
        arb._apply_events(db,db.case(cid),expanded,False)
        assert 'Beta' in db.case(cid)['parties']
        db.update_case_fields(cid,parties='manual edit')
        arb._apply_events(db,db.case(cid),expanded,False)
        assert db.case(cid)['parties']=='manual edit'
    finally:db.conn.close()
