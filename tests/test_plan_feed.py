"""План к заседанию, правила сводки и календарь по ссылке-подписке."""
import json

from courtmon import calendar_sync as CAL
from courtmon import casebrief as CB
from courtmon import mcp_server as M
from courtmon import plan as PL
from courtmon.db import Database
from courtmon.monitor import case_folder


def _db(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    db = Database(tmp_path / "court_monitor.db")
    court = db.conn.execute("SELECT id FROM courts WHERE name LIKE 'Люберецкий%' LIMIT 1").fetchone()["id"]
    a = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-100/2026", "client": "Сидоров О.П.",
                      "court_id": court, "next_hearing": "2099-01-10 11:00", "monitored": 0,
                      "parties": "Истец: Сидоров Олег Павлович; Ответчик: ООО «Ромашка»", "url": "https://example/case"})
    db.conn.commit()
    return db, a


def _tool(name):
    return next(t for t in M.TOOLS if t[0] == name)[3]


def test_plan_replace_keeps_done_and_manual(tmp_path, monkeypatch):
    db, a = _db(tmp_path, monkeypatch)
    PL.add(db, a, "Уточнить у доверителя график работы", "Иное", "10.01.2099 11:00")
    ids = PL.set_plan(db, a, "10.01.2099 11:00", [{"kind": "Ходатайство", "text": "Ходатайство об истребовании табелей"},
                                                  {"kind": "допрос", "text": "Вопросы свидетелю Петрову"}])
    PL.set_done(db, ids[0])
    PL.set_plan(db, a, "10.01.2099 11:00", [{"kind": "Возражения", "text": "Возражения на отзыв", "due": "05.01.2099"}])
    rows = PL.items(db, a)
    texts = {r["text"]: r for r in rows}
    assert set(texts) == {"Уточнить у доверителя график работы", "Ходатайство об истребовании табелей", "Возражения на отзыв"}
    assert texts["Возражения на отзыв"]["kind"] == "Возражения / пояснения" and texts["Возражения на отзыв"]["due"] == "2099-01-05"
    assert PL.open_counts(db)[a] == 2
    up = PL.upcoming(db, days=365 * 80)
    assert up and up[0][0]["id"] == a and len(up[0][1]) == 2


def test_plan_mcp_tools(tmp_path, monkeypatch):
    db, a = _db(tmp_path, monkeypatch)
    r = _tool("set_hearing_plan")(db, {"case_id": a, "items": [{"kind": "Доказательства", "text": "Раскрыть переписку после отзыва"}]})
    assert r["added"] == 1 and r["hearing"] == "10.01.2099 11:00"
    iid = r["items"][0]["item_id"]
    assert _tool("plan_item")(db, {"item_id": iid, "done": True})["done"] is True
    assert _tool("hearing_plan")(db, {"case_id": a})["items"][0]["done"] is True
    assert _tool("get_case")(db, {"case_id": a})["hearing_plan"][0]["text"] == "Раскрыть переписку после отзыва"
    assert _tool("plan_item")(db, {"item_id": iid, "delete": True}) == {"deleted": iid}


def test_brief_status_guide_and_transcripts(tmp_path, monkeypatch):
    db, a = _db(tmp_path, monkeypatch)
    f = case_folder(db.case(a))
    (f / "иск.txt").write_text("Иск", encoding="utf-8")
    (f / "Расшифровка аудиозаписи 01.10.txt").write_text("Судья: ...", encoding="utf-8")
    st = _tool("brief_status")(db, {"case_id": a})
    assert st["to_analyze"][0]["file"].startswith("Расшифровка") and st["to_analyze"][0]["transcript"] is True
    assert "327.1" in st["guide"] and "поэтапно" in st["guide"] and "set_hearing_plan" in st["note"]
    assert st["next_hearing"] == "10.01.2099 11:00"


def test_bot_plan(tmp_path, monkeypatch):
    from courtmon import bot_briefs as BB
    from courtmon.bot_views import case_buttons, summary_text
    db, a = _db(tmp_path, monkeypatch)
    PL.set_plan(db, a, "10.01.2099 11:00", [{"kind": "Ходатайство", "text": "Ходатайство о допросе свидетеля"}])
    t = BB.plan_text(db, db.case(a))
    assert "Ходатайство о допросе свидетеля" in t and "10.01.2099 11:00" in t
    assert BB.plan_buttons(db, db.case(a))[0][0]["callback_data"].startswith("pd:")
    assert any(b.get("callback_data") == f"pl:{a}" for row in case_buttons(db.case(a)) for b in row)
    assert "Подготовка к заседаниям" not in summary_text(db, with_plan=False)


