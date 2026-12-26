"""Окно «ИИ-помощник по делу»: анализ всех материалов дела и подготовка документов."""
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
    QPushButton, QScrollArea, QSizePolicy, QSplitter, QVBoxLayout, QWidget,
)

from . import ai, ai_tasks, casefiles, ai_policy as P
from .db import Database
from .monitor import case_folder, safe_name
from .paths import db_path


class _Runner(QObject):
    done = Signal(str, str, str)   # текст, ошибка, сведения о расходе

    def run(self, cfg, messages, grant=None):
        def work():
            try:
                if P.commercial():
                    db = Database(db_path())
                    try:
                        with P.operation(db, cfg, grant):
                            text, usage = ai.chat(cfg, messages)
                    finally:
                        db.conn.close()
                else:
                    text, usage = ai.chat(cfg, messages)
                u = f"модель {cfg['model']}; токенов: запрос {usage.get('prompt_tokens', '?')}, ответ {usage.get('completion_tokens', '?')}" if usage else ""
                self.done.emit(text, "", u)
            except Exception as ex:  # noqa
                self.done.emit("", "Запрос остановлен или модель недоступна." if P.commercial() else str(ex), "")
        from . import ui_jobs
        ui_jobs.start(work)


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
        if P.commercial():
            head.setText(f"Дело {self.c['number'] or ''}; {self.c['court_name'] or ''}. "
                         "Передача только после предпросмотра запроса.")
        head.setTextFormat(Qt.PlainText if P.commercial() else Qt.RichText); head.setWordWrap(True)

        self.task = QComboBox(); self.task.setMaxVisibleItems(30)
        self.task.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.task.setMinimumContentsLength(12)
        self.task.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.task.currentTextChanged.connect(self.task.setToolTip)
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
            it.setData(Qt.UserRole, str(f)); it.setFlags(it.flags() | Qt.ItemIsUserCheckable); it.setCheckState(Qt.Unchecked if P.commercial() else Qt.Checked)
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
        ll.addWidget(QLabel(
            f"Материалы из папки дела ({self.files.count()} файлов; выберите нужные вручную):"
            if P.commercial() else f"Материалы из папки дела ({self.files.count()} файлов; сведения программы и судебные акты включаются всегда):"))
        self.include_metadata = QCheckBox("Включить сведения о деле и\nцепочке инстанций,\nреквизиты представителя")
        self.include_metadata.setAccessibleName("Включить сведения о деле и цепочке инстанций, реквизиты представителя")
        if P.commercial():
            ll.addWidget(self.include_metadata)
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

        self._split = QSplitter(Qt.Vertical)
        for pane in (left, right):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(pane)
            self._split.addWidget(scroll)
        self._split.setChildrenCollapsible(False)
        lay = QVBoxLayout(self); lay.addWidget(head); lay.addWidget(self._split, 1)
        self.runner = _Runner(); self.runner.done.connect(self._done)
        from .ui_common import fit_to_screen
        fit_to_screen(self, 1150, 760)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_split"):
            orientation = Qt.Horizontal if self.width() >= 980 else Qt.Vertical
            if self._split.orientation() != orientation:
                self._split.setOrientation(orientation)
                self._split.setSizes([420, 620])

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
        task = self.task_text.toPlainText().strip()
        if not task:
            QMessageBox.information(self, "Задача", "Опишите задачу."); return
        files = [self.files.item(i).data(Qt.UserRole) for i in range(self.files.count())
                 if self.files.item(i).checkState() == Qt.Checked]
        if P.commercial():
            self._commercial_run(task, files)
            return
        db = Database(db_path())
        try:
            context, used, cut = casefiles.build_context(db, self.c, files, self.cfg["context"])
        finally:
            db.conn.close()
        user = (f"ЗАДАЧА:\n{task}\n\nДОПОЛНИТЕЛЬНЫЕ СВЕДЕНИЯ ОТ ПРЕДСТАВИТЕЛЯ:\n{self.extra.toPlainText().strip() or 'нет'}\n\n"
                f"СВЕДЕНИЯ О ПРЕДСТАВИТЕЛЕ (для реквизитов документа):\n{self._rep()}\n\n"
                f"СЕГОДНЯШНЯЯ ДАТА: {datetime.now():%d.%m.%Y}\n\nМАТЕРИАЛЫ ДЕЛА:\n{context}")
        self.go.setEnabled(False)
        self.info.setText(f"Отправлено материалов: {len(used)} (≈{len(context) // 1000} тыс. знаков)"
                          + (f"; не вошли из-за ограничения объёма: {len(cut)}" if cut else "") + ". Ожидание ответа…")
        self.runner.run(self.cfg, [{"role": "system", "content": ai_tasks.SYSTEM}, {"role": "user", "content": user}])

    def _commercial_run(self, task, files):
        from .mcp_server import _inside_case_folders
        cfg = ai.settings(self.db)  # don't send to an old provider after settings change
        try:
            notice = P.consent_text(cfg, "Ниже точный текст запроса, который будет отправлен. "
                                    "Удалите лишние сведения до передачи, вернувшись к выбору материалов.")
            if not P.LIC.background_allowed(self.db):
                raise P.Denied("Доступ заблокирован.")
            session_before = P.approve(self.db, cfg, "case")
            limit = max(1000, min(int(cfg["context"]), 400000))
            pieces = []
            if self.include_metadata.isChecked():
                pieces.append(casefiles.case_summary(self.db, self.c))
                pieces.append("Сведения о представителе:\n" + self._rep())
            root = Path(self.folder).resolve()
            for item in files:
                p = Path(item).resolve(strict=True)
                if (not p.is_relative_to(root) or not _inside_case_folders(self.db, p)
                        or not p.is_file() or p.stat().st_size > 20 * 1024 * 1024):
                    raise P.Denied("Выбранный файл вне разрешённой папки, не поддерживается или превышает 20 МБ.")
                part = casefiles.extract(p)
                if part.startswith("[не удалось прочитать файл:"):
                    raise P.Denied("Не удалось прочитать выбранный файл.")
                pieces.append(p.name + "\n" + part)
            context = "\n\n".join(pieces)
            if len(context) > limit:
                context = context[:limit] + "\n[Материалы сокращены из-за лимита контекста.]"
            user = ("ЗАДАЧА:\n" + task + "\n\nДОПОЛНИТЕЛЬНЫЕ СВЕДЕНИЯ:\n" +
                    self.extra.toPlainText().strip() + "\n\nМАТЕРИАЛЫ:\n" + context)
            messages = [{"role": "system", "content": ai_tasks.SYSTEM}, {"role": "user", "content": user}]
            preview = QDialog(self)
            preview.setWindowTitle("Подтверждение отправки материалов")
            layout = QVBoxLayout(preview)
            label = QLabel(notice); label.setWordWrap(True); label.setTextFormat(Qt.PlainText); layout.addWidget(label)
            body = QPlainTextEdit(); body.setReadOnly(True)
            body.setPlainText("\n\n".join(m["role"] + ":\n" + m["content"] for m in messages))
            layout.addWidget(body)
            check = QCheckBox("Разрешаю передачу именно этого текста указанной модели.")
            layout.addWidget(check)
            buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            send = buttons.button(QDialogButtonBox.Ok); send.setText("Отправить"); send.setEnabled(False); send.setAutoDefault(False)
            buttons.button(QDialogButtonBox.Cancel).setDefault(True)
            check.toggled.connect(send.setEnabled); buttons.accepted.connect(preview.accept)
            buttons.rejected.connect(preview.reject); layout.addWidget(buttons)
            from .ui_common import fit_to_screen
            fit_to_screen(preview, 780, 560)
            if preview.exec() != QDialog.Accepted or not check.isChecked():
                return
            grant = P.approve(self.db, cfg, "case")
            if grant != session_before:
                raise P.Denied("Сеанс изменился. Повторите подтверждение.")
        except P.Denied as ex:
            QMessageBox.warning(self, "ИИ-помощник", str(ex)); return
        except Exception:
            QMessageBox.warning(self, "ИИ-помощник", "Не удалось подготовить безопасный запрос."); return
        self.go.setEnabled(False)
        self.info.setText("Запрос подтверждён. Ожидание ответа…")
        self.runner.run(cfg, messages, grant)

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
