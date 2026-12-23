"""Локальные синтетические сценарии: никакого доступа к личным кабинетам и файлам реальных дел."""
import os
from types import SimpleNamespace

import pytest

from courtmon import gas, moslk
from courtmon import cabinet_links as L
from courtmon.db import Database

PERSON = "Иванов Иван Иванович"
NUM = "02-100/2026"
URL = "https://mos-gorsud.ru/rs/testovyi/services/cases/civil/details/case-one"


@pytest.fixture
def db():
    d = Database(":memory:")
    try:
        yield d
    finally:
        d.conn.close()


def _court(db, name="Тестовый районный суд г. Москвы", region="г. Москва", platform="mos-gorsud", url="https://mos-gorsud.ru/rs/testovyi", code=None):
    row = db.conn.execute("SELECT id FROM courts WHERE name=?", (name,)).fetchone()
    if row:
        return row[0]
    cid = db.conn.execute("INSERT INTO courts(name,region,platform,url,level,enabled,vnkod) VALUES (?,?,?,?,?,?,?)",
                          (name, region, platform, url, "district", 1, code)).lastrowid
    db.conn.commit()
    return cid


def _case(db, court, number=NUM, client=PERSON, url="", **kwargs):
    data = dict(category="Гражданское дело (ГПК РФ)", court_id=court, number=number, client=client,
                url=url, instance="Первая инстанция", monitored=1)
    data.update(kwargs)
    return db.save_case(data)


def _mos(**kwargs):
    data = dict(id="item-one", number="DOC-1", filed="01.01.2026", court="Тестовый районный суд",
                party=PERSON, case_number=NUM, status="Зарегистрировано", status_case="", status_url="", url="")
    data.update(kwargs)
    return data


def _gas(**kwargs):
    data = dict(number="A1", date="01.10.2026", court="Тестовый районный суд", region="Московская область",
                case_number="2-100/2026", kind="Ходатайство", status="Зарегистрировано", process_id="synthetic",
                history=[])
    data.update(kwargs)
    return data


def _mo(db, name="Тестовый районный суд Московской области", code=None, region="Московская область"):
    return _court(db, name, region, platform="sudrf", url="https://test.mo.sudrf.ru", code=code)


def test_mos_unique_full_court_number_person_and_ambiguous_never_guessed(db):
    wrong = _court(db, "Тестовый городской суд г. Москвы")
    _case(db, wrong)
    assert moslk._link_case(db, _mos()) is None
    correct = _court(db)
    cid = _case(db, correct, number="2-100/2026")
    assert moslk._link_case(db, _mos()) == cid
    assert moslk._link_case(db, _mos(party="Иванов Иван Петрович")) is None
    assert moslk._link_case(db, _mos(party="Иванов")) is None
    assert moslk._link_case(db, _mos(party="", court="")) is None  # access list no court/person
    _case(db, correct, client="Иванов Иван Петрович")
    assert moslk._link_case(db, _mos()) == cid
    _case(db, correct)
    assert moslk._link_case(db, _mos()) is None


def test_mos_exact_official_card_no_prefix_no_external_url_or_conflicting_fields(db):
    court = _court(db)
    _case(db, court, url=URL + "-different")
    assert moslk._link_case(db, _mos(status_url=URL)) is None
    cid = _case(db, court, url=URL + "?tab=1", client="")
    assert moslk._link_case(db, _mos(status_url=URL.replace("https://", "https://www."))) == cid
    assert moslk._link_case(db, _mos(status_url=URL.replace("mos-gorsud.ru", "mos-gorsud.ru.invalid"))) is None
    assert moslk._link_case(db, _mos(status_url="https://[invalid")) is None
    assert moslk._link_case(db, _mos(status_url=URL, case_number="2-444/2026")) is None
    assert moslk._link_case(db, _mos(status_url=URL, court="Другой районный суд")) is None
    db.update_case_fields(cid, client="Иванов Иван Петрович")
    assert moslk._link_case(db, _mos(status_url=URL)) is None


