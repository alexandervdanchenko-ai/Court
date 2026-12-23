"""KAD public PDF identity/recovery, bounded retry and truthful date-only schedule."""
import io
import json
from datetime import datetime, date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from courtmon import arb, arb_extract as AX, bot, bot_views as BV, cdp, kad, mosgorsud as MG
from courtmon import monitor as M, inbox as IB

CASE="aaaa1111-2222-3333-4444-555566667777"
DOC="bbbb1111-2222-3333-4444-555566667777"
URL=f"https://kad.arbitr.ru/Card/{CASE}"
VIEW=f"https://kad.arbitr.ru/Kad/PdfDocument/{CASE}/{DOC}/a.pdf"
DIRECT=VIEW.replace("/Kad/PdfDocument/","/Document/Pdf/")


def test_kad_parser_uses_document_not_chronology_id_and_rejects_foreign():
    html=f"""
      <div class="js-case-header-case_num">А40-1/2026</div>
      <div class="b-chrono-item" data-id="event-1" data-date="01.01.2026">
        <div class="case-type">Определение</div><div class="b-case-result-text">Документ</div>
        <a class="js-case-result-text--doc_link" href="{VIEW}">акт</a>
      </div>
      <div class="b-case-chrono-ed-item"><a class="b-case-chrono-ed-item-link" href="{DIRECT}">дубликат</a></div>
      <div class="b-case-chrono-ed-item"><a class="b-case-chrono-ed-item-link"
           href="{DIRECT.replace(CASE,"cccc1111-2222-3333-4444-555566667777")}">чужой</a></div>
    """
    card=kad.parse_card(html,URL)
    assert len(card.acts)==1 and card.acts[0].ext_id==DOC
    assert card.acts[0].legacy_ids==["event-1"]


def test_same_document_identity_tag_ignores_changed_title_and_event_id():
    a=kad.ArbAct(ext_id="old",name="Старое название",date="01.01.2026",url=VIEW)
    b=kad.ArbAct(ext_id=DOC,name="Новое название",date="02.01.2026",url=DIRECT)
    d1=kad.act_destination("/fake",a)
    d2=kad.act_destination("/fake",b)
    assert d1!=d2 and kad._destination_tag(d1)==kad._destination_tag(d2)


def test_pdf_must_end_in_eof_and_have_pdf_version():
    path=Path("/fake/a.pdf")
    for data,expected in [(b"%PDF-1.4\n%%EOF\n",True),(b"%PDF-2.0\n%%EOF ",True),
                          (b"%PDF-1.4\n%%EOF\n<html>",False),(b"%PDF-no\n%%EOF",False),
                          (b"%PDF-1.4\ntruncated",False)]:
        with patch.object(Path,"lstat",return_value=SimpleNamespace(st_size=len(data))), \
             patch.object(Path,"is_symlink",return_value=False), patch.object(Path,"is_file",return_value=True), \
             patch.object(Path,"open",return_value=io.BytesIO(data)):
            assert kad._ordinary_pdf(path) is expected


def test_cached_receipt_recovery_checks_all_siblings_before_first_free():
    p=Path("/fake/current [1234567890abcdef1234].pdf")
    old=Path("/fake/old [1234567890abcdef1234] (3).pdf")
    record={"v":1,"destination":"old [1234567890abcdef1234].pdf","size":12,"sha256":"test"}
    with patch.object(Path,"iterdir",return_value=iter([old])), patch.object(Path,"is_file",return_value=True), \
         patch.object(Path,"is_symlink",return_value=False),patch.object(Path,"stat",return_value=SimpleNamespace(st_size=12)), \
         patch.object(Path,"read_text",return_value=json.dumps(record)),patch.object(kad,"_ordinary_pdf",return_value=True), \
         patch.object(kad,"_identity_digest",return_value=record):
        assert kad._cached_act_or_free(p)==(old,old)


def test_publish_reuses_only_byte_identical_existing_pdf_after_interrupted_receipt():
    dest=Path("/fake/current [1234567890abcdef1234].pdf")
    candidate=Path("/fake/old [1234567890abcdef1234] (2).pdf")
    tmp=Path("/fake/.cm-test.part")
    with patch.object(MG,"_set_attrs"),patch.object(MG,"_unlink") as unlink, \
         patch.object(kad,"_related_act_files",return_value=iter([candidate])), \
         patch.object(kad,"_ordinary_pdf",return_value=True), \
         patch.object(Path,"stat",return_value=SimpleNamespace(st_size=14)), \
         patch.object(kad,"_file_sha256",return_value="same"), \
         patch("os.rename") as rename,patch("os.link") as link:
        assert kad._publish_pdf(tmp,dest)==candidate
        unlink.assert_called_once_with(tmp)
        rename.assert_not_called();link.assert_not_called()


