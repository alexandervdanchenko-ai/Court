"""Regression tests for three critical desktop dialogs at constrained screen sizes.

Run the portable suite repeatedly with QT_SCALE_FACTOR=1, 1.5, 2 and
QT_QPA_PLATFORM=offscreen. No court calls, login service, or real case data.
"""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


class _SyntheticDB:
    def get_setting(self, key, default=None):
        return default

    def courts(self):
        return []


def _frame_and_actions(dialog, name, *buttons):
    from PySide6.QtWidgets import QScrollArea
    assert dialog.screen().availableGeometry().contains(dialog.frameGeometry())
    body = dialog.findChild(QScrollArea, name)
    assert body is not None
    assert body.horizontalScrollBar().maximum() == 0
    for button in buttons:
        assert button.isVisibleTo(dialog)
        assert button.parentWidget().rect().contains(button.geometry())


def test_lock_window_adapts_without_loosening_lock(app, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from courtmon.ui_license import LockDialog, LIC
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(LIC, "block_details", lambda _: {
        "reason_text": "Недоступен " * 300 + "https://example.invalid/" + "a" * 5000,
        "firm": "Синтетическая фирма", "paid_until": "",
    })
    monkeypatch.setattr(LIC, "server_url", lambda _: "https://example.invalid")
    monkeypatch.setattr(LIC, "hard_locked", lambda _: True)
    monkeypatch.setattr(LIC, "desktop_login", lambda *_: (False, "Причина " * 1000))
    parent = QWidget()
    dlg = LockDialog(_SyntheticDB(), parent)
    dlg._account_timer.stop()
    dlg.show()
    app.processEvents()
    try:
        _frame_and_actions(dlg, "lockContentScroll", dlg.b_quit, dlg.b_support)
        assert dlg.isModal()
        size = dlg.size()
        dlg.form.email.setText("test@example.invalid")
        dlg.form.key.setText("synthetic password")
        dlg.form.activate()
        app.processEvents()
        assert dlg.form.key.text() == ""
        assert dlg.form.result.text().startswith("✖ Причина")
        assert dlg.result() != dlg.DialogCode.Accepted
        assert dlg.size() == size
    finally:
        dlg.close()
        parent.close()
        app.processEvents()


def test_support_preview_actions_remain_visible(app):
    from courtmon.ui_personal_diagnostics import SupportReportDialog
    dlg = SupportReportDialog(_SyntheticDB())
    dlg.show()
    app.processEvents()
    try:
        _frame_and_actions(dlg, "supportContentScroll",
                           dlg.send_button, dlg.mail_button, dlg.close_button)
        assert dlg.isModal()
        assert not dlg.send_button.isEnabled() and not dlg.mail_button.isEnabled()
        assert dlg.payload.isReadOnly()
        size = dlg.size()
        dlg.status.setText("Ошибка " + "А" * 10000)
        app.processEvents()
        assert dlg.size() == size
        _frame_and_actions(dlg, "supportContentScroll",
                           dlg.send_button, dlg.mail_button, dlg.close_button)
    finally:
        dlg.close()
        app.processEvents()


def test_search_dates_compact_and_add_action_visible(app):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QPushButton
    from courtmon.ui_check import SearchDialog
    from courtmon.ui_windows import show_window
    dlg = SearchDialog(_SyntheticDB())
    show_window(dlg)
    app.processEvents()
    try:
        add = next(b for b in dlg.findChildren(QPushButton) if "Добавить выбранное" in b.text())
        _frame_and_actions(dlg, "searchContentScroll", add)
        assert dlg.windowModality() == Qt.NonModal
        assert max(dlg.date_from.maximumWidth(), dlg.date_to.maximumWidth()) < 220
        size = dlg.size()
        dlg.status.setText("Проверка " + "А" * 10000)
        app.processEvents()
        assert dlg.size() == size
        _frame_and_actions(dlg, "searchContentScroll", add)
    finally:
        dlg.close()
        app.processEvents()