def test_mos_manual_link_survives_refresh_and_unlink_returns_strict_auto(db):
    court = _court(db)
    a = _case(db, court, url=URL)
    b = _case(db, court, number="2-200/2026", client="Другой Доверитель Человек")
    moslk.sync(db, "doc", [_mos(status_url=URL)])
    row = db.conn.execute("SELECT * FROM mos_lk").fetchone()
    assert row["case_id"] == a
    moslk.link_manual(db, row["id"], b)
    moslk.sync(db, "doc", [_mos(status_url=URL, status="Рассмотрено")])
    after = db.conn.execute("SELECT * FROM mos_lk").fetchone()
    assert after["case_id"] == b and after["case_manual"] == 1
    assert moslk.relink(db, full=True) == 0
    moslk.link_manual(db, row["id"], None)
    after = db.conn.execute("SELECT * FROM mos_lk").fetchone()
    assert after["case_id"] == a and after["case_manual"] == 0


def test_mos_known_prior_evidence_retained_but_new_conflict_not_logged_to_case(db):
    court = _court(db)
    cid = _case(db, court, url=URL)
    moslk.sync(db, "doc", [_mos(status_url=URL)])
    ch = moslk.sync(db, "doc", [_mos(court="", party="", case_number="", status="Принято")])
    assert len(ch) == 1 and ch[0][1] == cid
    ch = moslk.sync(db, "doc", [_mos(status_url=URL, case_number="2-999/2026", status="Изменено")])
    assert len(ch) == 1 and ch[0][1] is None
    assert db.conn.execute("SELECT case_id FROM mos_lk").fetchone()[0] is None
    assert not db.conn.execute("SELECT 1 FROM changes WHERE case_id=? AND description LIKE '%Изменено%'", (cid,)).fetchone()


def test_gas_exact_court_region_and_direct_case_not_first_hit_or_lower_number(db):
    wrong = _mo(db, "Тестовый городской суд Московской области")
    _case(db, wrong)
    assert gas._link_case(db, _gas()) is None
    correct = _mo(db)
    c = _case(db, correct, number="2-100/2026 ~ М-55/2026")
    assert gas._link_case(db, _gas())["id"] == c
    assert gas._link_case(db, _gas(region="Тверская область")) is None
    assert gas._link_case(db, _gas(court="Тестовый")) is None
    assert gas._link_case(db, _gas(court="Тестовый районный суд", region="")) is None
    assert gas._link_case(db, _gas(case_number="М-55/2026"))["id"] == c
    _case(db, correct, number="2-400/2026", fi_number="2-777/2026")
    assert gas._link_case(db, _gas(case_number="2-777/2026")) is None
    _case(db, correct)
    assert gas._link_case(db, _gas()) is None


def test_gas_explicit_assigned_number_not_filename_or_arbitrary_comment(db):
    court = _mo(db)
    cid = _case(db, court)
    h = [{"comment": "В материалах упоминается 2-100/2026", "files": [{"name": "2-100/2026"}]}]
    assert gas._link_case(db, _gas(case_number="", history=h)) is None
    h = [{"comment": "Присвоен номер дела 2-100/2026"}]
    assert gas._link_case(db, _gas(case_number="", history=h))["id"] == cid
    assert gas._link_case(db, _gas(case_number="", history=h + [{"comment": "Присвоен номер дела 2-999/2026"}])) is None


def test_gas_uid_and_official_court_code_conflict_rejected(db):
    c = _mo(db, code="50RS0001")
    uid = "50RS0001-01-2026-000001-11"
    cid = _case(db, c, uid=uid)
    assert gas._link_case(db, _gas(number="50RS0001-201-26-0000001", case_number=uid, region=""))["id"] == cid
    assert gas._link_case(db, _gas(number="50RS0002-201-26-0000001", case_number=uid)) is None
    assert gas._link_case(db, _gas(number="50RS0001-201-26-0000001", case_number=uid, court="Иной районный суд")) is None