def test_pdf_viewer_fallback_has_hard_limit_and_rejects_original():
    html=f'<a href="{VIEW}">self</a>'+"".join(f'<a href="{DIRECT}?i={i}">act</a>' for i in range(10))
    assert kad._pdf_links_in_html(html,VIEW)==[DIRECT+"?i=0",DIRECT+"?i=1"]


def test_browser_failure_before_tab_creation_is_kad_error():
    a=kad.ArbAct(ext_id=DOC,url=VIEW)
    with patch.object(Path,"mkdir"),patch.object(kad,"_cached_act_or_free",return_value=(None,Path("/fake/a.pdf"))), \
         patch.object(cdp,"Chrome",side_effect=cdp.CdpError("lost")), \
         patch("courtmon.gas.profile_dir",return_value="/fake"):
        with pytest.raises(kad.KadError):
            kad.download_act(None,a,"/fake",1)


def _fake_registry():
    db=MagicMock()
    settings={}
    db.get_setting.side_effect=lambda k,default="":settings.get(k,default)
    db.set_setting.side_effect=lambda k,v:settings.__setitem__(k,v)
    db.arb_act_known.return_value=False
    return db,settings


def test_network_act_failure_is_bounded():
    db,settings=_fake_registry()
    c={"id":1,"url":URL}
    act=kad.ArbAct(ext_id=DOC,url=VIEW,name="Определение",text="Текст")
    card=kad.ArbCard(url=URL,acts=[act])
    with patch.object(arb,"_arb_saved_path",return_value=""),patch.object(arb,"_valid_saved",return_value=False), \
         patch.object(IB,"acts_dir",return_value=Path("/fake")), \
         patch.object(kad,"download_act",side_effect=kad.KadError("server unavailable")) as dl, \
         patch.object(arb,"_analysis_for",return_value=AX.ActAnalysis(source="эвристика")):
        for i in range(4):
            out,_,saved,_=arb._analyze_acts(db,c,card,None,1)
            assert len(out)==1 and not saved
        assert dl.call_count==3
        key=M._act_key(1,f"kad:{CASE}:{DOC}")
        settings[key]="3|"+(datetime.now()-timedelta(days=M.ACT_RETRY_DAYS+1)).strftime("%Y-%m-%d %H:%M")
        arb._analyze_acts(db,c,card,None,1)
        assert dl.call_count==4


def test_unique_legacy_id_is_rekeyed_without_losing_saved_path():
    db,settings=_fake_registry()
    c={"id":1,"url":URL}
    known={"old"}
    act=kad.ArbAct(ext_id=DOC,legacy_ids=["old"],url=VIEW)
    db.arb_act_known.side_effect=lambda cid,eid:eid in known
    def execute(sql,params):
        if sql.startswith("UPDATE arb_acts SET ext_id"):
            assert params==(DOC,1,"old",1,DOC)
            known.clear();known.add(DOC)
        return MagicMock()
    db.conn.execute.side_effect=execute
    with patch.object(arb,"_arb_saved_path",return_value="/fake/act.pdf"), \
         patch.object(arb,"_valid_saved",return_value=True), \
         patch.object(kad,"download_act") as dl, patch.object(arb,"_analysis_for",return_value=AX.ActAnalysis()):
        arb._analyze_acts(db,c,kad.ArbCard(acts=[act]),None,1)
    assert known=={DOC}
    dl.assert_not_called()


