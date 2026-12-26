"""Горячие клавиши: без F1–F12, без повторов, подсказки на кнопках, Ctrl+E — карточка на вкладке редактирования."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from courtmon import hotkeys as HK


def test_no_function_keys_and_no_duplicates():
    keys = [k for k, *_ in HK.CASES] + [k for k, _ in HK.CASE_DIALOG] + [k for k, _ in HK.MAIN]
    assert not [k for k in keys if any(f"F{i}" == part for i in range(1, 13) for part in k.replace("+", " ").split())]
    cases = [k for k, *_ in HK.CASES]
    assert len(cases) == len(set(cases))
    assert HK.with_key("Добавить дело", "Ctrl+N") == "Добавить дело (Ctrl+N)"
    assert HK.with_key(HK.with_key("Добавить дело", "Ctrl+N"), "Ctrl+N") == "Добавить дело (Ctrl+N)"


def test_main_window_hints_and_edit_shortcut(tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QShortcut
    from PySide6.QtWidgets import QApplication, QToolBar
    app = QApplication.instance() or QApplication([])
    from courtmon import paths
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    from courtmon.db import Database
    from courtmon.service import Service
    from courtmon.ui_main import CasesTab
    from courtmon import ui_windows
    db = Database(tmp_path / "t.db")
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    db.conn.execute("INSERT INTO cases(category, court_id, number, client, monitored) VALUES ('Гражданское', ?, '2-77/2026', 'Иванов', 1)", (court,))
    db.conn.commit()
    svc = Service(db)
    tab = CasesTab(db, svc)
    tab.show()
    tips = {a.text(): a.toolTip() for tb in tab.findChildren(QToolBar) for a in tb.actions() if a.text()}
    assert tips["Добавить дело"].endswith("(Ctrl+N)") and tips["Изменить"].endswith("(Ctrl+E)")
    assert tips["Проверить выбранное"].endswith("(Ctrl+R)")
    keys = {sc.key().toString() for sc in tab.findChildren(QShortcut)}
    assert {"Ctrl+E", "Ctrl+R", "Ctrl+N", "Ctrl+F", "Ctrl+T"} <= keys and "F5" not in keys
    # Enter в строке поиска при одном найденном деле — карточка дела
    tab.filter.setText("2-77"); app.processEvents()
    tab._filter_enter(); app.processEvents()
    wins = [w for w in ui_windows.open_windows() if w.windowTitle() == "Карточка дела"]
    assert wins
    wins[0].close(); app.processEvents()
    # Ctrl+E — сразу вкладка редактирования
    tab.table.selectRow(tab._visible_case_rows()[0])
    tab.edit_case_form(); app.processEvents()
    w = [w for w in ui_windows.open_windows() if w.windowTitle() == "Карточка дела"][0]
    assert w.tabs.currentIndex() == 1 and w.tabs.tabToolTip(1) == "Карточка (редактирование) (Ctrl+2)"
    assert w.findChild(type(w.fetch_btn), None) is not None and "Ctrl+Shift+R" in w.fetch_btn.toolTip()
    w.close(); svc.timer.stop(); tab.close()
    assert "Ctrl+E" in HK.help_html()
