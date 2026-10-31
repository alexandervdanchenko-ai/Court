"""Группировка дел по доверителям и по группам пользователя (данные вымышлены)."""
import os

import pytest

from courtmon import groups as G
from courtmon.db import Database

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _db(tmp_path):
    db = Database(tmp_path / "t.db")
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    ids = [db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": n, "client": cl, "court_id": court,
                         "monitored": 0})
           for n, cl in (("2-1/2026", "Сидоров"), ("33-2/2026", "Сидоров О.П."), ("2-3/2026", "ООО «Ромашка»"),
                         ("2-4/2026", ""), ("2-5/2026", "сидоров"))]
    return db, ids


def test_client_key():
    assert G.client_key("Сидоров О.П.") == G.client_key("сидоров о. п.") == G.client_key("Сидоров Олег Петрович")
    assert G.client_key("Сидоров") == "сидоров"           # фамилия без инициалов сводится к доверителю в by_client
    assert G.client_key("Ёлкин") == G.client_key("елкин")
    assert G.client_key("ООО «Ромашка»") != G.client_key("ООО «Лютик»")


def test_by_client_and_by_group(tmp_path):
    db, ids = _db(tmp_path)
    parts = G.by_client(db.cases())
    titles = [(t, len(items)) for _k, t, items in parts]
    assert titles == [("ООО «Ромашка»", 1), ("Сидоров", 3), (G.NO_CLIENT, 1)]
    gid = db.add_group("Трудовые споры")
    empty = db.add_group("Банкротство")
    db.add_to_group(gid, [ids[0], ids[2]]); db.add_to_group(gid, [ids[0]])     # повтор не дублирует
    other = db.add_group("Срочное"); db.add_to_group(other, [ids[0]])
    gm = db.groups_by_case()
    assert [n for _i, n in gm[ids[0]]] == ["Срочное", "Трудовые споры"]
    parts = G.by_group(db.cases(), gm, [(g["id"], g["name"]) for g in db.case_groups()])
    got = {t: sorted(c["id"] for c in items) for _k, t, items in parts}
    assert got == {"Банкротство": [], "Срочное": [ids[0]], "Трудовые споры": [ids[0], ids[2]],
                   G.NO_GROUP: [ids[1], ids[3], ids[4]]}
    assert [t for _k, t, _i in parts][-1] == G.NO_GROUP
    db.remove_from_group(gid, [ids[0]])
    db.delete_case(ids[2])
    assert {g["name"]: g["n"] for g in db.case_groups()} == {"Банкротство": 0, "Срочное": 1, "Трудовые споры": 0}
    db.rename_group(empty, "Банкротство работодателей")
    db.delete_group(other)
    assert [g["name"] for g in db.case_groups()] == ["Банкротство работодателей", "Трудовые споры"]
    assert db.case(ids[0]) is not None                                     # дела при удалении группы остаются


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_cases_tab_grouping(app, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    from courtmon import paths
    from courtmon.service import Service
    from courtmon.ui_main import CasesTab
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    db, ids = _db(tmp_path)
    db.set_setting("cases_state_filter", "all")
    tab = CasesTab(db, Service(db))
    heads = lambda: [tab.table.item(r, 0).text() for r in range(tab.table.rowCount()) if tab._group_key_at(r)]
    assert heads() == [] and tab.table.rowCount() == 5
    tab.group_f.setCurrentIndex(tab.group_f.findData("client"))
    assert db.get_setting("cases_group_mode") == "client"
    h = heads()
    assert len(h) == 3 and "Сидоров — 3 дела" in h[1] and "ООО «Ромашка» — 1 дело" in h[0]
    assert tab.table.rowCount() == 8
    # заголовок группы — не дело: карточка не открывается, щелчок сворачивает группу
    r = next(r for r in range(tab.table.rowCount()) if "Сидоров" in (tab.table.item(r, 0).text()) and tab._group_key_at(r))
    tab.table.selectRow(r)
    assert tab.current_id() is None
    tab._cell_clicked(r, 0)
    hidden = [r for r in range(tab.table.rowCount()) if tab.table.isRowHidden(r)]
    assert len(hidden) == 3 and heads()[1].startswith("▸")
    assert tab.select_case(ids[1])                                  # поиск дела разворачивает группу
    assert not any(tab.table.isRowHidden(r) for r in range(tab.table.rowCount())) and tab.current_id() == ids[1]
    # новая группа из контекстного меню и режим «По группам дел»
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("Трудовые споры", True)))
    gid = tab.new_group([ids[1]])
    assert [c for c, _n in [(x, 0) for x in db.groups_by_case()]] == [ids[1]]
    tab.group_f.setCurrentIndex(tab.group_f.findData("group"))
    assert [x.split(" — ")[0].lstrip("▾▸ ") for x in heads()] == ["Трудовые споры", "Без группы"]
    tab.filter.setText("трудовые")                                  # поиск по названию группы
    assert [tab.table.item(r, 0).data(Qt.UserRole) for r in range(tab.table.rowCount()) if not tab._group_key_at(r)] == [ids[1]]
    tab.filter.clear()
    tab.delete_group(gid)
    assert db.case_groups() == [] and heads()[0].lstrip("▾ ").startswith("Без группы")
    tab.group_f.setCurrentIndex(tab.group_f.findData("none"))
    assert heads() == [] and tab.table.isSortingEnabled()


def test_client_variants_and_namesakes():
    cs = [{"id": i, "client": n} for i, n in enumerate(
        ["Данченко Александр Васильевич", "Данченко А.В.", "Брудно М.Г.", "Брудно К.А.", "Брудно", "Сычёва", "Сычёва Е.А"])]
    v = {x["key"]: x["names"] for x in G.variants(cs)}
    assert set(v) == {"данченко а в", "сычева е а"}                       # однофамильцы Брудно не сливаются
    parts = {t: len(items) for _k, t, items in G.by_client(cs)}
    assert parts.get("Брудно") == 1 and parts.get("Брудно М.Г.") == 1