def test_failed_chronology_has_partial_check_status_not_success():
    tab=MagicMock()
    tab.eval.side_effect=cdp.CdpError("lost")
    html=kad._with_chrono(tab,"<body>base card</body>")
    assert kad.parse_card(html,URL).partial
    db=MagicMock()
    c={"id":1,"url":URL,"number":"А40-1/2026"}
    with patch.object(kad,"fetch_card",return_value=kad.ArbCard(url=URL,partial=True)), \
         patch.object(arb,"apply_arb_card",return_value=["result"]),patch.object(M,"record_check",return_value=[]) as rec:
        assert arb.check_arb_case(SimpleNamespace(browser_port=1),db,c)==["result"]
        rec.assert_called_once_with(db,1,M.CHECK_PARTIAL,"хронология КАД получена не полностью")
    with patch.object(kad,"fetch_card",return_value=kad.ArbCard(url=URL)), \
         patch.object(arb,"apply_arb_card",return_value=[]),patch.object(M,"record_check",return_value=["restored"]) as rec:
        assert arb.check_arb_case(SimpleNamespace(browser_port=1),db,c)==["restored"]
        rec.assert_called_once_with(db,1,M.CHECK_OK,"")


def test_date_only_appointment_not_past_until_end_of_day():
    now=datetime(2026,12,23,20)
    assert not arb._expired_hearing("2026-12-23",now)
    assert arb._expired_hearing("2026-12-22",now)
    assert arb._expired_hearing("2026-12-23 09:00",now)
    assert not arb._expired_hearing("2026-12-24",now)


def test_telegram_date_only_and_not_kad_publication_date():
    db=MagicMock()
    c={"id":1,"url":URL,"next_hearing":"2026-12-23"}
    db.cases.return_value=[c]
    # The KAD chronology event date is not the hearing date.
    db.events.return_value=[{"name":"Судебное заседание","event_date":"22.12.2026","event_time":"","result":""}]
    out=BV.hearings(db,datetime(2026,12,22),datetime(2026,12,24))
    assert len(out)==1 and out[0][0]==date(2026,12,23) and not isinstance(out[0][0],datetime)
    with patch.object(BV,"head",return_value="дело"),patch.object(BV,"defn",return_value="сторона"), \
         patch.object(BV,"venue",return_value="суд"):
        text=BV.hearing_lines(db,out)[0]
    assert "время не указано" in text and "00:00" not in text
    assert BV.hearing_time_label(out[0][0],include_year=True)=="23.12.2026 (время не указано)"


def test_telegram_xlsx_uses_same_unknown_time_label():
    fake=MagicMock()
    c={"number":"А40-1/2026","client":"","court_name":"","judge":"","url":URL}
    hs=[(date(2026,12,23),c,"Судебное заседание","")]*26
    with patch.object(bot,"parse_period",return_value=(datetime(2026,12,23),datetime(2026,12,24))), \
         patch.object(bot,"hearings",return_value=hs),patch.object(bot,"hearing_lines",return_value=[]), \
         patch.object(bot,"xlsx_rows",return_value=b"data") as xlsx:
        bot.Bot.cmd_hearings(fake,1,"сегодня")
    assert xlsx.call_args.args[1][0][0]=="23.12.2026 (время не указано)"

def test_analysis_is_local_even_when_external_ai_configured():
    from courtmon import ai
    db=MagicMock()
    db.conn.execute.return_value.fetchone.return_value=None
    a=kad.ArbAct(ext_id=DOC,text="Рассмотреть вопрос по существу.")
    with patch.object(ai,"settings",return_value={"key":"configured"}), \
         patch.object(ai,"chat",side_effect=AssertionError("unexpected external AI")) as chat:
        result=arb._analysis_for(db,1,a,"")
    assert result.source=="эвристика"
    chat.assert_not_called()

def test_apply_card_clears_only_expired_nearest_hearing():
    db=MagicMock()
    db.events.return_value=[]
    db.arb_subcases.return_value=[]
    db.arb_acts.return_value=[]
    c={"id":1,"url":URL,"next_hearing":"2099-12-31","number":"А40-1/2026","court_id":1,
       "notes":"","state":"В производстве","parties":"","client":""}
    card=kad.ArbCard(url=URL,partial=True)
    with patch.object(arb,"_apply_events",return_value=[]),patch.object(arb,"_collect_respondent_inns"), \
         patch.object(arb,"_client_names",return_value=set()):
        arb.apply_arb_card(db,c,card,None,acts_with_analysis=[],appt_list=[])
        assert all("next_hearing" not in call.kwargs for call in db.update_case_fields.call_args_list)
        db.update_case_fields.reset_mock()
        c["next_hearing"]="2000-01-01"
        arb.apply_arb_card(db,c,card,None,acts_with_analysis=[],appt_list=[])
        assert any(call.kwargs.get("next_hearing") == "" for call in db.update_case_fields.call_args_list)
