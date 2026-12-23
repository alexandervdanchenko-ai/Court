"""Приложение для iPhone: снимок данных, журнал телефона, команды с телефона."""
import json
import time
import uuid

from courtmon import mobile, sync as SY
from courtmon.db import Database


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path / "home"))
    cases = tmp_path / "Дела"; cases.mkdir()
    monkeypatch.setattr(SY, "_cases_root", lambda: cases)
    db = Database(tmp_path / "pc.db")
    db.set_setting("sync_node", "pc1")
    court = db.conn.execute("SELECT id FROM courts WHERE name LIKE 'Люберецкий%' LIMIT 1").fetchone()["id"]
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-1/2026", "court_id": court, "client": "Сидоров",
                        "url": "https://x.sudrf.ru/case/1", "monitored": 1, "next_hearing": "2099-01-10 10:00"})
    from courtmon import plan as PL
    PL.add(db, cid, "Подготовить возражения", "Возражения")
    shared = tmp_path / "OneDrive"
    SY.enable(db, shared, "общая фраза 123")
    return db, cid, shared


def test_snapshot_roundtrip(tmp_path, monkeypatch):
    db, cid, shared = _setup(tmp_path, monkeypatch)
    p = mobile.publish(db)
    assert p is not None and p.name == "snapshot-pc1.bin"
    assert mobile.publish(db) is None                       # без изменений — не перезаписывается
    snap = mobile.unpack(SY.key_of(db), p.read_bytes())
    c = snap["cases"][0]
    assert c["number"] == "2-1/2026" and c["court"].startswith("Люберецкий") and c["g"]
    assert c["plan"][0]["text"] == "Подготовить возражения" and c["plan"][0]["g"]
    assert b"\xd0\xa1\xd0\xb8\xd0\xb4" not in p.read_bytes()          # «Сид» не виден в файле
    code = mobile.pair_code(db)
    assert code.startswith(mobile.PAIR_PREFIX) and len(code) > len(mobile.PAIR_PREFIX) + 40


def _phone_write(shared, key, entries):
    j = shared / SY.DIR_NAME / "journal" / "iphone01.jsonl"
    with j.open("a", encoding="ascii") as f:
        for e in entries:
            f.write(SY.seal(key, e) + "\n")


def test_phone_edits_and_commands(tmp_path, monkeypatch):
    db, cid, shared = _setup(tmp_path, monkeypatch)
    key = SY.key_of(db)
    snap = mobile.unpack(key, mobile.publish(db).read_bytes())
    case_g = snap["cases"][0]["g"]
    plan_g = snap["cases"][0]["plan"][0]["g"]
    now = int(time.time() * 1000) + 5000
    new_plan = uuid.uuid4().hex
    cmd_g = uuid.uuid4().hex
    _phone_write(shared, key, [
        {"t": "cases", "g": case_g, "ts": now, "n": "iphone01", "v": {"notes": "Позвонить доверителю", "client": "Сидоров О.П."}},
        {"t": "hearing_plan", "g": plan_g, "ts": now + 1, "n": "iphone01", "v": {"done": 1}},
        {"t": "hearing_plan", "g": new_plan, "ts": now + 2, "n": "iphone01",
         "v": {"case_id": case_g, "text": "Вопросы свидетелю", "kind": "Допрос свидетеля / стороны", "done": 0, "source": "телефон"}},
        {"t": "writs", "g": uuid.uuid4().hex, "ts": now + 3, "n": "iphone01",
         "v": {"case_id": case_g, "kind": "main", "site_key": "manual:phone1", "requested": "01.10.2026", "request_way": "Лично в суде",
               "source": "телефон"}},
        {"t": "remote_commands", "g": cmd_g, "ts": now + 4, "n": "iphone01",
         "v": {"kind": "check", "args": json.dumps({"case": case_g}), "status": "new", "origin": "iPhone"}},
    ])
    r = SY.run_once(db)
    assert r["applied"] == 5, r
    c = db.case(cid)
    assert c["notes"] == "Позвонить доверителю" and c["client"] == "Сидоров О.П."
    texts = {p["text"]: p["done"] for p in db.conn.execute("SELECT text, done FROM hearing_plan")}
    assert texts == {"Подготовить возражения": 1, "Вопросы свидетелю": 0}
    assert db.conn.execute("SELECT request_way FROM writs").fetchone()[0] == "Лично в суде"
    cmds = mobile.pending(db)
    assert len(cmds) == 1

    class Svc:
        ran = []

        def run_check(self, ids, source=""):
            self.ran.append(ids); return True
    st, text = mobile.run_command(db, cmds[0], Svc())
    assert st == "done" and Svc.ran == [[cid]]
    mobile.set_status(db, cmds[0]["id"], st, text)
    # удаление пункта плана с телефона
    _phone_write(shared, key, [{"t": "hearing_plan", "g": new_plan, "ts": now + 10, "n": "iphone01", "d": 1}])
    SY.run_once(db)
    assert db.conn.execute("SELECT COUNT(*) FROM hearing_plan").fetchone()[0] == 1
    snap = mobile.unpack(key, mobile.publish(db).read_bytes())
    assert snap["commands"][0]["status"] == "done" and snap["cases"][0]["notes"] == "Позвонить доверителю"