def test_gas_sync_multi_entry_manual_and_unknown_never_use_stale_card(db, monkeypatch):
    court = _mo(db)
    a = _case(db, court, number="2-100/2026")
    b = _case(db, court, number="2-200/2026")
    h1 = [{"status": "Подано", "comment": "", "files": []}]
    h2 = h1 + [{"status": "Квитанция", "comment": "", "files": [{"name": "Квитанция", "url": "/synthetic"}]}]
    initial = [_gas(number="A1", history=h1), _gas(number="A2", case_number="2-200/2026", history=h1),
               _gas(number="A3", case_number="2-999/2026", history=h1)]
    gas.sync(db, initial, download_files=False)
    aid = db.conn.execute("SELECT id FROM gas_appeals WHERE number='A2'").fetchone()[0]
    gas.link_manual(db, aid, b)
    saved, marked = [], []
    monkeypatch.setattr(gas, "_save_files", lambda _db, x, c, _items: saved.append((x["number"], c["id"] if c is not None else None)))
    monkeypatch.setattr(gas, "_mark_deadlines", lambda _db, c, x, log: marked.append((x["number"], c["id"])))
    # Manually linked item first would previously leave c unbound; after automatic item it reused that c.
    fresh = [dict(initial[1], history=h2, status="Обновлено"), dict(initial[0], history=h2, status="Обновлено"),
             dict(initial[2], history=h2, status="Обновлено")]
    gas.sync(db, fresh)
    assert saved == [("A2", b), ("A1", a), ("A3", None)]
    assert marked == [("A2", b), ("A1", a)]
    links = {r["number"]: r["case_id"] for r in db.conn.execute("SELECT number,case_id FROM gas_appeals")}
    assert links == {"A1": a, "A2": b, "A3": None}


def test_gas_existing_link_cleared_on_contradiction_but_manual_preserved(db):
    court = _mo(db)
    a = _case(db, court, number="2-100/2026")
    b = _case(db, court, number="2-200/2026")
    gas.sync(db, [_gas()], download_files=False)
    assert db.conn.execute("SELECT case_id FROM gas_appeals").fetchone()[0] == a
    ch = gas.sync(db, [_gas(case_number="2-200/2026", status="Перенаправлено")], download_files=False)
    assert ch[0][1] is None and db.conn.execute("SELECT case_id FROM gas_appeals").fetchone()[0] is None
    aid = db.conn.execute("SELECT id FROM gas_appeals").fetchone()[0]
    gas.link_manual(db, aid, a)
    gas.sync(db, [_gas(case_number="2-200/2026", status="Рассмотрено")], download_files=False)
    assert db.conn.execute("SELECT case_id FROM gas_appeals").fetchone()[0] == a
    assert gas.relink(db, full=True) == 0


def test_gas_deadline_not_closed_in_heuristic_unconfirmed_chain(db, monkeypatch):
    from courtmon import chains
    court = _mo(db)
    a = _case(db, court)
    b = _case(db, court, number="2-200/2026")
    for cid in (a, b):
        db.conn.execute("INSERT INTO deadlines(case_id,kind,title,base_date,due_date,auto,done) VALUES "
                        "(?,'appeal','Срок','01.09.2026','2026-10-10',1,0)", (cid,))
    db.conn.commit()
    monkeypatch.setattr(chains, "members", lambda *_: ([db.case(a), db.case(b)], {b: "heur"}))
    gas._mark_deadlines(db, db.case(a), _gas(kind="Апелляционная жалоба"), [])
    done = {r["case_id"]: r["done"] for r in db.conn.execute("SELECT case_id,done FROM deadlines")}
    assert done == {a: 1, b: 0}


def test_additive_mos_manual_migration_preserves_old_rows(db):
    db.conn.execute("INSERT INTO mos_lk(kind,ext_id,number,status) VALUES ('doc','x','N','old')")
    db.conn.commit()
    # Имитируем старую схему до новой колонки. Сначала убираем только сгенерированные триггеры этой таблицы.
    for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='mos_lk'").fetchall():
        db.conn.execute('DROP TRIGGER "' + r["name"].replace('"', '""') + '"')
    db.conn.execute("ALTER TABLE mos_lk DROP COLUMN case_manual")
    db.conn.commit()
    db._migrate_all()
    row = db.conn.execute("SELECT * FROM mos_lk").fetchone()
    assert row["ext_id"] == "x" and row["status"] == "old" and row["case_manual"] == 0
    db.conn.execute("UPDATE mos_lk SET case_manual=1")
    db.conn.commit()
    db._migrate_all()
    assert db.conn.execute("SELECT case_manual FROM mos_lk").fetchone()[0] == 1


