"""Журнал изменений: фильтр по видам изменений (несколько видов, выбор запоминается), сбои проверки скрыты по умолчанию."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _tab(tmp_path):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from courtmon.db import Database
    db = Database(tmp_path / "t.db")
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    cid = db.conn.execute("INSERT INTO cases(category, court_id, number, monitored) VALUES ('Гражданское', ?, '2-1/2026', 1)",
                          (court,)).lastrowid
    db.conn.commit()
    for kind, text in (("Сбой проверки", "сайт недоступен"), ("Проверка восстановлена", "связь есть"),
                       ("Дата заседания", "перенесено на 20.10.2026"), ("Судебный акт", "решение"),
                       ("Назначено заседание", "10.11.2026")):
        db.add_change(cid, f"{kind}: {text}", kind)
    from courtmon.ui_main import ChangesTab
    return db, ChangesTab(db)


def kinds_shown(tab):
    return sorted(tab.table.item(r, 4).text() for r in range(tab.table.rowCount()))


def test_failures_hidden_by_default(tmp_path):
    db, tab = _tab(tmp_path)
    assert kinds_shown(tab) == ["Дата заседания", "Назначено заседание", "Судебный акт"]
    assert "скрыто записей: 2" in tab.hidden_note.text()


def test_filter_only_hearing_date_and_persist(tmp_path):
    from courtmon.ui_main import ChangesTab
    db, tab = _tab(tmp_path)
    tab.set_hidden_kinds(set(tab._all_kinds()) - {"Дата заседания"})
    assert kinds_shown(tab) == ["Дата заседания"]
    assert ChangesTab(db).hidden_kinds() == tab.hidden_kinds()          # выбор запоминается
    tab.set_hidden_kinds(set())
    assert len(kinds_shown(tab)) == 5 and tab.kind_btn.text() == "все"
    tab._fill_kind_menu()
    assert len(tab.kind_menu.actions()) > 10
    tab._toggle_kind("Судебный акт", False)
    assert "Судебный акт" not in kinds_shown(tab)
