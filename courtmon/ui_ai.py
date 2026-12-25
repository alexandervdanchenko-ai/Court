"""Окно «ИИ-помощник по делу»: анализ всех материалов дела и подготовка документов."""
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
    QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from . import ai, ai_tasks, casefiles, ai_policy as P
from .db import Database
from .monitor import case_folder, safe_name
from .paths import db_path
from .ui_jobs import AdmissionClosed, application_jobs


class _Runner(QObject):
    done = Signal(str, str, str)   # текст, ошибка, сведения о расходе

    def run(self, cfg, messages, grant):
        def work():
            tdb = Database(db_path())
            try:
                # The exact prior case grant is revalidated by P.operation
                # against current provider settings before sending materials.
                with P.operation(tdb, cfg, grant):
                    text, usage = ai.chat(cfg, messages)
            finally:
                tdb.conn.close()
            u = f"модель {cfg['model']}; токенов: запрос {usage.get('prompt_tokens', '?')}, ответ {usage.get('completion_tokens', '?')}" if usage else ""
            return text, u

        def done(result, error):
            if error is not None:
                self.done.emit("", str(error) or type(error).__name__, "")
            else:
                self.done.emit(result[0], "", result[1])

        return application_jobs().start(work, on_done=done, name="case-ai-dialog")