_APP = None


def test_case_picker_requires_explicit_row_for_manual_binding(db):
    global _APP
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QDialog
    from courtmon.ui_pick import CasePicker
    _APP = QApplication.instance() or QApplication([])
    cid = _case(db, _court(db))
    dialog = CasePicker(db, require_explicit=True)
    assert dialog.list.count() == 1 and dialog.case_id() is None and not dialog.ok.isEnabled()
    dialog.accept()
    assert dialog.result() != QDialog.Accepted
    dialog.list.setCurrentRow(0)
    assert dialog.case_id() == cid and dialog.ok.isEnabled()
    dialog.accept()
    assert dialog.result() == QDialog.Accepted


def test_mos_duplicate_official_id_needs_manual_choice_even_with_one_matching_person(db, monkeypatch):
    court = _court(db)
    _case(db, court, url=URL)
    _case(db, court, url=URL, client="Другой Клиент Человек")
    # Сопоставление не выгружает большие снимки всех дел на каждый входящий номер.
    monkeypatch.setattr(db, "cases", lambda: pytest.fail("whole registry snapshot is unnecessary"))
    assert moslk._link_case(db, _mos(status_url=URL)) is None


def test_identical_number_prefix_with_different_suffix_or_conflicting_official_numbers(db):
    court = _court(db)
    _case(db, court, number="2-100/2026-1")
    assert moslk._link_case(db, _mos(case_number="2-100/2026-2")) is None
    _case(db, court, number="2-100/2026")
    assert moslk._link_case(db, _mos(status_case="2-200/2026")) is None
    assert L.case_number("02-100/2026-1") != L.case_number("2-100/2026-2")


def test_first_local_audit_clears_legacy_bad_automatic_links_but_keeps_manual(db):
    mc = _court(db); gc = _mo(db)
    a = _case(db, mc, url=URL)
    b = _case(db, gc)
    db.conn.execute("INSERT INTO mos_lk(kind,ext_id,number,court,case_number,party,case_id,case_manual) "
                    "VALUES ('doc','bad','M1','Другой районный суд','2-100/2026',?,?,0)", (PERSON, a))
    db.conn.execute("INSERT INTO mos_lk(kind,ext_id,number,court,case_number,party,case_id,case_manual) "
                    "VALUES ('doc','manual','M2','Другой районный суд','2-100/2026',?,?,1)", (PERSON, a))
    db.conn.execute("INSERT INTO gas_appeals(number,court,region,case_number,case_id,case_manual) "
                    "VALUES ('G1','Другой районный суд','Московская область','2-100/2026',?,0)", (b,))
    db.conn.execute("INSERT INTO gas_appeals(number,court,region,case_number,case_id,case_manual) "
                    "VALUES ('G2','Другой районный суд','Московская область','2-100/2026',?,1)", (b,))
    db.conn.commit()
    assert moslk.sync(db, "doc", []) == [] and gas.sync(db, [], download_files=False) == []
    mos = {r["ext_id"]: r["case_id"] for r in db.conn.execute("SELECT ext_id,case_id FROM mos_lk")}
    gas_ids = {r["number"]: r["case_id"] for r in db.conn.execute("SELECT number,case_id FROM gas_appeals")}
    assert mos == {"bad": None, "manual": a} and gas_ids == {"G1": None, "G2": b}


