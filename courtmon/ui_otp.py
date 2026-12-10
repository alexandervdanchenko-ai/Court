"""Окно ввода одноразового кода Госуслуг (вход в ГАС «Правосудие» и личный кабинет mos-gorsud.ru).

Вход идёт в фоновом потоке (gas.login_loop). Когда Госуслуги просят код из приложения-аутентификатора, поток
вызывает otp_hook.ASKER: окно программы показывает поверх остальных небольшое окно с полем для кода, программа
сама вписывает код на странице Госуслуг. Кнопка «Ввести в браузере» - прежний путь (окно браузера на передний план).
Код никуда не сохраняется."""
import threading

from PySide6.QtCore import QObject, QRegularExpression, Qt, Signal, Slot
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit, QVBoxLayout

WAIT_S = 280            # дольше вход всё равно не ждёт (login_loop: 300 с на весь вход)


class CodeDialog(QDialog):
    def __init__(self, text, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Код подтверждения Госуслуг")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        lay = QVBoxLayout(self)
        lab = QLabel(text)
        lab.setWordWrap(True)
        lay.addWidget(lab)
        self.edit = QLineEdit()
        self.edit.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,8}"), self.edit))
        self.edit.setPlaceholderText("Например, 123456")
        self.edit.setMaxLength(8)
        f = self.edit.font()
        f.setPointSize(f.pointSize() + 6)
        f.setLetterSpacing(f.SpacingType.AbsoluteSpacing, 4)
        self.edit.setFont(f)
        self.edit.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.edit)
        box = QDialogButtonBox()
        self.ok = box.addButton("Ввести код", QDialogButtonBox.AcceptRole)
        box.addButton("Ввести в браузере", QDialogButtonBox.RejectRole)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self.ok.setEnabled(False)
        self.edit.textChanged.connect(lambda s: self.ok.setEnabled(len(s) >= 4))
        # шесть цифр - обычная длина кода: вставка или набор шести цифр сразу отправляет код
        self.edit.textChanged.connect(lambda s: self.accept() if len(s) == 6 else None)
        self.edit.setFocus()

    def code(self):
        return self.edit.text().strip()


class CodeAsker(QObject):
    """Мост между фоновым потоком входа и окном программы."""
    _ask = Signal(str, object)
    _close = Signal(object)

    def __init__(self, parent_window):
        super().__init__(parent_window)
        self._win = parent_window
        self._ask.connect(self._show, Qt.QueuedConnection)
        self._close.connect(self._close_dlg, Qt.QueuedConnection)

    @Slot(object)
    def _close_dlg(self, box):
        dlg = box.get("dlg")
        if dlg is not None and dlg.isVisible():
            dlg.done(QDialog.Rejected)

    @Slot(str, object)
    def _show(self, text, box):
        try:
            win = self._win
            if win is not None and win.isMinimized():
                win.showNormal()
            dlg = CodeDialog(text, win)
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
            box["dlg"] = dlg
            dlg.finished.connect(lambda r: self._done(box, dlg.code() if r == QDialog.Accepted else None))
        except Exception:  # noqa
            self._done(box, None)

    @staticmethod
    def _done(box, code):
        box["code"] = code
        box["ev"].set()

    def __call__(self, text, attempt=0):
        """Вызывается из фонового потока: показывает окно и ждёт ответа. Возвращает код или None."""
        if threading.current_thread() is threading.main_thread():
            dlg = CodeDialog(text, self._win)
            return dlg.code() if dlg.exec() == QDialog.Accepted else None
        box = {"ev": threading.Event(), "code": None}
        self._ask.emit(text, box)
        if not box["ev"].wait(WAIT_S):
            self._close.emit(box)            # закрыть окно в потоке окна
            return None
        return box["code"]


def install(window):
    """Подключить окно ввода кода в процессе окна программы."""
    from . import otp_hook
    asker = CodeAsker(window)
    otp_hook.ASKER = asker
    return asker
