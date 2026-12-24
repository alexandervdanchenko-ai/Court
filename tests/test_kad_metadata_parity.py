import json
from pathlib import Path
from courtmon import kad, arb
from courtmon.db import Database

DATA=Path(__file__).parent/'data'/'kad'
URL='https://kad.arbitr.ru/Card/11111111-2222-3333-4444-555555555555'
def test_saved_public_header_fixtures():
    bank=kad.parse_card((DATA/'card_a40_366112_2025.html').read_text(encoding='utf-8'),URL)
    assert bank.stage=='\u043f\u0435\u0440\u0432\u0430\u044f \u0438\u043d\u0441\u0442\u0430\u043d\u0446\u0438\u044f'
    assert bank.category=='\u043e \u043d\u0435\u0441\u043e\u0441\u0442\u043e\u044f\u0442\u0435\u043b\u044c\u043d\u043e\u0441\u0442\u0438 (\u0431\u0430\u043d\u043a\u0440\u043e\u0442\u0441\u0442\u0432\u0435) \u043e\u0440\u0433\u0430\u043d\u0438\u0437\u0430\u0446\u0438\u0439 \u0438 \u0433\u0440\u0430\u0436\u0434\u0430\u043d'
    assert bank.entry_date=='30 \u0434\u0435\u043a\u0430\u0431\u0440\u044f 2025' and bank.age
    assert bank.numbers==['\u041040-366112/2025']
    appeal=kad.parse_card((DATA/'card_a40_77343_2025.html').read_text(encoding='utf-8'),URL)
    assert appeal.stage=='\u0430\u043f\u0435\u043b\u043b\u044f\u0446\u0438\u043e\u043d\u043d\u0430\u044f \u0438\u043d\u0441\u0442\u0430\u043d\u0446\u0438\u044f'
    assert appeal.numbers==['09\u0410\u041f-55736/2026','\u041040-77343/2025']
    assert appeal.number=='\u041040-77343/2025'
    assert appeal.entry_date=='01 \u0430\u043f\u0440\u0435\u043b\u044f 2025' and appeal.category and appeal.age

def test_saved_public_agenda_and_no_pdf_subject_preservation():
    c=kad.parse_card((DATA/'card_a40_366112_2025_expanded.html').read_text(encoding='utf-8'),
                     'https://kad.arbitr.ru/Card/7c689983-b9ae-45ef-9692-553d13396cc4')
    h=next(h for h in c.calendar if h.date=='17.11.2026')
    assert len(h.questions)==2 and any(q['has_pdf'] for q in h.questions)
    assert '\u041e \u043f\u0440\u0438\u043d\u044f\u0442\u0438\u0438 \u0437\u0430\u044f\u0432\u043b\u0435\u043d\u0438\u044f' in h.subject
    before=h.subject
    kad.match_calendar_to_acts(c.calendar,[])
    assert h.subject==before

def make_header(extra='',complete=True):
    html='<div class="b-case-header"><span class="js-case-header-case_num">\u041040-123/2026</span>'+extra+'</div>'
    if complete:
        html+='<!-- cm-kad-chrono-complete --><div id="cm-chrono-all"><div class="b-chrono-item"></div></div>'
    return kad.parse_card(html,URL)

DESC='<div class="b-case-header-desc">\u0420\u0430\u0441\u0441\u043c\u0430\u0442\u0440\u0438\u0432\u0430\u0435\u0442\u0441\u044f \u0432 \u043f\u0435\u0440\u0432\u043e\u0439 \u0438\u043d\u0441\u0442\u0430\u043d\u0446\u0438\u0438</div><h2 id="case-category">Test category</h2><li class="case-date">01 \u0430\u043f\u0440\u0435\u043b\u044f 2026</li><li class="case-dur">1 \u0433\u043e\u0434</li>'