class _Resp:
    def __init__(self, code, data):
        self.status_code, self._d, self.text = code, data, json.dumps(data)

    def json(self):
        return self._d


class _Sess:
    def __init__(self):
        self.calls, self.content = [], None

    def request(self, method, url, **kw):
        self.calls.append((method, url))
        if method in ("POST", "PATCH"):
            self.content = kw["json"]["files"][CAL.FEED_FILE]["content"]
            if method == "POST":
                assert kw["json"]["public"] is False
            return _Resp(201 if method == "POST" else 200, {"id": "abc123", "owner": {"login": "user"}, "public": False})
        return _Resp(204, {})


def test_calendar_feed(tmp_path, monkeypatch):
    db, a = _db(tmp_path, monkeypatch)
    db.set_setting("cal_feed_token", "t")
    s = _Sess()
    url, changed = CAL.publish_feed(db, s)
    assert changed and url == "https://gist.githubusercontent.com/user/abc123/raw/court-calendar.ics"
    assert CAL.webcal_url(db).startswith("webcal://gist.githubusercontent.com/")
    assert "REFRESH-INTERVAL" in s.content and "2-100/2026" in s.content
    assert "Сидоров" not in s.content                                    # по умолчанию без ФИО доверителя
    assert "Заседание: 2-100/2026" in s.content and "Ромашка" not in s.content
    assert CAL.publish_feed(db, s) == (url, False) and len(s.calls) == 1   # без изменений — не отправляется
    db.set_setting("cal_feed_full", "1"); db.set_setting("cal_feed_digest", "")
    CAL.publish_feed(db, s)
    assert s.calls[-1][0] == "PATCH" and "Сидоров" not in s.content.replace("\r\n ", "")
    db.update_case_fields(a, url="https://kad.arbitr.ru/Card/aaaa1111-2222-3333-4444-555566667777",
                          site_snapshot=json.dumps({"parties": [["Истец", "Сидоров"], ["Ответчик", "ООО «Ромашка»"]]}))
    db.set_setting(CAL.public_party_setting(), "1")
    CAL.publish_feed(db, s)
    assert "Ромашка" in s.content.replace("\r\n ", "") and "Сидоров" not in s.content.replace("\r\n ", "")
    CAL.rotate_feed(db, s)
    assert [c[0] for c in s.calls[-2:]] == ["DELETE", "POST"]


def test_feed_titles_for_appeal_and_cassation(tmp_path):
    """В публичной подписке сохраняется стадия и номер без ручного ответчика."""
    from courtmon import calendar_sync as CAL
    from courtmon.db import Database
    db = Database(tmp_path / "t.db")
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    for num, inst in (("33-100/2026", "Апелляция"), ("8Г-200/2026", "Кассация"), ("2-300/2026", "Первая инстанция"),
                      ("5-КГ26-1", "Верховный Суд РФ")):
        db.conn.execute("INSERT INTO cases(category, court_id, number, instance, opponent, next_hearing, monitored) "
                        "VALUES ('Гражданское', ?, ?, ?, 'ООО «Ромашка»', '2099-01-10 10:00', 1)", (court, num, inst))
    db.conn.commit()
    for minimal in (True, False):
        titles = sorted(e["summary"] for e in CAL.feed_events(db, minimal=minimal) if e["uid"].startswith("hearing-"))
        assert "Апелляция: 33-100/2026" in titles
        assert "Кассация: 8Г-200/2026" in titles
        assert "Заседание: 2-300/2026" in titles
        assert "ВС РФ: 5-КГ26-1" in titles


def test_short_org():
    from courtmon.display import defendant, short_name, short_org
    assert short_org("ООО «Ромашка»") == "Ромашка"
    assert short_org("Общество с ограниченной ответственностью «ИНЖСИСТЕМС»") == "ИНЖСИСТЕМС"
    assert short_org("ПАО Сбербанк, АО «Лютик»") == "Сбербанк, Лютик"
    assert short_org("ГБУ «Жилищник»") == "ГБУ «Жилищник»"           # учреждения и органы — без изменений
    assert short_org("ИП Петров П.П.") == "ИП Петров П.П." and short_org("ООО") == "ООО"
    assert short_org("Иванова Ольга") == "Иванова Ольга"
    assert defendant("ИСТЕЦ: Иванов Иван Иванович; ОТВЕТЧИК: ООО «Ромашка»") == "Ромашка"
    assert short_name("ООО «Ромашка»") == "Ромашка"


