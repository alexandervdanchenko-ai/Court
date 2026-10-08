"""Окно обновления программы."""
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton,
                               QTextEdit, QVBoxLayout)

from . import __version__, updater


class _Loader(QObject):
    progress = Signal(int, int)
    done = Signal(object, str)

    def run(self, info, token):
        def work():
            try:
                path = updater.download(info, token, lambda d, t: self.progress.emit(d, t))
                self.done.emit(path, "")
            except Exception as ex:  # noqa
                self.done.emit(None, str(ex))
        threading.Thread(target=work, daemon=True).start()


class UpdateDialog(QDialog):
    def __init__(self, info, token, parent=None):
        super().__init__(parent)
        self.info, self.token = info, token
        self.setWindowTitle("Обновление программы")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"<b>Доступна новая версия {info['version']} (сборка {info['build']}).</b><br>"
                             f"Установлена: {__version__} (сборка {updater.current_build() or 'неизвестна'})."))
        notes = QTextEdit(); notes.setReadOnly(True); notes.setPlainText(info["notes"] or "Описание изменений отсутствует.")
        notes.setMaximumHeight(120); lay.addWidget(notes)
        lay.addWidget(QLabel("Данные программы (база, папки дел, настройки) при обновлении сохраняются. "
                             "После загрузки программа перезапустится автоматически."))
        self.bar = QProgressBar(); self.bar.setVisible(False); lay.addWidget(self.bar)
        self.go = QPushButton("Обновить сейчас"); self.go.clicked.connect(self.start)
        later = QPushButton("Позже"); later.clicked.connect(self.reject)
        h = QHBoxLayout(); h.addStretch(); h.addWidget(self.go); h.addWidget(later); lay.addLayout(h)
        self.loader = _Loader(); self.loader.progress.connect(self._progress); self.loader.done.connect(self._done)
        for lbl in self.findChildren(QLabel):
            lbl.setWordWrap(True)
        self.resize(520, 330)

    def start(self):
        if not updater.is_frozen():
            QMessageBox.information(self, "Обновление", "Программа запущена не из файла CourtMonitor.exe; "
                                    "установка обновления недоступна.")
            return
        self.go.setEnabled(False); self.bar.setVisible(True); self.bar.setRange(0, 0)
        self.loader.run(self.info, self.token)

    def _progress(self, done, total):
        if total:
            self.bar.setRange(0, total); self.bar.setValue(done)

    def _done(self, path, err):
        if path is None:
            self.go.setEnabled(True); self.bar.setVisible(False)
            QMessageBox.warning(self, "Обновление", f"Не удалось загрузить обновление: {err}")
            return
        try:
            updater.install_and_restart(path)
        except updater.UpdateError as ex:
            QMessageBox.warning(self, "Обновление", str(ex))
            self.go.setEnabled(True)
            return
        self.accept()
        w = self.parent().window() if self.parent() else None
        if w is not None and hasattr(w, "quit_app"):
            w.quit_app()
        else:
            QApplication.quit()


def check_now(parent, db, silent_if_latest=False):
    """Ручная проверка обновлений (кнопка). Возвращает True, если найдено обновление."""
    token = db.get_setting("gh_token", "")
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        info = updater.latest(token)
    except updater.UpdateError as ex:
        QApplication.restoreOverrideCursor()
        if not silent_if_latest:
            QMessageBox.warning(parent, "Проверка обновлений", str(ex))
        return False
    QApplication.restoreOverrideCursor()
    if info["build"] > updater.current_build():
        from .ui_windows import show_window
        show_window(UpdateDialog(info, token, parent), key=("update",))
        return True
    if not silent_if_latest:
        QMessageBox.information(parent, "Проверка обновлений",
                                f"Установлена последняя версия: {__version__} (сборка {updater.current_build() or info['build']}).")
    return False
