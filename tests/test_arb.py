"""Мониторинг арбитражных дел (courtmon/kad, courtmon/arb): адреса КАД, сопоставление заседаний с
определениями, сборка обособленных споров, сохранение в базу, сторож по ИНН ответчиков. Живой сайт
kad.arbitr.ru не требуется - разметка не разбирается, проверяется логика."""
import pytest

from courtmon import arb, arb_extract as AX, kad
from courtmon import monitor as M


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from courtmon import paths
    from courtmon.db import Database
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    monkeypatch.setattr(paths, "cases_root", lambda: tmp_path / "Дела")
    return Database(tmp_path / "t.db")


# ---------- адреса и номер ----------
def test_normalize_number():
    assert kad.normalize_number("A40-366112/2025") == "А40-366112/2025"
    assert kad.normalize_number("А 40 - 366112 / 2025") == "А40-366112/2025"
    assert kad.court_code("А40-366112/2025") == "А40"
    assert kad.court_name("А40-366112/2025") == "Арбитражный суд города Москвы"


def test_card_url_helpers():
    u = "https://kad.arbitr.ru/Card/1234abcd-56ef-7890-abcd-1234567890ab"
    assert kad.is_kad_url(u) and kad.is_card_url(u)
    assert kad.card_id_from_url(u) == "1234abcd-56ef-7890-abcd-1234567890ab"
    assert not kad.is_card_url("https://kad.arbitr.ru/")


def test_looks_bankruptcy():
    assert kad.looks_bankruptcy("А40-1/2025", "о несостоятельности (банкротстве)")
    assert not kad.looks_bankruptcy("А40-2/2025", "о взыскании задолженности")


# ---------- сопоставление заседаний с определениями ----------
def _analysis(subtype, appl, date, time="", place="", subject="предмет"):
    a = AX.ActAnalysis(subject=subject, subtype=subtype, applicant=appl)
    a.appointment = AX.Appointment(date=date, time=time, place=place, kind="назначено")
    return a


def test_match_calendar_to_acts_by_date_time():
    cal = [kad.ArbHearing(date="15.01.2026", time="10:30", place="зал 905"),
           kad.ArbHearing(date="20.02.2026", time="11:00")]
    acts = [("a1", AX.Appointment(date="15.01.2026", time="10:30", place="зал 905"),
             _analysis("включение в реестр", "ООО Ромашка", "15.01.2026", "10:30", "зал 905", "включение в реестр")),
            ("a2", AX.Appointment(date="01.01.2000"), _analysis("иной", "", "01.01.2000"))]
    kad.match_calendar_to_acts(cal, acts)
    assert cal[0].act_ext_id == "a1" and cal[0].subject == "включение в реестр"
    assert cal[1].subject == "предмет не установлен" and cal[1].act_ext_id == ""


def test_match_prefers_closest_time():
    cal = [kad.ArbHearing(date="15.01.2026", time="14:00")]
    acts = [("morning", AX.Appointment(date="15.01.2026", time="10:00"), _analysis("иной", "", "15.01.2026", "10:00")),
            ("exact", AX.Appointment(date="15.01.2026", time="14:00"), _analysis("оспаривание сделки", "", "15.01.2026", "14:00"))]
    kad.match_calendar_to_acts(cal, acts)
    assert cal[0].act_ext_id == "exact"


# ---------- сборка обособленных споров ----------
def test_group_isc_single_chain():
    acts = [(kad.ArbAct(ext_id="1"), _analysis("", "", "01.01.2026")),
            (kad.ArbAct(ext_id="2"), _analysis("", "", "02.02.2026"))]
    groups = kad.group_acts_into_subcases(acts)
    assert len(groups) == 1 and "основное" in groups


