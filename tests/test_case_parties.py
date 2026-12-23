"""Стороны спора: сведения об участниках, проверка полноты по ст. 131 ГПК РФ, шапка иска, инструменты ИИ."""
from courtmon import case_parties as P
from courtmon import mcp_server as M
from courtmon.db import Database


def _db(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    db = Database(tmp_path / "court_monitor.db")
    court = db.conn.execute("SELECT id FROM courts WHERE name LIKE 'Люберецкий%' LIMIT 1").fetchone()["id"]
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-1/2026", "court_id": court, "client": "Сидоров О.П.",
                        "parties": "Истец: Сидоров Олег Павлович; Ответчик: ООО «Ромашка»; "
                                   "Третье лицо: Государственная инспекция труда в г. Москве", "monitored": 0})
    return db, cid


def test_import_and_requirements(tmp_path, monkeypatch):
    db, cid = _db(tmp_path, monkeypatch)
    c = db.case(cid)
    assert P.import_from_case(db, c) == 3 and P.import_from_case(db, c) == 0
    ps = {p["role"]: p for p in P.items(db, cid)}
    ist = ps["Истец"]
    assert ist["is_client"] == 0 and ist["kind"] == "person" and ist["first_name"] == "Олег"
    assert "Дата рождения" in P.missing(ist)
    P.save(db, cid, {"birth_date": "01.02.1980", "birth_place": "г. Москва", "reg_address": "г. Москва, ул. Тестовая, д. 1",
                     "snils": "112-233-445 95"}, pid=ist["id"])
    assert P.missing(P.get(db, ist["id"])) == []
    otv = ps["Ответчик"]
    assert otv["kind"] == "org" and P.missing(otv) == ["Адрес"]      # ИНН и ОГРН ответчика — если известны
    assert ps["Третье лицо"]["kind"] == "gov"
    P.save(db, cid, {"inn": "7707083894", "ogrn": "1027700132195"}, pid=otv["id"])
    assert P.problems(P.get(db, otv["id"])) == ["ИНН: неверное число цифр или контрольная сумма"]
    assert P.check_inn("7707083893") and P.check_snils("11223344595") and P.check_ogrn("1027700132195")


def test_shapka_docx(tmp_path, monkeypatch):
    from docx import Document
    db, cid = _db(tmp_path, monkeypatch)
    P.import_from_case(db, db.case(cid))
    db.set_setting("rep_name", "Данченко Александр Васильевич"); db.set_setting("rep_address", "г. Красногорск")
    path = P.save_shapka(db, db.case(cid), tmp_path / "Shapka.docx")
    doc = Document(str(path))
    t = doc.tables[0]
    rows = [(r.cells[0].text, r.cells[1].text) for r in t.rows]
    assert rows[0][1].startswith("Люберецкий")
    assert ("Истец:", "Сидоров Олег Павлович") in rows and ("Дата рождения:", P.NO_DATA) in rows
    assert ("Представитель истца:", "Данченко Александр Васильевич") in rows
    assert ("Ответчик:", "ООО «Ромашка»") in rows and ("ИНН:", P.NO_DATA) in rows
    assert not any(l == "Место работы:" for l, _v in rows)            # необязательная строка без значения не выводится
    assert "w:tblBorders" in t._tbl.xml and 'w:val="none"' in t._tbl.xml
    assert doc.paragraphs[-1].text == "ИСКОВОЕ ЗАЯВЛЕНИЕ"


def test_mcp_tools(tmp_path, monkeypatch):
    db, cid = _db(tmp_path, monkeypatch)
    tools = {t[0]: t[3] for t in M.TOOLS}
    r = tools["case_parties"](db, {"case_id": cid, "import_from_site": True})
    assert len(r["parties"]) == 3 and r["parties"][0]["missing_required"]
    r2 = tools["set_party"](db, {"case_id": cid, "fields": {"role": "Ответчик", "kind": "person", "last_name": "Петров",
                                                            "first_name": "Пётр", "reg_address": "г. Москва"}})
    assert r2["missing_required"] == [] and r2["name"] == "Петров Пётр"
    assert P.mos_applicant(db, db.case(cid)) is None  # импорт не выбирает заявителя сам
    claimant = next(p for p in P.items(db, cid) if p["role"] == "Истец")
    P.save(db, cid, {"is_client": 1}, pid=claimant["id"])
    app = P.mos_applicant(db, db.case(cid))
    assert app["last"] == "Сидоров" and app["applicant_type"] == "Физическое лицо"


def test_window(tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    db, cid = _db(tmp_path, monkeypatch)
    from courtmon.ui_case_parties import PartiesWindow
    w = PartiesWindow(db, cid)
    assert w.list.count() == 3                       # участники загружены из сведений суда при первом открытии
    w.list.setCurrentRow(0)
    w.edits["birth_date"].setText("01.02.1980"); w._changed()
    w.save(quiet=True)
    assert P.items(db, cid)[0]["birth_date"] == "01.02.1980"
    w.add("Представитель")
    assert w.list.count() == 4
    w.close(); app.processEvents()
