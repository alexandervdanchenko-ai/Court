"""Проверки сроков, календаря, резервных копий, ГАС «Правосудие», цепочек и вспомогательных функций.
Все данные искусственные."""
import json
from datetime import date, datetime, timedelta

import pytest

from courtmon import backup, bot_views, calendar_sync as CAL, chains, deadlines as DL, gas
from courtmon.db import Database
from courtmon.display import initials, short_parties
from courtmon.kartoteki import normalize_uid
from courtmon.parsing_input import detect
from courtmon.tg_api import scrub

CIVIL = "Гражданское дело (ГПК РФ)"


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "t.db")


def court(db, name):
    return db.conn.execute("SELECT id FROM courts WHERE name = ?", (name,)).fetchone()["id"]


def event(db, cid, name, d, result=""):
    from courtmon.sudrf import Event
    db.add_event(cid, Event(name, d, "10:00", "", result))


# ---------- сроки ----------
def test_month_arithmetic():
    assert DL.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)       # нет 31 февраля — последний день месяца
    assert DL.add_months(date(2028, 1, 31), 1) == date(2028, 2, 29)       # високосный год
    assert DL.add_months(date(2026, 11, 15), 3) == date(2027, 2, 15)      # переход года
    assert DL.due_date(date(2026, 9, 1), 15, "day") == date(2026, 9, 16)
    assert DL.left_text(-2) == "просрочен на 2 дн." and DL.left_text(1) == "истекает завтра"


def test_appeal_deadline_from_final_decision(db):
    today = date(2026, 9, 26)
    cid = db.save_case({"category": CIVIL, "number": "2-1/2026", "instance": "Первая инстанция", "monitored": 1,
                        "court_id": court(db, "Московский областной суд")})
    event(db, cid, "Судебное заседание", "01.09.2026", "Вынесено решение")
    assert DL.compute(db, db.case(cid), today=today) == []          # решения в окончательной форме ещё нет
    event(db, cid, "Изготовлено мотивированное решение в окончательной форме", "10.09.2026")
    ch = DL.refresh_case(db, db.case(cid), today=today)
    row = db.conn.execute("SELECT * FROM deadlines WHERE case_id = ?", (cid,)).fetchone()
    assert row["due_date"] == "2026-10-10" and row["kind"] == "appeal" and not row["done"]
    assert ch and "10.10.2026" in ch[0][1]
    # повторный расчёт не дублирует срок и не пишет в журнал
    assert DL.refresh_case(db, db.case(cid), today=today) == []
    # жалоба поступила (вкладка «Обжалование») — срок выполнен
    event(db, cid, "Обжалование: Регистрация жалобы (представления) в суде", "05.10.2026")
    DL.refresh_case(db, db.case(cid), today=today)
    assert db.conn.execute("SELECT done FROM deadlines WHERE case_id = ?", (cid,)).fetchone()["done"] == 1


def test_cassation_deadline_and_manual_edit_kept(db):
    today = date(2026, 9, 26)
    cid = db.save_case({"category": CIVIL, "number": "33-5/2026", "instance": "Апелляция", "monitored": 1})
    db.update_case_fields(cid, decision_date="20.07.2026", result="решение оставлено без изменения")
    DL.refresh_case(db, db.case(cid), today=today)
    row = db.conn.execute("SELECT * FROM deadlines WHERE case_id = ?", (cid,)).fetchone()
    assert row["kind"] == "cassation" and row["due_date"] == "2026-10-20"
    db.conn.execute("UPDATE deadlines SET due_date = '2026-10-19', auto = 0 WHERE id = ?", (row["id"],))
    DL.refresh_case(db, db.case(cid), today=today)
    assert db.conn.execute("SELECT due_date FROM deadlines WHERE id = ?", (row["id"],)).fetchone()[0] == "2026-10-19"


def test_old_deadlines_not_created(db):
    cid = db.save_case({"category": CIVIL, "number": "33-6/2024", "instance": "Апелляция", "monitored": 1})
    db.update_case_fields(cid, decision_date="20.01.2024", result="оставлено без изменения")
    assert DL.compute(db, db.case(cid), today=date(2026, 9, 26)) == []


def test_criminal_appeal_in_days(db):
    cid = db.save_case({"category": "Материал по УПК РФ", "number": "3/10-1/2026", "instance": "Первая инстанция", "monitored": 1})
    db.update_case_fields(cid, decision_date="20.09.2026", result="Отказано")
    d = DL.compute(db, db.case(cid), today=date(2026, 9, 26))
    assert d[0]["due"] == date(2026, 10, 5) and "389.4" in d[0]["basis"]


