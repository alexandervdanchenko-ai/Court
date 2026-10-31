"""Дымовая проверка окна программы: запуск во всех вариантах оформления и смена оформления.
Выполняется и на Windows (при сборке), где проявляются ошибки, не видимые на других системах."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_all_themes_start_and_switch(app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from courtmon import paths, theme
    from courtmon.db import Database
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.No))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    problems = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: problems.append(("предупреждение", a[1:3]))))
    monkeypatch.setattr(QMessageBox, "critical", staticmethod(lambda *a, **k: problems.append(("ошибка", a[1:3]))))
    from PySide6.QtWidgets import QDialog
    monkeypatch.setattr(QDialog, "exec", lambda self, *a: problems.append(("окно", self.windowTitle())) or 0)
    import sys
    import traceback
    monkeypatch.setattr(sys, "excepthook", lambda t, e, tb: problems.append(
        ("исключение", "".join(traceback.format_exception(t, e, tb)))))
    from courtmon import service
    monkeypatch.setattr(service, "set_autostart", lambda on: None, raising=False)
    import courtmon.ui_settings as us
    monkeypatch.setattr(us, "set_autostart", lambda on: None, raising=False)
    db = Database(tmp_path / "t.db")
    db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-1/2026", "monitored": 1})
    from courtmon.ui_main import MainWindow
    keys = [k for k, _t in theme.choices()]
    for key in keys:
        print("оформление:", key, flush=True)
        db.set_setting("theme", key)
        theme.apply(app, key)
        w = MainWindow(db)
        w.show(); app.processEvents()
        for i in range(w.tabs.count()):
            w.tabs.setCurrentIndex(i); app.processEvents()
        other = keys[(keys.index(key) + 1) % len(keys)]
        from courtmon.ui_case_dialog import CaseDialog
        dlg = CaseDialog(db, db.cases()[0], w); dlg.show(); app.processEvents(); dlg.close()
        w.set_theme(other); app.processEvents()
        w.settings_tab.theme.setCurrentIndex(w.settings_tab.theme.findData(key))
        w.settings_tab.save(); app.processEvents()
        w.svc.timer.stop(); w.tray.hide(); w.close(); w.deleteLater(); app.processEvents()
        # processEvents не выполняет отложенное удаление — без этого закрытые окна копятся и каждое следующее
        # применение оформления перерисовывает их все
        from PySide6.QtCore import QEvent
        app.sendPostedEvents(None, QEvent.DeferredDelete); app.processEvents()
    assert not problems, "\n".join(f"{k}: {v}" for k, v in problems)


def test_gas_background_tasks_do_not_use_database(app, tmp_path, monkeypatch):
    """Фоновые задачи ГАС не должны обращаться к базе, открытой в основном потоке (ошибка SQLite о потоках)."""
    import threading
    import time
    from courtmon import gas, paths
    from courtmon.db import Database
    from courtmon.service import Service
    from courtmon.ui_gas import GasTab
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    db = Database(tmp_path / "t.db")
    db.set_setting("esia_login", "user@example.ru"); db.set_setting("esia_password", "pw")
    seen = {}

    def fake_open(arg, cfg=None, status=None):
        seen["arg"], seen["thread"] = arg, threading.current_thread() is not threading.main_thread()
        seen["cfg"] = cfg
        status("проверка")                    # текст о ходе входа из фоновой задачи
        gas.chrome(arg)                       # не должно обращаться к базе
        return None
    monkeypatch.setattr(gas, "open_site", fake_open)
    tab = GasTab(db, Service(db))
    tab.open_site()
    for _ in range(50):
        app.processEvents(); time.sleep(0.05)
        if "arg" in seen and tab.open_btn.isEnabled():
            break
    assert isinstance(seen["arg"], int) and seen["thread"]
    assert seen["cfg"]["method"] == "password" and seen["cfg"]["login"] == "user@example.ru"
    assert "Не удалось" not in tab.state.text() and tab.open_btn.isEnabled()
    tab.svc.timer.stop()


def test_auxiliary_windows_are_modeless(app, tmp_path, monkeypatch):
    """Вспомогательные окна не блокируют главное и друг друга: карточка дела, справочник, журнал, поиск открыты
    одновременно; «Сохранить» в карточке сохраняет дело; повторное открытие карточки того же дела не создаёт копию."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QDialog
    from courtmon import paths, ui_windows
    from courtmon.db import Database
    from courtmon.ui_main import MainWindow
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    for name in ("question", "information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.No))
    monkeypatch.setattr(QDialog, "exec", lambda self, *a: (_ for _ in ()).throw(AssertionError(f"модальное окно: {self.windowTitle()}")))
    db = Database(tmp_path / "t.db")
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-1/2026", "client": "Иванов", "monitored": 0,
                        "court_id": court})
    w = MainWindow(db); w.show(); app.processEvents()
    tab = w.cases_tab
    tab.refresh(); tab.table.selectRow(0); app.processEvents()
    tab.edit_case(); tab.show_events(); tab.search_cases(); tab.phonebook(); app.processEvents()
    wins = ui_windows.open_windows()
    assert len(wins) == 3 and all(x.windowModality() == Qt.NonModal and not x.isModal() for x in wins)
    assert QApplication.activeModalWidget() is None
    tab.edit_case(); app.processEvents()                       # то же дело — то же окно
    cards = [x for x in ui_windows.open_windows() if x.__class__.__name__ == "CaseDialog"]
    assert len(cards) == 1
    card = cards[0]
    card.client.setText("Петров")
    card._accept(); app.processEvents(); app.processEvents()
    assert db.case(cid)["client"] == "Петров"
    assert card not in ui_windows.open_windows()
    for x in ui_windows.open_windows():
        x.close()
    w.svc.timer.stop(); w.tray.hide(); w.close(); w.deleteLater(); app.processEvents()