class _GistSession:
    """Имитация API gist: хранит файлы в памяти."""
    def __init__(self):
        self.files, self.calls = {}, []

    def request(self, method, url, **kw):
        self.calls.append((method, url))
        if method in ("POST", "PATCH"):
            for k, v in kw["json"]["files"].items():
                self.files[k] = v["content"]
            return _R(201 if method == "POST" else 200, {"id": "gist1", "owner": {"login": "user"}})
        return _R(200, {"files": {k: {"content": v} for k, v in self.files.items()}})

    def get(self, url, **kw):
        raise AssertionError("raw_url не нужен для небольших файлов")


class _R:
    def __init__(self, code, data):
        self.status_code, self._d, self.text, self.ok = code, data, json.dumps(data), code < 400

    def json(self):
        return self._d


def test_gist_channel(tmp_path, monkeypatch):
    from courtmon import mobile_gist
    db, cid, shared = _setup(tmp_path, monkeypatch)
    key = SY.key_of(db)
    sess = _GistSession()
    monkeypatch.setattr(mobile_gist.requests, "Session", lambda: sess)
    db.set_setting("mobile_gist_enabled", "1"); db.set_setting("mobile_token", "tok")
    mobile.publish(db, force=True)
    assert "snapshot.txt" in sess.files and db.get_setting("mobile_gist") == "gist1"
    import base64
    snap = mobile.unpack(key, base64.b64decode(sess.files["snapshot.txt"]))
    assert snap["cases"][0]["number"] == "2-1/2026"
    code = mobile.pair_code(db)
    assert "&g=gist1&t=tok" in code
    # телефон пишет журнал в gist — компьютер переносит его в общую папку и применяет
    line = SY.seal(key, {"t": "cases", "g": snap["cases"][0]["g"], "ts": int(time.time() * 1000) + 9000, "n": "iphone02",
                         "v": {"notes": "через интернет"}})
    sess.files["journal-iphone02.jsonl"] = line + "\n"
    r = SY.run_once(db)
    assert r["applied"] == 1 and db.case(cid)["notes"] == "через интернет"
    assert (shared / SY.DIR_NAME / "journal" / "iphone02.jsonl").exists()


def test_legacy_qr_never_uses_update_or_calendar_token(tmp_path, monkeypatch):
    import pytest
    from courtmon import mobile_gist
    db, _, _ = _setup(tmp_path, monkeypatch)
    db.set_setting("gh_token", "synthetic-update-token")
    db.set_setting("cal_feed_token", "synthetic-calendar-token")
    db.set_setting("mobile_gist_enabled", "1")
    db.set_setting("mobile_gist", "gist-test")
    assert mobile_gist.token(db) == ""
    with pytest.raises(mobile_gist.GistError) as err:
        mobile.pair_code(db)
    assert "synthetic-update-token" not in str(err.value)
    db.set_setting("mobile_token", "synthetic-update-token")
    with pytest.raises(mobile_gist.GistError):
        mobile.pair_code(db)
    db.set_setting("mobile_token", "synthetic-phone-token")
    qr = mobile.pair_code(db)
    assert "&t=synthetic-phone-token" in qr
    assert "synthetic-update-token" not in qr and "synthetic-calendar-token" not in qr


def test_mobile_gist_without_separate_token_makes_no_request(tmp_path, monkeypatch):
    import pytest
    from courtmon import mobile_gist
    db, _, _ = _setup(tmp_path, monkeypatch)
    db.set_setting("gh_token", "synthetic-update-token")
    sess = _GistSession()
    monkeypatch.setattr(sess, "request", lambda *a, **k: pytest.fail("не должен использовать токен обновлений"))
    with pytest.raises(mobile_gist.GistError):
        mobile_gist.publish(db, b"synthetic snapshot", sess)