# ---------- календарь ----------
def test_ics_and_folding(db):
    cid = db.save_case({"category": CIVIL, "number": "2-7/2026", "client": "Иванов", "monitored": 1,
                        "parties": "Истец: Иванов И.И.; Ответчик: ООО «Очень длинное наименование организации-работодателя»",
                        "court_id": court(db, "Московский областной суд")})
    soon = datetime.now() + timedelta(days=3)
    db.update_case_fields(cid, next_hearing=soon.strftime("%Y-%m-%d") + " 10:30")
    db.conn.execute("INSERT INTO deadlines(case_id, kind, title, base_date, due_date, basis, auto, done) "
                    "VALUES (?, 'manual', 'Апелляционная жалоба', '01.10.2026', ?, 'тест; запятая, точка с запятой', 0, 0)",
                    (cid, (date.today() + timedelta(days=5)).isoformat()))
    db.conn.commit()
    text = CAL.ics_bytes(db).decode("utf-8")
    assert text.startswith("BEGIN:VCALENDAR") and text.count("BEGIN:VEVENT") == 2
    assert all(len(line.encode("utf-8")) <= 75 for line in text.split("\r\n"))
    assert "DTSTART;VALUE=DATE:" in text and "TRIGGER:-P1D" in text
    assert "\\;" in text and "\\," in text                                     # экранирование
    unfolded = text.replace("\r\n ", "")
    assert f"hearing-{cid}-{soon:%Y%m%d}1030@courtmonitor" in unfolded


class FakeDav:
    def __init__(self):
        self.store, self.puts, self.deletes = {}, 0, 0

    def calendar_url(self, name):
        return "https://dav.example/cal/"

    def put(self, cal, e):
        self.store[e["uid"]] = e; self.puts += 1

    def delete(self, cal, uid):
        self.store.pop(uid, None); self.deletes += 1