class AIDialog(QDialog):
    def __init__(self, db, case_id, parent=None):
        super().__init__(parent)
        self.db, self.case_id = db, case_id
        self.c = db.case(case_id)
        self.cfg = ai.settings(db)
        self.setWindowTitle(f"ИИ-помощник — дело {self.c['number'] or self.c['uid'] or ''}")
        self.folder = case_folder(self.c)

        head = QLabel(f"<b>{self.c['number'] or ''}</b> — {self.c['court_name'] or ''}; доверитель: {self.c['client'] or '—'}<br>"
                      f"Папка дела: {self.folder}<br>Модель: {ai.PROVIDERS.get(self.cfg['provider'], {}).get('title', '')}, "
                      f"{self.cfg['model'] or 'не указана'}")
        head.setTextFormat(Qt.RichText); head.setWordWrap(True)

        self.task = QComboBox(); self.task.setMaxVisibleItems(30)
        self.task_text = QPlainTextEdit()
        self._fill_tasks()
        self.task.currentIndexChanged.connect(self._task_changed)
        self.task_text.setPlaceholderText("Опишите задачу своими словами")
        self.extra = QPlainTextEdit()
        self.extra.setPlaceholderText("Дополнительные сведения, которых нет в материалах. Например: «заявление о выдаче "
                                      "исполнительного листа подано 12.08.2026 через ГАС „Правосудие“, ответа нет».")
        self.extra.setMaximumHeight(70)

        self.files = QListWidget()
        for f in casefiles.list_files(self.folder):
            it = QListWidgetItem(f"{f.relative_to(self.folder)}   ({datetime.fromtimestamp(f.stat().st_mtime):%d.%m.%Y}, "
                                 f"{max(1, f.stat().st_size // 1024)} КБ)")
            it.setData(Qt.UserRole, str(f)); it.setFlags(it.flags() | Qt.ItemIsUserCheckable); it.setCheckState(Qt.Checked)
            self.files.addItem(it)
        fb = QHBoxLayout()
        for text, on in (("Отметить все", True), ("Снять все", False)):
            b = QPushButton(text); b.clicked.connect(lambda _=False, on=on: self._mark(on)); fb.addWidget(b)
        of = QPushButton("Открыть папку"); of.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder))))
        fb.addWidget(of); fb.addStretch()

        left = QWidget(); ll = QVBoxLayout(left); ll.setContentsMargins(0, 0, 0, 0)
        tb = QHBoxLayout()
        sv = QPushButton("Сохранить как шаблон…"); sv.clicked.connect(self.save_template)
        sv.setToolTip("Сохранить текст задачи как собственный шаблон (с новым названием или вместо выбранного)")
        dl = QPushButton("Удалить шаблон"); dl.setProperty("class", "danger"); dl.clicked.connect(self.delete_template)
        tb.addWidget(sv); tb.addWidget(dl); tb.addStretch()
        ll.addWidget(QLabel("Задача (шаблон можно править):")); ll.addWidget(self.task); ll.addWidget(self.task_text, 2)
        ll.addLayout(tb)
        ll.addWidget(QLabel("Дополнительные сведения:")); ll.addWidget(self.extra)
        ll.addWidget(QLabel(f"Материалы из папки дела ({self.files.count()} файлов; сведения программы и судебные акты "
                            "включаются всегда):"))
        ll.addLayout(fb); ll.addWidget(self.files, 3)

        self.result = QPlainTextEdit(); self.result.setPlaceholderText("Здесь появится результат. Его можно править.")
        self.info = QLabel(""); self.info.setWordWrap(True); from . import theme as _t; self.info.setStyleSheet(f"color:{_t.tint('#555')}")
        self.go = QPushButton("Выполнить"); self.go.clicked.connect(self.run)
        save = QPushButton("Сохранить в папку дела (.docx)"); save.clicked.connect(self.save)
        copy = QPushButton("Копировать"); copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.result.toPlainText()))
        site = QPushButton("Открыть сайт суда"); site.clicked.connect(self.open_site)
        rb = QHBoxLayout(); rb.addWidget(self.go); rb.addStretch(); rb.addWidget(copy); rb.addWidget(save); rb.addWidget(site)
        right = QWidget(); rl = QVBoxLayout(right); rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(QLabel("Результат (черновик, подготовленный моделью, — проверьте факты, даты и ссылки на нормы):"))
        rl.addWidget(self.result, 1); rl.addWidget(self.info); rl.addLayout(rb)

        split = QSplitter(Qt.Horizontal); split.addWidget(left); split.addWidget(right); split.setSizes([420, 620])
        lay = QVBoxLayout(self); lay.addWidget(head); lay.addWidget(split, 1)
        self.runner = _Runner(); self.runner.done.connect(self._done)
        from .ui_common import fit_to_screen
        fit_to_screen(self, 1150, 760)

    # ---------- шаблоны ----------
    def _fill_tasks(self, select=None):
        self.task.blockSignals(True)
        self.task.clear()
        own = ai_tasks.custom(self.db)
        groups = list(ai_tasks.GROUPS) + ([("Мои шаблоны", list(own))] if own else [])
        for title, names in groups:
            self.task.addItem(f"— {title} —", None)
            self.task.model().item(self.task.count() - 1).setEnabled(False)
            for n in names:
                self.task.addItem(n, n)
        self.task.blockSignals(False)
        i = self.task.findData(select) if select else -1
        if i < 0:
            i = next(k for k in range(self.task.count()) if self.task.itemData(k))
        self.task.setCurrentIndex(i)
        self._task_changed()

    def _task_changed(self, *_):
        name = self.task.currentData()
        if name:
            self.task_text.setPlainText(ai_tasks.flat(ai_tasks.all_tasks(self.db).get(name, "")))

    def save_template(self):
        from PySide6.QtWidgets import QInputDialog
        text = self.task_text.toPlainText().strip()
        if not text:
            QMessageBox.information(self, "Шаблон", "Текст задачи пуст."); return
        name, ok = QInputDialog.getText(self, "Сохранить шаблон", "Название шаблона:", text=self.task.currentData() or "")
        if not ok or not name.strip():
            return
        ai_tasks.save_custom(self.db, name.strip(), text)
        self._fill_tasks(name.strip())

    def delete_template(self):
        name = self.task.currentData()
        if name not in ai_tasks.custom(self.db):
            QMessageBox.information(self, "Шаблон", "Удалить можно только собственный шаблон (раздел «Мои шаблоны»). "
                                    "Встроенный шаблон можно изменить и сохранить под тем же названием — "
                                    "будет использоваться ваш вариант."); return
        if QMessageBox.question(self, "Шаблон", f"Удалить шаблон «{name}»?") == QMessageBox.Yes:
            ai_tasks.delete_custom(self.db, name)
            self._fill_tasks()

    def _mark(self, on):
        for i in range(self.files.count()):
            self.files.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def _rep(self):
        g = self.db.get_setting
        rows = [("ФИО", g("rep_name", "")), ("Адрес для извещений", g("rep_address", "")),
                ("Телефон", g("rep_phone", "")), ("Электронная почта", g("rep_email", ""))]
        rows = [f"{a}: {b}" for a, b in rows if b]
        return "\n".join(rows) if rows else "не заполнены (оставь места в квадратных скобках)"

    def run(self):
        if not self.go.isEnabled():
            return
        try:
            if not application_jobs().accepting():
                raise AdmissionClosed("GUI admission closed")
        except AdmissionClosed:
            self.info.setText("Новый запрос сейчас недоступен. Материалы не отправлены.")
            return
        task = self.task_text.toPlainText().strip()
        if not task:
            QMessageBox.information(self, "Задача", "Опишите задачу."); return
        files = [self.files.item(i).data(Qt.UserRole) for i in range(self.files.count())
                 if self.files.item(i).checkState() == Qt.Checked]
        cfg = ai.settings(self.db)
        try:
            notice = P.consent_text(cfg, "Будут отправлены задание, сведения о представителе и выбранные материалы дела.")
            grant = P.approve(self.db, cfg, "case")
        except P.Denied as ex:
            QMessageBox.warning(self, "ИИ", str(ex)); return
        if not P.destination(cfg)[1] and QMessageBox.question(self, "Передача данных", notice,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        # The confirmation dialog can run a nested GUI loop. Recheck the
        # gate before even collecting the same locally selected materials.
        try:
            if not application_jobs().accepting():
                raise AdmissionClosed("GUI admission closed")
        except AdmissionClosed:
            self.info.setText("Новый запрос сейчас недоступен. Материалы не отправлены.")
            return
        db = Database(db_path())
        try:
            context, used, cut = casefiles.build_context(db, self.c, files, cfg["context"])
        finally:
            db.conn.close()
        user = (f"ЗАДАЧА:\n{task}\n\nДОПОЛНИТЕЛЬНЫЕ СВЕДЕНИЯ ОТ ПРЕДСТАВИТЕЛЯ:\n{self.extra.toPlainText().strip() or 'нет'}\n\n"
                f"СВЕДЕНИЯ О ПРЕДСТАВИТЕЛЕ (для реквизитов документа):\n{self._rep()}\n\n"
                f"СЕГОДНЯШНЯЯ ДАТА: {datetime.now():%d.%m.%Y}\n\nМАТЕРИАЛЫ ДЕЛА:\n{context}")
        self.go.setEnabled(False)
        self.info.setText(f"Подготовлено материалов: {len(used)} (≈{len(context) // 1000} тыс. знаков)"
                          + (f"; не вошли из-за ограничения объёма: {len(cut)}" if cut else "") + ". Ожидание ответа…")
        try:
            self.runner.run(cfg, [{"role": "system", "content": ai_tasks.SYSTEM}, {"role": "user", "content": user}], grant)
        except AdmissionClosed:
            self.go.setEnabled(True)
            self.info.setText("Новый запрос сейчас недоступен. Материалы не отправлены.")
        except RuntimeError:
            self.go.setEnabled(True)
            self.info.setText("Запуск запроса не подтверждён. Результат неизвестен.")

    def _done(self, text, err, usage):
        self.go.setEnabled(True)
        if err:
            self.info.setText(f"Ошибка: {err}"); return
        self.result.setPlainText(text)
        self.info.setText(self.info.text().replace("Ожидание ответа…", "Готово. ") + usage)

    def save(self):
        text = self.result.toPlainText().strip()
        if not text:
            return
        from .docgen import save_docx
        base = safe_name(f"{datetime.now():%Y-%m-%d} {self.task.currentData() or 'Документ'}")[:100]
        path = Path(self.folder) / (base + ".docx")
        n = 2
        while path.exists():          # прежний документ не перезаписывается
            path = Path(self.folder) / f"{base} ({n}).docx"; n += 1
        try:
            save_docx(path, text)
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "Сохранение", f"Не удалось сохранить: {ex}"); return
        self.info.setText(f"Сохранено: {path}")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def open_site(self):
        court = self.db.court(self.c["court_id"]) if self.c["court_id"] else None
        url = (court["url"] if court and court["url"] else "") or "https://mos-gorsud.ru"
        from .browser import open_url
        open_url(url, self.db)
