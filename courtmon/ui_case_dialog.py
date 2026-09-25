"""Окно добавления и редактирования дела."""
from PySide6.QtCore import QDateTime, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QVBoxLayout, QWidget,
)

from .constants import CASE_STATES, CATEGORIES, INSTANCES, STATUSES
from .parsing_input import detect

DT_FMT = "yyyy-MM-dd HH:mm"


class CaseDialog(QDialog):
    def __init__(self, db, case=None, parent=None, prefill=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Карточка дела" if case else "Новое дело")
        self.setMinimumWidth(640)

        self.smart = QLineEdit()
        self.smart.setPlaceholderText("Вставьте номер дела, УИД или ссылку на карточку дела")
        self.smart.textChanged.connect(self._recognize)
        self.hint = QLabel("")
        self.hint.setStyleSheet("color: #555;")

        self.category = QComboBox(); self.category.addItems(CATEGORIES)
        self.court = QComboBox(); self.court.setEditable(True)
        self.court.setInsertPolicy(QComboBox.NoInsert)
        for c in db.courts():
            self.court.addItem(c["name"], c["id"])
        self.court.completer().setFilterMode(Qt.MatchContains)
        self.court.completer().setCompletionMode(self.court.completer().CompletionMode.PopupCompletion)
        self.number = QLineEdit()
        self.uid = QLineEdit()
        self.url = QLineEdit()
        self.client = QLineEdit()
        self.status = QComboBox(); self.status.setEditable(True); self.status.addItems(STATUSES)
        self.instance = QComboBox(); self.instance.addItems(INSTANCES)
        self.state = QComboBox(); self.state.addItems(CASE_STATES)
        self.parties = QPlainTextEdit(); self.parties.setFixedHeight(60)
        self.parties.setPlaceholderText("Например: Иванов И.И. к ООО «Ромашка» о взыскании заработной платы")

        self.has_hearing = QCheckBox("назначено")
        self.hearing = QDateTimeEdit(QDateTime.currentDateTime())
        self.hearing.setDisplayFormat("dd.MM.yyyy HH:mm")
        self.hearing.setCalendarPopup(True)
        self.hearing.setEnabled(False)
        self.has_hearing.toggled.connect(self.hearing.setEnabled)
        hbox = QHBoxLayout(); hbox.setContentsMargins(0, 0, 0, 0)
        hbox.addWidget(self.has_hearing); hbox.addWidget(self.hearing); hbox.addStretch()
        hw = QWidget(); hw.setLayout(hbox)

        self.notes = QPlainTextEdit(); self.notes.setFixedHeight(80)
        self.monitored = QCheckBox("Отслеживать изменения по делу"); self.monitored.setChecked(True)

        form = QFormLayout()
        form.addRow("Быстрый ввод:", self.smart)
        form.addRow("", self.hint)
        form.addRow("Категория:", self.category)
        form.addRow("Суд:", self.court)
        form.addRow("Номер дела:", self.number)
        form.addRow("УИД:", self.uid)
        form.addRow("Ссылка на карточку:", self.url)
        form.addRow("Доверитель:", self.client)
        form.addRow("Процессуальный статус:", self.status)
        form.addRow("Инстанция:", self.instance)
        form.addRow("Состояние:", self.state)
        form.addRow("Стороны, предмет:", self.parties)
        form.addRow("Ближайшее заседание:", hw)
        form.addRow("Примечания:", self.notes)
        form.addRow("", self.monitored)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Сохранить")
        buttons.button(QDialogButtonBox.Cancel).setText("Отмена")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self); lay.addLayout(form); lay.addWidget(buttons)
        if case:
            self._load(case)
        if prefill:
            self._prefill(prefill)

    def _prefill(self, p):
        if p.get("category"):
            self.category.setCurrentText(p["category"])
        idx = self.court.findData(p.get("court_id"))
        if idx >= 0:
            self.court.setCurrentIndex(idx)
        self.number.setText(p.get("number", ""))
        self.url.setText(p.get("url", ""))
        self.parties.setPlainText(p.get("parties", ""))
        if p.get("instance"):
            self.instance.setCurrentText(p["instance"])
        if p.get("client"):
            self.client.setText(p["client"])

    def _recognize(self, text):
        r = detect(text)
        if r["kind"] == "unknown":
            self.hint.setText("Не распознано. Заполните поля вручную." if text.strip() else "")
            return
        parts = []
        if r["url"]:
            self.url.setText(r["url"]); parts.append("ссылка")
        if r["uid"]:
            self.uid.setText(r["uid"]); parts.append("УИД")
        if r["number"]:
            self.number.setText(r["number"]); parts.append("номер дела")
            n = r["number"].lower()
            if n.startswith(("3/", "4/")) or n.startswith("3/1"):
                self.category.setCurrentText("Материал по УПК РФ")
            elif n.startswith(("1-", "01-", "7у")):
                self.category.setCurrentText("Уголовное дело (УПК РФ)")
            elif "а-" in n or "a-" in n or n.startswith("8а"):
                self.category.setCurrentText("Административное дело (КАС РФ)")
            elif n.startswith(("5-", "05-", "12-")):
                self.category.setCurrentText("Дело об административном правонарушении (КоАП РФ)")
            if n.startswith("33-") or n.startswith("33а"):
                self.instance.setCurrentText("Апелляция")
            elif n.startswith(("8г", "8а", "7у", "88-")):
                self.instance.setCurrentText("Кассация")
        if r["url"]:
            from urllib.parse import urlparse
            host = urlparse(r["url"]).netloc
            court = self.db.court_by_host(host)
            if court:
                self.court.setCurrentIndex(self.court.findData(court["id"]))
                parts.append("суд определён по адресу сайта")
            if "delo_id=1540005" in r["url"]:
                self.category.setCurrentIndex(0)
            if "delo_id=5&" in r["url"] or r["url"].endswith("delo_id=5"):
                self.category.setCurrentIndex(0)
                self.instance.setCurrentText("Апелляция")
        if r["platform"]:
            parts.append("сайт: " + ("mos-gorsud.ru" if r["platform"] == "mos-gorsud" else "sudrf.ru"))
        self.hint.setText("Распознано: " + ", ".join(parts) + ". Проверьте суд и категорию.")

    def _load(self, c):
        self.category.setCurrentText(c["category"] or CATEGORIES[0])
        idx = self.court.findData(c["court_id"])
        if idx >= 0:
            self.court.setCurrentIndex(idx)
        self.number.setText(c["number"] or "")
        self.uid.setText(c["uid"] or "")
        self.url.setText(c["url"] or "")
        self.client.setText(c["client"] or "")
        self.status.setCurrentText(c["status"] or "")
        self.instance.setCurrentText(c["instance"] or INSTANCES[0])
        self.state.setCurrentText(c["state"] or CASE_STATES[0])
        self.parties.setPlainText(c["parties"] or "")
        if c["next_hearing"]:
            dt = QDateTime.fromString(c["next_hearing"], DT_FMT)
            if dt.isValid():
                self.has_hearing.setChecked(True)
                self.hearing.setDateTime(dt)
        self.notes.setPlainText(c["notes"] or "")
        self.monitored.setChecked(bool(c["monitored"]))

    def _accept(self):
        idx = self.court.findText(self.court.currentText())
        if idx < 0:
            QMessageBox.warning(self, "Проверьте данные", "Выберите суд из списка (перечень судов редактируется на вкладке «Суды»).")
            return
        if not (self.number.text().strip() or self.uid.text().strip() or self.url.text().strip()):
            QMessageBox.warning(self, "Проверьте данные", "Укажите номер дела, УИД или ссылку на карточку дела.")
            return
        url = self.url.text().strip()
        if url.startswith("http"):
            from urllib.parse import urlparse
            court = self.db.court(self.court.itemData(idx))
            host = urlparse(url).netloc
            if not court["url"] and host.endswith("sudrf.ru"):
                self.db.update_court(court["id"], url=f"https://{host}")
        self.result_data = {
            "category": self.category.currentText(),
            "court_id": self.court.itemData(idx),
            "number": self.number.text().strip(),
            "uid": self.uid.text().strip().upper(),
            "url": self.url.text().strip(),
            "client": self.client.text().strip(),
            "status": self.status.currentText().strip(),
            "instance": self.instance.currentText(),
            "state": self.state.currentText(),
            "parties": self.parties.toPlainText().strip(),
            "next_hearing": self.hearing.dateTime().toString(DT_FMT) if self.has_hearing.isChecked() else None,
            "notes": self.notes.toPlainText().strip(),
            "monitored": 1 if self.monitored.isChecked() else 0,
        }
        self.accept()
