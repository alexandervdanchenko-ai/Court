"""Окно «Установить приложение на iPhone» (через xtool): загрузка свежей сборки и запуск установщика."""
import sys

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton,
                               QVBoxLayout)

from . import iphone_xtool as X
from . import ui_jobs


class _Loader(QObject):
    progress = Signal(int, int)
    status = Signal(str)
    done = Signal(object, str)

    def run(self, token):
        def work():
            try:
                self.status.emit("Ищу последнюю сборку приложения в выпусках репозитория…")
                info = X.latest_ipa(token)
                self.status.emit(f"Загружаю сборку {info['build']} ({info['tag']})…")
                path = X.download_ipa(info, token, lambda d, t: self.progress.emit(d, t))
                self.done.emit((path, info), "")
            except Exception as ex:  # noqa
                self.done.emit(None, str(ex))
        ui_jobs.start(work, name="Загрузка приложения iPhone")


class IphoneInstallDialog(QDialog):
    def __init__(self, token, parent=None):
        super().__init__(parent)
        self.token = token
        self.setWindowTitle("Установить приложение на iPhone")
        lay = QVBoxLayout(self)
        text = QLabel(
            "<b>Приложение «Мониторинг дел» для iPhone</b> - без App Store, Mac и Sideloadly, через xtool.<br><br>"
            "Программа скачает свежую сборку приложения и откроет окно установщика (Windows спросит разрешение "
            "администратора). Установщик сам подготовит подсистему Linux (WSL), передачу iPhone по USB и xtool, "
            "затем подпишет приложение вашим Apple ID и установит его.<br><br>"
            "Перед началом подключите iPhone кабелем и разблокируйте экран. При первой установке понадобятся: "
            "нажать «Доверять» на iPhone, ввести Apple ID, пароль и код подтверждения (один раз).<br><br>"
            "Бесплатная подпись Apple действует 7 дней - затем нажмите эту кнопку снова; дела и настройки "
            "в приложении сохраняются. После первой установки подключите приложение к программе: "
            "«Подключить iPhone…» (QR-код).")
        text.setWordWrap(True)
        lay.addWidget(text)
        self.upd = QCheckBox("Обновить xtool до последней версии")
        lay.addWidget(self.upd)
        self.state = QLabel(""); self.state.setWordWrap(True); lay.addWidget(self.state)
        self.bar = QProgressBar(); self.bar.setVisible(False); lay.addWidget(self.bar)
        self.go = QPushButton("Установить"); self.go.clicked.connect(self.start)
        close = QPushButton("Закрыть"); close.clicked.connect(self.reject)
        h = QHBoxLayout(); h.addStretch(); h.addWidget(self.go); h.addWidget(close); lay.addLayout(h)
        self.loader = _Loader()
        self.loader.progress.connect(self._progress)
        self.loader.status.connect(self.state.setText)
        self.loader.done.connect(self._done)
        self.resize(560, 380)

    def start(self):
        if sys.platform != "win32":
            self.state.setText("Установщик через WSL/xtool доступен только в Windows.")
            self.go.setEnabled(False)
            return
        self.go.setEnabled(False)
        self.bar.setVisible(True); self.bar.setRange(0, 0)
        self.loader.run(self.token)

    def _progress(self, done, total):
        if total:
            self.bar.setRange(0, total); self.bar.setValue(done)

    def _done(self, res, err):
        self.bar.setVisible(False)
        if res is None:
            self.go.setEnabled(True)
            self.state.setText("")
            QMessageBox.warning(self, "Приложение для iPhone", err)
            return
        path, info = res
        try:
            ps1 = X.stage_scripts()
            started = X.launch(ps1, path, self.upd.isChecked())
        except X.IphoneError as ex:
            self.go.setEnabled(True)
            QMessageBox.warning(self, "Приложение для iPhone", str(ex))
            return
        self.go.setEnabled(True)
        if not started:
            self.state.setText("Установщик не запущен: Windows не получила разрешение администратора.")
            return
        self.state.setText(f"Сборка {info['build']} загружена. Установка идёт в отдельном окне PowerShell - "
                           f"следуйте подсказкам в нём. Файл приложения и журнал: {path.parent}")


def install_on_iphone(parent, token):
    if sys.platform != "win32":
        QMessageBox.information(parent, "Приложение для iPhone", "Установщик через WSL/xtool доступен только в Windows.")
        return
    from .ui_windows import show_window
    d = IphoneInstallDialog(token, parent)
    show_window(d, key=("install_iphone",))