def test_metadata_no_guess_and_stale_partial_are_not_destructive():
    db=Database(':memory:')
    try:
        cid=db.save_case(dict(number='\u041040-123/2026',court_id=db.conn.execute('SELECT id FROM courts LIMIT 1').fetchone()[0],url=URL,monitored=1,category='synthetic'))
        db.update_case_fields(cid,site_snapshot='{"arb_parties":[["role","person","1000000001"]]}')
        c=make_header(DESC)
        arb._apply_events(db,db.case(cid),c,True)
        known=db.case(cid)
        obj=json.loads(known['site_snapshot'])
        assert obj['arb_header']['category']=='Test category'
        assert obj['arb_parties']==[['role','person','1000000001']]
        missing=make_header('<p>Random 01 \u0430\u043f\u0440\u0435\u043b\u044f 2026</p>',False)
        assert not missing.category and not missing.entry_date and not missing.stage and not missing.age
        arb._apply_events(db,db.case(cid),missing,False)
        arb._apply_events(db,db.case(cid),make_header(DESC.replace('Test category','False'),False),False)
        assert db.case(cid)['site_snapshot']==known['site_snapshot']
        db.update_case_fields(cid,site_snapshot='{"other":1}')
        arb._apply_events(db,known,c,False)
        assert db.case(cid)['site_snapshot']=='{"other":1}'
    finally: db.conn.close()


def test_chain_four_instances_and_separate_identical_titled_documents():
    stages=["\u041f\u0435\u0440\u0432\u0430\u044f \u0438\u043d\u0441\u0442\u0430\u043d\u0446\u0438\u044f","\u0410\u043f\u0435\u043b\u043b\u044f\u0446\u0438\u044f","\u041a\u0430\u0441\u0441\u0430\u0446\u0438\u044f","\u0412\u0435\u0440\u0445\u043e\u0432\u043d\u044b\u0439 \u0421\u0443\u0434"]
    headers=''.join(f'<div class="b-chrono-item-header" data-id="i{i}"><div class="b-case-instance"><div class="l-col"><strong>{stages[i-1]}</strong></div><div class="instantion-name">Court{i}</div></div></div>' for i in range(1,5))
    def row(i,doc):
        canonical=f"aaaaaaaa-aaaa-aaaa-aaaa-{int(doc[3:]):012d}"
        return f'<div class="b-chrono-item" data-instance_id="i{i}" data-date="10.10.2026" data-id="{doc}"><div class="case-type">Order</div><div class="b-case-result-text">Identical title</div><a class="js-case-result-text--doc_link" href="https://kad.arbitr.ru/Document/Pdf/{kad.card_id_from_url(URL)}/{canonical}/act.pdf">PDF</a></div>'
    rows=''.join(row(i,f'doc{i}') for i in range(1,5))+row(4,'doc5')+row(4,'doc5')
    html='<div class="b-case-header"><span class="js-case-header-case_num">\u041040-123/2026</span></div>'+headers+'<!-- cm-kad-chrono-complete --><div id="cm-chrono-all">'+rows+'</div>'
    c=kad.parse_card(html,URL)
    assert not c.partial
    assert {r['id'] for r in c.instances}=={'i1','i2','i3','i4'}
    assert len(c.events)==5 and len(c.acts)==5
    assert {a.ext_id for a in c.acts} == {f'aaaaaaaa-aaaa-aaaa-aaaa-{i:012d}' for i in range(1,6)}
    assert {e.ext_id for e in c.events if e.instance_id=='i4'}=={'doc4','doc5'}

def test_unknown_clock_or_conflicting_production_not_attributed():
    from courtmon import kad_metadata
    c=kad.ArbCard()
    c.instances=[{"id":"one","label":"instance"},{"id":"two","label":"instance"}]
    h=kad.ArbHearing(date="10.10.2026",time="10:00",instance="instance")
    unknown=kad.ArbHearing(date=h.date,time="",instance="instance")
    c.calendar=[h,unknown]
    c.events=[kad.ArbEvent(instance_id="one",instance="instance",hearing_date=h.date,hearing_time=h.time,text="Specific question",ext_id="doc",url=URL)]
    kad_metadata.attach_hearing_questions(c,kad.hearing_time)
    assert not h.questions and not h.subject and not unknown.questions
    c.instances.pop()
    kad_metadata.attach_hearing_questions(c,kad.hearing_time)
    assert h.questions and h.subject=="Specific question" and not unknown.questions
