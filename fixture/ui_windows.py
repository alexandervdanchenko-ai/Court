"""Немодальные вспомогательные окна.

Карточка дела, поиск, журнал событий, справочник и другие окна открываются как самостоятельные окна: пока одно
открыто, можно пользоваться главным окном и любыми другими окнами программы (копировать сведения из одного окна
в другое, смотреть телефон суда при открытой карточке дела, входить в ГАС «Правосудие» или личный кабинет
mos-gorsud.ru). Результат окна («Сохранить», «Добавить») обрабатывается по сигналу, а не ожиданием закрытия.
"""
from PySide6.QtCore import Qt, QTimer

_open = set()        # ссылки на открытые окна (чтобы окно не было уничтожено сборщиком мусора Python)
_by_key = {}         # ключ -> окно: повторный вызов выводит уже открытое окно на передний план


def _alive(w):
    try:
        w.isVisible()
        return True
    except RuntimeError:       # объект Qt уже удалён
        return False


def raise_window(w):
    if w.isMinimized():
        w.showNormal()
    w.show(); w.raise_(); w.activateWindow()
    return w


def make_free(dlg):
    """Немодальное окно, которое разворачивается во весь экран и растягивается во все стороны: кнопки «Свернуть» и
    «Развернуть», уголок изменения размера, без фиксированного размера по содержимому."""
    from PySide6.QtWidgets import QDialog, QLayout
    dlg.setWindowModality(Qt.NonModal)
    if isinstance(dlg, QDialog):
        dlg.setModal(False)
        dlg.setSizeGripEnabled(True)
    dlg.setWindowFlags(dlg.windowFlags() | Qt.Window | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
    lay = dlg.layout()
    if lay is not None and lay.sizeConstraint() in (QLayout.SetFixedSize, QLayout.SetMinAndMaxSize,
                                                    QLayout.SetMaximumSize):
        lay.setSizeConstraint(QLayout.SetDefaultConstraint)
    dlg.setMaximumSize(16777215, 16777215)
    return dlg


def show_info(parent, title, text, selectable=True):
    """Немодальное сообщение (не мешает работать с другими окнами)."""
    if len(text) > 200 or any(len(word) > 80 for word in text.split()):
        from PySide6.QtGui import QTextOption
        from PySide6.QtWidgets import QDialog, QVBoxLayout, QPlainTextEdit, QDialogButtonBox
        from .ui_common import fit_to_screen
        msg = QDialog(parent); msg.setWindowTitle(title)
        layout = QVBoxLayout(msg)
        body = QPlainTextEdit(); body.setReadOnly(True)
        body.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        body.setPlainText(text)
        if not selectable:
            body.setTextInteractionFlags(Qt.NoTextInteraction)
        layout.addWidget(body, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("Закрыть")
        buttons.rejected.connect(msg.reject)
        layout.addWidget(buttons)
        make_free(msg)
        fit_to_screen(msg, 620, 340)
        msg.setAttribute(Qt.WA_DeleteOnClose)
        _open.add(msg)
        msg.finished.connect(lambda *_: _open.discard(msg))
        msg.show()
        return msg
    from PySide6.QtWidgets import QMessageBox
    msg = QMessageBox(parent); msg.setWindowTitle(title); msg.setTextFormat(Qt.PlainText); msg.setText(text)
    msg.setIcon(QMessageBox.Information)
    if selectable:
        msg.setTextInteractionFlags(Qt.TextSelectableByMouse)
    msg.setWindowModality(Qt.NonModal); msg.setModal(False)
    msg.setAttribute(Qt.WA_DeleteOnClose)
    msg.show()
    _open.add(msg)
    msg.finished.connect(lambda *_: _open.discard(msg))
    return msg


def show_window(dlg, on_accept=None, on_close=None, key=None):
    """Показывает диалог как самостоятельное немодальное окно.
    on_accept(dlg) — при подтверждении (accept); on_close(dlg) — при любом закрытии;
    key — если окно с таким ключом уже открыто, оно выводится на передний план, а новое не создаётся."""
    if key is not None:
        old = _by_key.get(key)
        if old is not None and _alive(old) and old.isVisible():
            dlg.deleteLater()
            return raise_window(old)
    try:     # строки кнопок переносятся — окно помещается на экран ноутбука
        from .ui_common import wrap_rows
        wrap_rows(dlg)
    except Exception:  # noqa
        pass
    make_free(dlg)
    from .ui_common import fit_to_screen
    size = dlg.size() if dlg.testAttribute(Qt.WA_Resized) else None
    fit_to_screen(dlg, size.width() if size else None, size.height() if size else None)
    _open.add(dlg)
    if key is not None:
        _by_key[key] = dlg
    if on_accept is not None:
        dlg.accepted.connect(lambda: on_accept(dlg))

    def finished(*_):
        if on_close is not None:
            on_close(dlg)
        _open.discard(dlg)
        if key is not None and _by_key.get(key) is dlg:
            _by_key.pop(key, None)
        dlg.deleteLater()
    # accepted испускается после finished, поэтому закрытие обрабатывается в следующем цикле событий
    dlg.finished.connect(lambda *_: QTimer.singleShot(0, finished))
    return raise_window(dlg)


def open_windows():
    return [w for w in _open if _alive(w) and w.isVisible()]