def test_group_bankruptcy_many_chains():
    acts = [
        (kad.ArbAct(ext_id="1"), _analysis("включение в реестр", "ООО Ромашка", "01.01.2026")),
        (kad.ArbAct(ext_id="2"), _analysis("включение в реестр", "ООО Ромашка", "01.02.2026")),  # та же цепочка
        (kad.ArbAct(ext_id="3"), _analysis("включение в реестр", "ПАО Банк", "01.01.2026")),
        (kad.ArbAct(ext_id="4"), _analysis("оспаривание сделки", "конкурсный управляющий", "01.01.2026")),
        (kad.ArbAct(ext_id="5"), _analysis("отчёт АУ", "", "01.03.2026")),
    ]
    groups = kad.group_acts_into_subcases(acts)
    assert len(groups) == 4
    reestr = kad.subcase_key(_analysis("включение в реестр", "ООО Ромашка", ""))
    assert len(groups[reestr]["acts"]) == 2


# ---------- применение карточки к базе ----------
def _case(db, **kw):
    data = {"category": "Арбитражное дело", "court_id": None, "number": "А40-366112/2025",
            "url": "https://kad.arbitr.ru/Card/aaaa1111-2222-3333-4444-555566667777",
            "client": "ООО Ромашка", "monitored": 1}
    data.update(kw)
    cid = db.save_case(data)
    return db.case(cid)


def test_apply_arb_card_creates_subcases_and_hearings(db):
    c = _case(db)
    from courtmon import case_parties as P
    P.save(db, c["id"], {"role": "Кредитор (заявитель)", "kind": "org", "org_name": "ООО Ромашка", "is_client": 1})
    card = kad.ArbCard(url=c["url"], number="А40-366112/2025", is_bankruptcy=True,
                       court="Арбитражный суд города Москвы")
    a1 = _analysis("включение в реестр", "ООО Ромашка", "31.12.2027", "10:30", "зал 905", "включение ООО Ромашка")
    a2 = _analysis("оспаривание сделки", "конкурсный управляющий", "31.12.2027", "14:00", "зал 3", "оспаривание сделки")
    card.calendar = [kad.ArbHearing(date="31.12.2027", time="10:30", place="зал 905"),
                     kad.ArbHearing(date="31.12.2027", time="14:00", place="зал 3"),
                     kad.ArbHearing(date="31.12.2027", time="16:00")]  # без определения
    acts = [(kad.ArbAct(ext_id="x1"), a1), (kad.ArbAct(ext_id="x2"), a2)]
    appts = [("x1", a1.appointment, a1), ("x2", a2.appointment, a2)]
    out = arb.apply_arb_card(db, c, card, session=None, acts_with_analysis=acts, appt_list=appts)
    subs = db.arb_subcases(c["id"])
    assert len(subs) == 2
    # спор с участием доверителя (ООО Ромашка) выделен, остальные тоже сохранены (не отфильтрованы)
    client = [s for s in subs if s["is_client"]]
    assert len(client) == 1 and "Ромашка" in client[0]["title"]
    # заседание без определения помечено «предмет не установлен»
    assert card.calendar[2].subject == "предмет не установлен"
    # ближайшее заседание записано в дело
    assert db.case(c["id"])["next_hearing"].startswith("2027-12-31")
    assert any("загружены из КАД" in line for line in out)


def test_apply_arb_card_registers_acts_and_dedup(db):
    c = _case(db)
    card = kad.ArbCard(url=c["url"], number="А40-1/2025")
    a1 = _analysis("включение в реестр", "ООО Ромашка", "")
    acts = [(kad.ArbAct(ext_id="doc1", name="Определение", date="01.01.2026"), a1)]
    arb.apply_arb_card(db, c, card, session=None, acts_with_analysis=acts, appt_list=[])
    assert db.arb_act_known(c["id"], "doc1")
    assert len(db.arb_acts(c["id"])) == 1
    # повторное применение не задваивает акт
    arb.apply_arb_card(db, c, card, session=None, acts_with_analysis=acts, appt_list=[])
    assert len(db.arb_acts(c["id"])) == 1


