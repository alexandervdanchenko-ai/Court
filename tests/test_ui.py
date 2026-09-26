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
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: print("ПРЕДУПРЕЖДЕНИЕ:", a[1:3])))
    monkeypatch.setattr(QMessageBox, "critical", staticmethod(lambda *a, **k: print("ОШИБКА:", a[1:3])))
    from PySide6.QtWidgets import QDialog
    monkeypatch.setattr(QDialog, "exec", lambda self, *a: print("ОКНО:", self.windowTitle()) or 0)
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
        w.set_theme(other); app.processEvents()
        w.settings_tab.theme.setCurrentIndex(w.settings_tab.theme.findData(key))
        w.settings_tab.save(); app.processEvents()
        w.svc.timer.stop(); w.tray.hide(); w.close(); w.deleteLater(); app.processEvents()