def test_settings_subtabs_blocks_and_notify(app, tmp_path, monkeypatch):
    """Окно настроек открывается с подвкладками; блоки функций и уведомления по типам сохраняются."""
    from PySide6.QtWidgets import QMessageBox, QTabWidget
    from courtmon import paths, service
    from courtmon import blocks as BLK
    from courtmon.db import Database
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    import courtmon.ui_settings as us
    monkeypatch.setattr(us, "set_autostart", lambda on: None, raising=False)
    monkeypatch.setattr(service, "set_autostart", lambda on: None, raising=False)
    db = Database(tmp_path / "t.db")
    svc = service.Service(db); svc.timer.stop()
    st = us.SettingsTab(db, svc)
    # подвкладки созданы и покрывают все заявленные разделы
    assert isinstance(st.subtabs, QTabWidget)
    titles = [st.subtabs.tabText(i) for i in range(st.subtabs.count())]
    assert titles == [t for _k, t in us.SETTINGS_PAGES]
    # все блоки по умолчанию включены
    assert all(BLK.block_enabled(db, n) for n in BLK.NAMES)
    assert set(st.block_checks) == set(BLK.NAMES)
    # уведомления: по умолчанию служебные выключены, обычные включены
    from courtmon.bot_views import notify_send, NOTIFY_KINDS, SERVICE_KINDS
    assert notify_send(db, "Судебный акт") is True
    assert notify_send(db, "Ошибка") is False
    assert set(SERVICE_KINDS) <= set(NOTIFY_KINDS)
    # отключаем блок синхронизации и включаем уведомления об ошибках, сохраняем
    st.block_checks["sync"].setChecked(False)
    cb, combo = st.notify_rows["Ошибка"]
    cb.setChecked(True)
    st.save(); app.processEvents()
    assert BLK.block_enabled(db, "sync") is False
    assert notify_send(db, "Ошибка") is True
    svc.deleteLater(); app.processEvents()


def test_toolbar_buttons_are_icons_with_tooltips(app, tmp_path, monkeypatch):
    """Кнопки на панели действий главного окна показываются значками, у каждой - непустая подсказка;
    переключатель «подписи у кнопок» меняет вид панели (значки / значки с текстом)."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QToolBar
    from courtmon import paths, theme
    from courtmon.db import Database
    from courtmon.ui_main import MainWindow
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    db = Database(tmp_path / "t.db")
    db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-1/2026", "monitored": 1})

    def toolbars(w):
        return w.cases_tab.findChildren(QToolBar)

    # по умолчанию подписи у кнопок сохраняются (вид как раньше): значки с текстом
    db.set_setting("theme", "standard"); theme.apply(app, "standard")
    w = MainWindow(db); w.show(); app.processEvents()
    tbs = toolbars(w)
    assert tbs, "на вкладке «Дела» нет панели действий"
    checked = 0
    for tb in tbs:
        assert tb.toolButtonStyle() == Qt.ToolButtonTextBesideIcon
        for a in tb.actions():
            if a.isSeparator() or not a.text():
                continue
            wdg = tb.widgetForAction(a)
            assert not a.icon().isNull(), f"нет значка у кнопки: {a.text()}"
            assert (wdg.toolTip() or a.toolTip()).strip(), f"нет подсказки у кнопки: {a.text()}"
            checked += 1
    assert checked >= 10, f"проверено слишком мало кнопок: {checked}"
    w.svc.timer.stop(); w.tray.hide(); w._quit = True; w.close(); w.deleteLater(); app.processEvents()

    # режим «только значки»: подписи убраны, значки и подсказки остаются
    db.set_setting("toolbar_labels", "0")
    w = MainWindow(db); w.show(); app.processEvents()
    for tb in toolbars(w):
        assert tb.toolButtonStyle() == Qt.ToolButtonIconOnly
    w.svc.timer.stop(); w.tray.hide(); w._quit = True; w.close(); w.deleteLater(); app.processEvents()


def test_main_window_fits_screen_and_maximizes(app, tmp_path, monkeypatch):
    """Главное окно не шире экрана ноутбука (строки кнопок переносятся), размер не ограничен сверху,
    при первом запуске окно развёрнуто, положение и размер сохраняются между запусками."""
    from PySide6.QtCore import Qt
    from courtmon import paths, theme
    from courtmon.db import Database
    from courtmon.ui_main import MainWindow
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    db = Database(tmp_path / "t.db")
    for key in ("brand", "standard"):
        db.set_setting("theme", key); theme.apply(app, key)
        for k in ("main_geometry", "main_maximized"):
            db.conn.execute("DELETE FROM settings WHERE key = ?", (k,))
        w = MainWindow(db); w.show(); app.processEvents()
        assert w.isMaximized()
        assert w.minimumSizeHint().width() <= 1000, w.minimumSizeHint()
        for i in range(w.tabs.count()):
            assert w.tabs.widget(i).minimumSizeHint().width() <= 1000, w.tabs.tabText(i)
        assert w.maximumSize().width() > 10000 and w.maximumSize().height() > 10000
        w.showNormal(); w.resize(700, 520); app.processEvents()
        w._save_window()
        assert db.get_setting("main_maximized") == "0"
        w.svc.timer.stop(); w.tray.hide(); w._quit = True; w.deleteLater(); app.processEvents()
        w = MainWindow(db); w.show(); app.processEvents()
        assert not w.isMaximized() and w.width() <= max(700, w.minimumSizeHint().width()) < 1000
        w.svc.timer.stop(); w.tray.hide(); w._quit = True; w.deleteLater(); app.processEvents()
