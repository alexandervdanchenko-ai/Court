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
    dlg.setWindowModality(Qt.NonModal)
    dlg.setModal(False)
    dlg.setWindowFlags(dlg.windowFlags() | Qt.Window | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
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