def test_caldav_sync_only_changes(db):
    cid = db.save_case({"category": CIVIL, "number": "2-8/2026", "monitored": 1})
    db.update_case_fields(cid, next_hearing=(datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d 11:00"))
    fake = FakeDav()
    assert CAL.sync(db, fake) == (1, 0)
    assert CAL.sync(db, fake) == (0, 0)                  # без изменений — ничего не отправляется
    db.update_case_fields(cid, next_hearing=None)
    assert CAL.sync(db, fake) == (0, 1) and not fake.store


# ---------- резервные копии ----------
def test_backup_restore_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "app_dir", lambda: tmp_path)
    monkeypatch.setattr(backup, "db_path", lambda: tmp_path / "court_monitor.db")
    db = Database(tmp_path / "court_monitor.db")
    db.save_case({"category": CIVIL, "number": "2-9/2026", "monitored": 1})
    folder = tmp_path / "копии"
    b = backup.make_backup(folder, tmp_path / "court_monitor.db")
    assert backup.check_backup(b) == ""
    db.save_case({"category": CIVIL, "number": "2-10/2026", "monitored": 1})
    db.conn.close()
    backup.request_restore(b)
    assert "восстановлена" in backup.apply_pending_restore()
    db2 = Database(tmp_path / "court_monitor.db")
    assert [c["number"] for c in db2.cases()] == ["2-9/2026"]
    bad = tmp_path / "bad.db"; bad.write_bytes(b"not a database")
    assert backup.check_backup(bad)


def test_backup_prune(tmp_path):
    import os
    src = tmp_path / "s.db"; Database(src).conn.close()
    for i in range(5):
        p = backup.make_backup(tmp_path / "k", src, keep=100)
        os.utime(p, (1_700_000_000 + i, 1_700_000_000 + i))
        p.rename(p.with_name(f"{backup.PREFIX}{i}.db"))
    backup.prune(tmp_path / "k", keep=3)
    assert len(list((tmp_path / "k").glob("*.db"))) == 3


def test_log_rotation(tmp_path):
    log = tmp_path / "error.log"; log.write_text("x" * 100)
    backup.rotate_log(log, limit=10)
    assert not log.exists() and (tmp_path / "error.log.1").exists()


# ---------- ГАС «Правосудие» ----------
APPEALS = """<table class="table table-hover table-history"><thead><tr><th></th><th>Номер</th><th>Судебный орган</th><th>Тип</th><th>Статус</th></tr></thead>
<tbody><tr><td></td><td><div><div>№ 50RS0001-201-26-0000001</div><div>от 20.09.2026 10:00</div></div></td>
<td><div><span><a>Тестовый городской суд Московской области</a> (Московская область)</span></div><div>Дело № 2-11/2026</div></td>
<td><span>Апелляционная жалоба</span></td><td><div><span class="appeal-status-text">Зарегистрировано</span></div>
<a href="/api/appeal/copy?type=1&amp;process_id=abc-1">Создать</a></td></tr>
<tr class="tr-expanded"><td></td><td colspan="4"><table class="table status-history"><tbody>
<tr><td>20.09.2026 10:00:59</td><td><b>Отправлено в суд</b><br><i></i></td><td><div><span><a href="/api/appealsHistory/getFile?fileId=1">Жалоба</a>
<span>(Подписано УКЭП)</span></span></div><div><span><a href="/api/appealsHistory/getFile?fileId=2">Квитанция об отправке</a></span></div></td></tr>
<tr><td>21.09.2026 09:00:00</td><td><b>Зарегистрировано</b><br><i></i></td><td></td></tr></tbody></table></td></tr></tbody>
<tbody><tr><td></td><td><div><div>№ 50RS0001-900-26-0000002</div><div>от 19.09.2026 12:00</div></div></td>
<td><div><span><a>Тестовый городской суд Московской области</a> (Московская область)</span></div></td>
<td><span>Обращения граждан ( Жалоба на действия сотрудников аппарата суда )</span></td>
<td><div><span class="appeal-status-text">Зарегистрировано</span></div></td></tr></tbody></table>"""


def test_parse_appeals():
    a = gas.parse_appeals(APPEALS)
    assert [x["number"] for x in a] == ["50RS0001-201-26-0000001", "50RS0001-900-26-0000002"]
    first = a[0]
    assert first["case_number"] == "2-11/2026" and first["region"] == "Московская область" and first["process_id"] == "abc-1"
    assert [h["status"] for h in first["history"]] == ["Отправлено в суд", "Зарегистрировано"]
    assert first["history"][0]["files"][0]["signed"] and not first["history"][0]["files"][1]["signed"]
    assert a[1]["kind"] == "Обращение гражданина: Жалоба на действия сотрудников аппарата суда" and a[1]["history"] is None


def test_gas_sync_links_case_and_closes_deadline(db):
    db.conn.execute("INSERT INTO courts(name, region, platform, url, enabled, level) VALUES "
                    "('Тестовый городской суд Московской области', 'Московская область', 'sudrf', 'https://t.mo.sudrf.ru', 1, 'district')")
    cid = db.save_case({"category": CIVIL, "number": "2-11/2026 ~ М-1/2026", "instance": "Первая инстанция", "monitored": 1,
                        "court_id": court(db, "Тестовый городской суд Московской области")})
    db.conn.execute("INSERT INTO deadlines(case_id, kind, title, base_date, due_date, auto, done) "
                    "VALUES (?, 'appeal', 'Апелляционная жалоба', '10.09.2026', '2026-10-10', 1, 0)", (cid,))
    db.conn.commit()
    assert gas.sync(db, gas.parse_appeals(APPEALS), download_files=False) == []      # первое чтение — без уведомлений
    row = db.conn.execute("SELECT * FROM gas_appeals WHERE number = '50RS0001-201-26-0000001'").fetchone()
    assert row["case_id"] == cid
    assert db.conn.execute("SELECT done FROM deadlines WHERE case_id = ?", (cid,)).fetchone()["done"] == 1
    changed = gas.parse_appeals(APPEALS.replace("<span class=\"appeal-status-text\">Зарегистрировано</span></div>\n<a",
                                                "<span class=\"appeal-status-text\">Отклонено</span></div>\n<a"))
    changed[0]["history"].append({"time": "22.09.2026 10:00", "status": "Отклонено", "comment": "Не приложен документ", "files": []})
    ch = gas.sync(db, changed, download_files=False)
    assert len(ch) == 1 and "«Зарегистрировано» → «Отклонено»" in ch[0][2] and "Не приложен документ" in ch[0][2]
    assert ch[0][1] == cid


def test_region_mapping():
    assert gas.region_for("г. Москва") == "Город Москва"
    assert gas.region_for("Московская область") == "Московская область"
    assert gas.region_for("Неизвестно") == ""


# ---------- цепочки и прочее ----------
def test_chain_by_uid_and_lower_number(db):
    a = db.save_case({"category": CIVIL, "number": "2-12/2026", "uid": "50RS0021-01-2026-000001-01", "instance": "Первая инстанция",
                      "monitored": 1, "court_id": court(db, "Московский областной суд")})
    b = db.save_case({"category": CIVIL, "number": "33-1/2026", "uid": "50rs0021-01-2026-000001-01", "instance": "Апелляция", "monitored": 1})
    c = db.save_case({"category": CIVIL, "number": "88-1/2026", "instance": "Кассация", "monitored": 1})
    db.update_case_fields(c, fi_number="2-12/2026", fi_court="Московский областной суд")
    ms, basis = chains.members(db, a)
    assert [m["id"] for m in ms] == [a, b, c]
    assert basis[b] == "uid" and basis[c] == "lower"


def test_uid_and_input_helpers():
    assert normalize_uid("50РС0021-01-2026-004051-02") == "50RS0021-01-2026-004051-02"
    assert normalize_uid("50rs0021 01 2026 004051 02") == "50RS0021-01-2026-004051-02"
    assert detect("50RS0021-01-2026-004051-02")["kind"] == "uid"
    assert detect("дело № 2-1370/2026")["number"] == "2-1370/2026"
    assert "AAF" not in scrub("bot1234567890:AAFZxzmSkWmIzQHs5qVbSdmuljIz2nU2vAs")
    assert short_parties("Истец: Иванов Иван Иванович; Ответчик: ООО «Ромашка»; Представитель: Петров П.П.") == "Иванов — ООО Ромашка"
    assert initials("ИВАНОВ ИВАН ИВАНОВИЧ") == "Иванов И.И."


def test_period_parsing():
    a, b = bot_views.parse_period("сегодня")
    assert (b - a).days == 1
    assert bot_views.parse_period("15.10") is not None


def test_summary_includes_deadlines(db):
    cid = db.save_case({"category": CIVIL, "number": "2-13/2026", "monitored": 1, "parties": "Ответчик: ООО «Тест»"})
    db.conn.execute("INSERT INTO deadlines(case_id, kind, title, due_date, auto, done) VALUES (?, 'manual', 'Частная жалоба', ?, 0, 0)",
                    (cid, (date.today() + timedelta(days=2)).isoformat()))
    db.conn.commit()
    text = bot_views.summary_text(db)
    assert "Процессуальные сроки" in text and "Частная жалоба" in text and "Ответчик: ООО Тест" in text


# ---------- все инстанции и сводный отчёт ----------
def test_dossier_all_instances_and_report(db, tmp_path):
    from courtmon import dossier, monitor
    from courtmon.sudrf import Event
    uid = "50RS0021-01-2026-000009-09"
    a = db.save_case({"category": CIVIL, "number": "2-20/2026", "uid": uid, "instance": "Первая инстанция", "client": "Иванов",
                      "monitored": 1, "url": "https://t.mo.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=1"})
    b = db.save_case({"category": CIVIL, "number": "33-20/2026", "uid": uid, "instance": "Апелляция", "monitored": 1})
    db.add_event(a, Event("Судебное заседание", "01.03.2026", "10:00", "зал 1", "Вынесено решение"))
    db.add_event(b, Event("Судебное заседание", "01.06.2026", "11:00", "", "Решение оставлено без изменения"))
    db.update_case_fields(a, site_snapshot=json.dumps({"info": {"Дата поступления": "10.01.2026"}, "parties": [["ИСТЕЦ", "Иванов"]]}))
    act = tmp_path / "акт.html"; act.write_text("<html><body><p>РЕШЕНИЕ Именем Российской Федерации</p></body></html>", encoding="utf-8")
    db.add_act(a, "Решение", "u1", str(act))
    d = dossier.collect(db, b)
    assert [p["case"]["id"] for p in d["procs"]] == [a, b] and d["uids"] == [uid]
    assert [ev["event_date"] for _k, _c, ev in d["chrono"]] == ["01.03.2026", "01.06.2026"]
    html_text = dossier.to_html(d)
    assert "Общая хронология" in html_text and "Дата поступления" in html_text
    path = dossier.make_report(db, b, tmp_path / "отчёт.docx")
    import docx
    text = "\n".join(p.text for p in docx.Document(str(path)).paragraphs)
    assert "СВОДНЫЙ ОТЧЁТ" in text and "Именем Российской Федерации" in text
    assert dossier.last_hearings(db)[a].strftime("%d.%m.%Y") == "01.03.2026"
    # дубль той же карточки (другой вид адреса), добавленный автоматически, распознаётся и удаляется
    assert monitor.is_known(monitor.known_keys(db), None,
                            "https://t--mo.sudrf.ru/modules.php?name=sud_delo&srv_num=1&name_op=case&case_id=1&delo_id=5", "")
    dup = db.save_case({"category": CIVIL, "number": "2-20/2026", "monitored": 1, "notes": "Связано с делом 33-20/2026",
                        "url": "https://t.mo.sudrf.ru/modules.php?name=sud_delo&srv_num=1&name_op=case&case_id=1"})
    assert monitor.remove_auto_duplicates(db) == 1 and db.case(dup) is None and db.case(a) is not None