# ---------- сторож по ответчикам ----------
def test_respondent_watch_collects_inn_and_reports(db):
    c = _case(db)
    card = kad.ArbCard(url=c["url"], number="А40-1/2025",
                       parties=[("Истец", "ООО Ромашка", "7700000001"),
                                ("Ответчик", "ООО Должник", "7700000002")])
    arb.apply_arb_card(db, c, card, session=None, acts_with_analysis=[], appt_list=[])
    inns = arb.respondent_inns(db)
    assert inns == {"7700000002": "ООО Должник"}  # ИНН собран только по ответчику

    def fake_search(inn, session, port):
        if inn == "7700000002":
            return [{"number": "А40-999/2026", "url": "https://kad.arbitr.ru/Card/zzz",
                     "published": "10.10.2026", "is_bankruptcy": True, "name": "ООО Должник"}]
        return []

    out = arb.run_respondent_watch(session=None, db=db, search_fn=fake_search)
    assert any("банкротстве А40-999/2026" in line for line in out)
    # повторный прогон не дублирует пометку
    out2 = arb.run_respondent_watch(session=None, db=db, search_fn=fake_search)
    assert not out2
    assert len(db.arb_watch_all()) == 1


def test_watch_due(db):
    assert arb.watch_due(db)  # ни разу не запускался
    arb.run_respondent_watch(session=None, db=db, search_fn=lambda *a: [])
    assert not arb.watch_due(db)


# ---------- диспетчеризация в check_case ----------
def test_check_case_routes_kad(db, monkeypatch):
    c = _case(db)
    called = {}

    def fake_check(session, db_, cc):
        called["hit"] = cc["id"]
        return ["ok"]

    monkeypatch.setattr(arb, "check_arb_case", fake_check)

    class S:
        browser_port = None
    res = M.check_case(S(), db, db.case(c["id"]))
    assert called.get("hit") == c["id"] and res == ["ok"]


def test_background_act_analysis_is_local_even_if_ai_configured(db, monkeypatch):
    from courtmon import ai
    c = _case(db)
    card = kad.ArbCard(url=c["url"], acts=[kad.ArbAct(ext_id="local1", text="Рассмотреть вопрос по существу.")])
    monkeypatch.setattr(ai, "settings", lambda _db: {"key": "test-key", "web": True})
    def no_cloud(*args, **kwargs):
        pytest.fail("фоновый разбор не должен обращаться к внешнему ИИ")
    monkeypatch.setattr(ai, "chat", no_cloud)
    out, _, _, _ = arb._analyze_acts(db, c, card, session=None, port=None)
    assert len(out) == 1 and out[0][1].source == "эвристика"


def test_apply_card_invalid_hearing_time_preserves_date(db):
    c = _case(db)
    card = kad.ArbCard(url=c["url"], calendar=[kad.ArbHearing(date="31.12.2099", time="25:61")])
    arb.apply_arb_card(db, c, card, session=None, acts_with_analysis=[], appt_list=[])
    assert db.case(c["id"])["next_hearing"] == "2099-12-31"


def test_kad_missing_registered_pdf_is_restored_once(db, monkeypatch, tmp_path):
    from pathlib import Path
    c = _case(db)
    old = tmp_path / "old.pdf"
    db.add_arb_act(c["id"], "lost", name="Определение", saved_path=str(old))
    card = kad.ArbCard(url=c["url"], acts=[kad.ArbAct(ext_id="lost", name="Определение", date="23.12.2026", url="https://kad.arbitr.ru/Document/Pdf/aaaa1111-2222-3333-4444-555566667777/y/a.pdf")])
    calls = []
    def download(session, act, folder, port):
        calls.append(act.ext_id)
        path = kad.act_destination(folder, act)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"%PDF-1.4\n%%EOF")
        return path
    monkeypatch.setattr(kad, "download_act", download)
    first = arb.apply_arb_card(db, c, card, session=None)
    second = arb.apply_arb_card(db, c, card, session=None)
    assert calls == ["lost"]
    rows = db.arb_acts(c["id"])
    assert len(rows) == 1 and Path(rows[0]["saved_path"]).is_file() and rows[0]["saved_path"] != str(old)
    assert any("восстановлен в папке дела" in x for x in first)
    assert not any("восстановлен" in x for x in second)


