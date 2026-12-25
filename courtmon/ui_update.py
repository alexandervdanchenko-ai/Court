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


class _Installer(QObject):
    done = Signal(str)


_running = []          # объекты установки, пока идёт работа (иначе сборщик мусора удалит сигнал)


def install_async(path, on_done, launch=False):
    """Установка загруженного обновления в фоновом потоке (W3-A2, рецензия С3): распаковка пакета и проверка
    SHA256 сотен файлов не останавливают окно. on_done(ошибка или "") вызывается в потоке интерфейса."""
    if updater.activation_allowed() is not True:
        on_done(updater.HOLD_MESSAGE)
        return None
    inst = _Installer()
    _running.append(inst)

    def finish(err):
        if inst in _running:
            _running.remove(inst)
        on_done(err)
    inst.done.connect(finish)

    def work():
        try:
            updater.install_and_restart(path, launch=launch)
            inst.done.emit("")
        except updater.UpdateError as ex:
            inst.done.emit(str(ex) or "ошибка установки")
        except Exception as ex:  # noqa - любая иная ошибка: установка цела, окно сообщает и продолжает работу
            inst.done.emit(f"{type(ex).__name__}: {ex}")
    threading.Thread(target=work, daemon=True, name="Установка обновления").start()
    return inst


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
        if updater.activation_allowed() is not True:
            lay.addWidget(QLabel(updater.HOLD_MESSAGE + " Здесь можно только загрузить пакет."))
        else:
            lay.addWidget(QLabel("Данные программы (база, папки дел, настройки) при обновлении сохраняются. "
                                 "После загрузки программа перезапустится автоматически."))
        self.bar = QProgressBar(); self.bar.setVisible(False); lay.addWidget(self.bar)
        self.go = QPushButton("Скачать обновление" if updater.activation_allowed() is not True else "Обновить сейчас")
        self.go.clicked.connect(self.start)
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
        if updater.activation_allowed() is not True:
            self.downloaded_path = path
            self.bar.setVisible(False)
            self.setWindowTitle("Пакет загружен — не установлен")
            self.go.setText("Пакет загружен")
            QMessageBox.information(self, "Обновление", f"Пакет сохранён: {path}\n\n" + updater.HOLD_MESSAGE)
            return
        w = self.parent().window() if self.parent() else None
        self.bar.setRange(0, 0)
        self.setWindowTitle("Обновление программы - установка…")
        install_async(path, lambda err: self._installed(w, err), launch=not hasattr(w, "handover"))

    def _installed(self, w, err):
        if updater.activation_allowed() is not True:
            self.bar.setVisible(False)
            QMessageBox.information(self, "Обновление", updater.HOLD_MESSAGE)
            return
        if err:
            self.bar.setVisible(False)
            self.setWindowTitle("Обновление программы")
            QMessageBox.warning(self, "Обновление", err)
            self.go.setEnabled(True)
            return
        self.accept()
        if w is not None and hasattr(w, "handover"):
            w.handover(updater.launch_new, f"Обновление {self.info['version']} установлено — программа перезапускается…")
        elif w is not None and hasattr(w, "quit_app"):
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
        from .service import setting
        w = parent.window() if parent is not None else None
        if updater.activation_allowed() is True and setting(db, "auto_install") == "1" and updater.is_frozen() and hasattr(w, "_auto_update") \
                and not getattr(w, "_auto_updating", False):
            w._auto_update(info)                 # загрузка, установка и перезапуск — сами, без вопросов
            return True
        from .ui_windows import show_window
        show_window(UpdateDialog(info, token, parent), key=("update",))
        return True
    if not silent_if_latest:
        QMessageBox.information(parent, "Проверка обновлений",
                                f"Установлена последняя версия: {__version__} (сборка {updater.current_build() or info['build']}).")
    return False
