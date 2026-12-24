from courtmon.db import Database
from courtmon import inbox as IB

def test_sorted_act_updates_both_registries_and_preserves_others(tmp_path,monkeypatch):
    home=tmp_path/'home';home.mkdir()
    monkeypatch.setenv('COURTMON_HOME',str(home))
    db=Database(home/'court_monitor.db')
    try:
        court=db.conn.execute('SELECT id FROM courts LIMIT 1').fetchone()[0]
        cid=db.save_case(dict(number='\u041040-123/2026',category='\u0410\u0440\u0431\u0438\u0442\u0440\u0430\u0436\u043d\u043e\u0435 \u0434\u0435\u043b\u043e',court_id=court,monitored=1))
        case=tmp_path/'SyntheticCase'
        inbox=case/IB.inbox_name();inbox.mkdir(parents=True)
        act=inbox/'2026-10-09 \u0420\u0435\u0448\u0435\u043d\u0438\u0435 \u043e\u0442 06.04.2026.pdf'
        act.write_bytes(b'%PDF-1.4\nsynthetic document\n%%EOF')
        unrelated=case/'unrelated.pdf';unrelated.write_bytes(b'%PDF-1.4\nother\n%%EOF')
        db.update_case_fields(cid,folder=str(case))
        db.add_act(cid,'Synthetic PDF','https://invalid.example/1',str(act))
        db.add_arb_act(cid,'synthetic-1',name='Synthetic PDF',saved_path=str(act),act_date='09.10.2026')
        db.add_arb_act(cid,'synthetic-2',name='Other',saved_path=str(unrelated))
        before=tuple(db.arb_acts(cid)[0])
        assert IB.sort_folder(case,db,dry_run=True)['moves']
        assert tuple(db.arb_acts(cid)[0])==before and act.exists()
        result=IB.sort_folder(case,db)
        assert result['moved']==1 and not act.exists()
        new=db.acts(cid)[0]['saved_path']
        assert new!=str(act)
        rows=db.arb_acts(cid)
        assert rows[0]['saved_path']==new
        from pathlib import Path
        assert Path(new).read_bytes()==b'%PDF-1.4\nsynthetic document\n%%EOF'
        assert rows[0]['ext_id']=='synthetic-1' and rows[0]['act_date']=='09.10.2026'
        assert rows[1]['saved_path']==str(unrelated)
        assert IB.sort_folder(case,db)['moved']==0
    finally:
        db.conn.close()