def test_kad_failed_download_is_visible_and_not_false_saved(db, monkeypatch, tmp_path):
    c = _case(db)
    db.add_arb_act(c["id"], "prior", name="Прежний акт")
    card = kad.ArbCard(url=c["url"], acts=[kad.ArbAct(ext_id="new", name="Новый акт", url="https://kad.arbitr.ru/Document/Pdf/aaaa1111-2222-3333-4444-555566667777/y/a.pdf")])
    def fail(*args):
        raise OSError("нет доступа к папке")
    monkeypatch.setattr(kad, "download_act", fail)
    first = arb.apply_arb_card(db, c, card, session=None)
    second = arb.apply_arb_card(db, c, card, session=None)
    assert any("Не удалось сохранить судебный акт" in x for x in first)
    assert any("PDF пока не сохранён" in x for x in first)
    assert not any("сохранён в папку дела" in x for x in first)
    assert not any("Не удалось сохранить судебный акт" in x for x in second)
    assert db.arb_act_known(c["id"], "new")
    assert next(r for r in db.arb_acts(c["id"]) if r["ext_id"] == "new")["saved_path"] == ""


def test_kad_destination_is_stable_and_distinct_and_recovers_existing_pdf(tmp_path):
    a = kad.ArbAct(ext_id="one", name="Определение", date="23.12.2026", url="https://kad.arbitr.ru/Document/Pdf/c/one/a.pdf")
    b = kad.ArbAct(ext_id="two", name=a.name, date=a.date, url="https://kad.arbitr.ru/Document/Pdf/c/two/a.pdf")
    dest1, dest2 = kad.act_destination(tmp_path, a), kad.act_destination(tmp_path, b)
    assert dest1 != dest2 and dest1 == kad.act_destination(tmp_path, a)
    dest1.write_bytes(b"%PDF-1.4\n%%EOF")
    # A bare PDF is not proof of identity. Receipt is written only after verified download.
    assert kad._cached_act_or_free(dest1)[0] is None
    kad._write_receipt(dest1,dest1)
    assert kad.download_act(None, a, tmp_path, None) == dest1
    dest1.write_bytes(b"%PDF-1.4\naltered\n%%EOF")
    assert kad._cached_act_or_free(dest1)[0] is None
    dest2.write_bytes(b"%PDF-1.4\npartial")
    cached, free = kad._cached_act_or_free(dest2)
    assert cached is None and free != dest2 and dest2.read_bytes() == b"%PDF-1.4\npartial"

def test_kad_cross_case_act_not_downloaded_or_parsed(db,monkeypatch):
    c=_case(db)
    act=kad.ArbAct(ext_id="foreign",name="Чужой акт",
        url="https://kad.arbitr.ru/Document/Pdf/bbbb1111-2222-3333-4444-555566667777/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/a.pdf",
        text="Чужой текст")
    card=kad.ArbCard(url=c["url"],acts=[act])
    monkeypatch.setattr(kad,"download_act",lambda *a: pytest.fail("скачивание чужого акта"))
    monkeypatch.setattr(arb,"_analysis_for",lambda *a: pytest.fail("разбор чужого акта"))
    result,_,saved,changes=arb._analyze_acts(db,c,card,None,None)
    assert not result and not saved
    assert any("не соответствует этому делу" in note for _,note in changes)


def test_kad_local_cache_reuses_then_invalidates_and_rejects_bad_json(db,monkeypatch):
    c=_case(db)
    act=kad.ArbAct(ext_id="cache",text="Первый текст")
    calls=[]
    def analyze(t):
        calls.append(t)
        return AX.ActAnalysis(subject=t)
    monkeypatch.setattr(AX,"analyze_act",analyze)
    assert arb._analysis_for(db,c["id"],act,"").subject=="Первый текст"
    assert arb._analysis_for(db,c["id"],act,"").subject=="Первый текст"
    assert calls==["Первый текст"]
    db.conn.execute("UPDATE arb_analysis_cache SET analysis_json='[]' WHERE case_id=?",(c["id"],))
    db.conn.commit()
    assert arb._analysis_for(db,c["id"],act,"").subject=="Первый текст"
    act.text="Второй текст"
    assert arb._analysis_for(db,c["id"],act,"").subject=="Второй текст"
    assert calls==["Первый текст","Первый текст","Второй текст"]