def test_feed_title_talk(tmp_path):
    """Подготовка дела (беседа, собеседование) — без ручного ответчика в публичной подписке."""
    from courtmon import calendar_sync as CAL
    from courtmon.db import Database
    db = Database(tmp_path / "t.db")
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    ids = []
    for num, ev in (("2-400/2026", "Подготовка дела (собеседование)"), ("02-500/2026", "Беседа"),
                    ("2-600/2026", "Судебное заседание")):
        cid = db.conn.execute("INSERT INTO cases(category, court_id, number, instance, opponent, next_hearing, monitored) "
                              "VALUES ('Гражданское', ?, ?, 'Первая инстанция', 'ООО «Ромашка»', '2099-01-10 10:00', 1)",
                              (court, num)).lastrowid
        db.conn.execute("INSERT INTO events(case_id, event_date, event_time, name) VALUES (?, '10.01.2099', '10:00', ?)",
                        (cid, ev))
        ids.append(cid)
    db.conn.commit()
    titles = sorted(e["summary"] for e in CAL.feed_events(db) if e["uid"].startswith("hearing-"))
    assert titles == ["Беседа: 02-500/2026", "Беседа: 2-400/2026", "Заседание: 2-600/2026"]
    assert not CAL.is_talk("Вынесено определение о подготовке дела к судебному разбирательству")
    assert CAL.is_talk("Подготовка к судебному разбирательству (беседа)")


def test_calendar_requires_dedicated_token_and_preserves_old_link(tmp_path, monkeypatch):
    import pytest
    db, _ = _db(tmp_path, monkeypatch)
    db.set_setting("gh_token", "synthetic-update-token")
    db.set_setting("cal_feed_gist", "existing-gist")
    db.set_setting("cal_feed_digest", "existing-digest")
    s = _Sess()
    with pytest.raises(CAL.FeedError):
        CAL.publish_feed(db, s)
    with pytest.raises(CAL.FeedError):
        CAL.rotate_feed(db, s)
    assert not s.calls and db.get_setting("cal_feed_gist") == "existing-gist"
    assert db.get_setting("cal_feed_digest") == "existing-digest"
    db.set_setting("cal_feed_token", "synthetic-update-token")
    with pytest.raises(CAL.FeedError):
        CAL.publish_feed(db, s)
    assert not s.calls
    db.set_setting("cal_feed_token", "synthetic-calendar-token")
    assert CAL.publish_feed(db, s, force=True)[1]
    assert s.calls[-1][0] == "PATCH"


def test_date_only_hearing_calendar_is_not_fake_hour(tmp_path,monkeypatch):
    db,cid=_db(tmp_path,monkeypatch)
    db.update_case_fields(cid,next_hearing="2099-01-10")
    events=[e for e in CAL.collect(db) if e["uid"].startswith("hearing-")]
    assert len(events)==1
    assert "start" not in events[0] and "время не указано" in events[0]["summary"]
    lines=CAL.vevent(events[0])
    assert "DTSTART;VALUE=DATE:20990110" in lines
    assert "DTEND;VALUE=DATE:20990111" in lines
    assert not any(line.startswith("DTSTART:") for line in lines)
    assert not any(line.startswith("URL:") for line in CAL.vevent(dict(events[0],url="https://example/\r\nX-BAD:1")))


def test_commercial_gist_private_fields_and_legacy_optin_not_used(tmp_path,monkeypatch):
    from courtmon import license as LIC
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",True)
    db,cid=_db(tmp_path,monkeypatch)
    db.update_case_fields(cid,opponent="ЧАСТНЫЙ КОММЕНТАРИЙ",client="ЗАКРЫТЫЙ ДОВЕРИТЕЛЬ",
                          url="https://kad.arbitr.ru/Card/aaaa1111-2222-3333-4444-555566667777",
                          site_snapshot=json.dumps({"parties": [["Истец", "Сидоров"], ["Ответчик","ООО «Ромашка»"]]}))
    db.set_setting("cal_feed_full","1")
    events=CAL.feed_events(db)
    text=CAL.calendar_text(events).replace("\r\n ","")
    assert "2-100/2026" in text and "https://kad.arbitr.ru/Card/" in text
    assert "Ромашка" not in text and "Сидоров" not in text and "ЧАСТНЫЙ" not in text and "ЗАКРЫТЫЙ" not in text
    db.set_setting("cal_feed_commercial_parties","1")
    text=CAL.calendar_text(CAL.feed_events(db)).replace("\r\n ","")
    assert "Ромашка" in text and "ЧАСТНЫЙ" not in text and "ЗАКРЫТЫЙ" not in text