def test_mos_and_gas_ui_callbacks_use_explicit_picker_and_save_manual_link(db, monkeypatch):
    from courtmon import ui_pick, ui_mos, ui_gas
    cid = _case(db, _court(db))
    db.conn.execute("INSERT INTO mos_lk(kind,ext_id,number,court,case_number,party) "
                    "VALUES ('doc','x','N','Тестовый районный суд','2-100/2026','Иванов Иван Иванович')")
    db.conn.execute("INSERT INTO gas_appeals(number,court,region,case_number,process_id) "
                    "VALUES ('G','Тестовый районный суд','Москва','2-100/2026','x')")
    db.conn.commit()
    seen = []
    def pick(*args, **kwargs):
        seen.append(kwargs["require_explicit"])
        kwargs["on_pick"](cid)
    monkeypatch.setattr(ui_pick, "pick_case", pick)
    m = SimpleNamespace(db=db, current=lambda _: db.conn.execute("SELECT * FROM mos_lk").fetchone(),
                        refresh=lambda: None)
    ui_mos.MosTab.link_case(m, None)
    assert tuple(db.conn.execute("SELECT case_manual,case_id FROM mos_lk").fetchone()) == (1, cid)
    g = SimpleNamespace(db=db, current=lambda: db.conn.execute("SELECT * FROM gas_appeals").fetchone(),
                        _after_link=lambda: None)
    ui_gas.GasTab.link_case(g)
    assert tuple(db.conn.execute("SELECT case_manual,case_id FROM gas_appeals").fetchone()) == (1, cid)
    assert seen == [True, True]


def test_stale_mos_picker_cannot_bind_changed_record(db, monkeypatch):
    from courtmon import ui_pick, ui_mos
    cid = _case(db, _court(db))
    db.conn.execute("INSERT INTO mos_lk(kind,ext_id,number,court,case_number,party) "
                    "VALUES ('doc','x','N','Тестовый районный суд','2-100/2026','Иванов Иван Иванович')")
    db.conn.commit()
    warnings = []
    monkeypatch.setattr(ui_mos.QMessageBox, "warning", lambda *a: warnings.append(a))
    def pick(*args, **kwargs):
        db.conn.execute("UPDATE mos_lk SET case_number='2-999/2026'")
        db.conn.commit()
        kwargs["on_pick"](cid)
    monkeypatch.setattr(ui_pick, "pick_case", pick)
    m = SimpleNamespace(db=db, current=lambda _: db.conn.execute("SELECT * FROM mos_lk").fetchone(),
                        refresh=lambda: None)
    ui_mos.MosTab.link_case(m, None)
    assert tuple(db.conn.execute("SELECT case_manual,case_id FROM mos_lk").fetchone()) == (0, None)
    assert len(warnings) == 1


def test_mos_tab_constructs_explicit_manual_context_menus(db):
    global _APP
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QObject, Signal, Qt
    from PySide6.QtWidgets import QApplication
    from courtmon.ui_mos import MosTab
    _APP = QApplication.instance() or QApplication([])
    class Service(QObject):
        mos_status = Signal(str)
        mos_done = Signal()
    svc = Service()
    db.conn.execute("INSERT INTO mos_lk(kind,ext_id,number,status) VALUES ('doc','x','N','old')")
    db.conn.commit()
    tab = MosTab(db, svc)
    assert tab.docs.rowCount() == 1
    assert tab.docs.contextMenuPolicy() == Qt.CustomContextMenu
    assert tab.acc.contextMenuPolicy() == Qt.CustomContextMenu
    tab.close()


def test_case_picker_revalidates_destination_identity_after_edit(db, monkeypatch):
    global _APP
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QDialog
    from courtmon import ui_pick
    _APP = QApplication.instance() or QApplication([])
    cid = _case(db, _court(db))
    dialog = ui_pick.CasePicker(db, require_explicit=True)
    dialog.list.setCurrentRow(0)
    warnings = []
    monkeypatch.setattr(ui_pick.QMessageBox, "warning", lambda *a: warnings.append(a))
    db.update_case_fields(cid, number="2-999/2026")
    dialog.accept()
    assert dialog.result() != QDialog.Accepted and dialog.case_id() is None and len(warnings) == 1
    dialog.list.setCurrentRow(0)
    dialog.accept()
    assert dialog.result() == QDialog.Accepted and dialog.case_id() == cid