def test_commercial_gist_url_rejects_nonpublic_or_credential_urls():
    assert not CAL._public_case_url("https://example.com/case")
    assert not CAL._public_case_url("https://private@kad.arbitr.ru/Card/1")
    assert not CAL._public_case_url("https://kad.arbitr.ru/Card/1?token=secret")
    assert CAL._public_case_url("https://krasnogorsk.mo.sudrf.ru/modules.php?name=sud_delo&case_id=123")


def test_kad_act_date_not_mistaken_for_hearing(tmp_path,monkeypatch):
    db,cid=_db(tmp_path,monkeypatch)
    db.update_case_fields(cid,url="https://kad.arbitr.ru/Card/aaaa1111-2222-3333-4444-555566667777")
    db.conn.execute("INSERT INTO events(case_id,event_date,event_time,name) VALUES (?, '05.01.2099', '', 'Определение: назначение заседания')",(cid,))
    db.conn.commit()
    events=[e for e in CAL.collect(db) if e["uid"].startswith("hearing-")]
    assert len(events)==1 and events[0]["start"].day==10


def test_gist_rotation_requires_confirmed_deletion(tmp_path,monkeypatch):
    db,_=_db(tmp_path,monkeypatch)
    db.set_setting("cal_feed_token","t")
    db.set_setting("cal_feed_gist","abc123")
    db.set_setting("cal_feed_login","user")
    class Denied(_Sess):
        def request(self,method,url,**kw):
            assert method=="DELETE"
            return _Resp(500,{})
    import pytest
    with pytest.raises(CAL.FeedError):
        CAL.rotate_feed(db,Denied())
    assert CAL.feed_url(db).endswith("/abc123/raw/court-calendar.ics")


def test_commercial_gist_refuses_public_existing_before_upload(tmp_path,monkeypatch):
    from courtmon import license as LIC
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",True)
    db,_=_db(tmp_path,monkeypatch)
    db.set_setting("cal_feed_token","t")
    db.set_setting("cal_feed_commercial_enabled","1")
    db.set_setting("cal_feed_commercial_gist","abc123")
    db.set_setting("cal_feed_commercial_login","user")
    class Public(_Sess):
        def request(self,method,url,**kw):
            self.calls.append(method)
            assert method=="GET"
            return _Resp(200,{"id":"abc123","public":True,"owner":{"login":"user"},"files":{CAL.FEED_FILE:{}}})
    import pytest
    sess=Public()
    with pytest.raises(CAL.FeedError):
        CAL.publish_feed(db,sess,force=True)
    assert sess.calls==["GET"]


def test_commercial_gist_rotation_does_not_delete_other_files(tmp_path,monkeypatch):
    from courtmon import license as LIC
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",True)
    db,_=_db(tmp_path,monkeypatch)
    db.set_setting("cal_feed_token","t")
    db.set_setting("cal_feed_commercial_enabled","1")
    db.set_setting("cal_feed_commercial_gist","abc123")
    db.set_setting("cal_feed_commercial_login","user")
    class OtherFiles(_Sess):
        def request(self,method,url,**kw):
            assert method=="GET"
            return _Resp(200,{"id":"abc123","public":False,"owner":{"login":"user"},"files":{CAL.FEED_FILE:{},"private.txt":{}}})
    import pytest
    with pytest.raises(CAL.FeedError):
        CAL.rotate_feed(db,OtherFiles())
    assert db.get_setting("cal_feed_commercial_gist")=="abc123"

def test_commercial_gist_legacy_enable_and_url_not_migrated(tmp_path,monkeypatch):
    from courtmon import license as LIC
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",True)
    db,_=_db(tmp_path,monkeypatch)
    db.set_setting("cal_feed_token","t")
    db.set_setting("cal_feed_enabled","1")
    db.set_setting("cal_feed_gist","abc123")
    db.set_setting("cal_feed_login","user")
    assert not CAL.feed_enabled(db) and not CAL.feed_url(db)
    import pytest
    sess=_Sess()
    with pytest.raises(CAL.FeedError):
        CAL.publish_feed(db,sess,force=True)
    assert not sess.calls
    db.set_setting("cal_feed_commercial_enabled","1")
    url,_=CAL.publish_feed(db,sess,force=True)
    assert sess.calls[0][0]=="POST" and url
    assert db.get_setting("cal_feed_gist")=="abc123"
    assert db.get_setting("cal_feed_commercial_gist")=="abc123"
