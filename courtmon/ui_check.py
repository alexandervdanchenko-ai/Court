"""Проверка дел, окно капчи, поиск дел по фамилии или наименованию, просмотр движения дела."""
from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QDialogButtonBox,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from . import monitor, sudrf
from .db import Database
from .paths import db_path


# ---------- капча ----------
class CaptchaDialog(QDialog):
    def __init__(self, png: bytes, court_name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Проверочный код")
        pm = QPixmap(); pm.loadFromData(png)
        img = QLabel(); img.setPixmap(pm.scaled(pm.width() * 2, pm.height() * 2, Qt.KeepAspectRatio))
        self.code = QLineEdit(); self.code.setPlaceholderText("Введите цифры с картинки")
        b = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        b.button(QDialogButtonBox.Ok).setText("Продолжить")
        b.button(QDialogButtonBox.Cancel).setText("Пропустить этот суд")
        b.accepted.connect(self.accept); b.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Сайт суда запрашивает проверочный код:\n{court_name}"))
        lay.addWidget(img); lay.addWidget(self.code); lay.addWidget(b)
        self.code.setFocus()


def run_search(parent, session, court, delo_id, *, name="", number="", uid=""):
    """Поиск в одном суде (с капчей). Возвращает список SearchRow или None, если суд пропущен."""
    form_url = sudrf.search_form_url(court["url"], delo_id)
    for attempt in range(3):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            html = session.get(form_url)
        finally:
            QApplication.restoreOverrideCursor()
        png, cid = sudrf.extract_captcha(html)
        code = ""
        if png:
            d = CaptchaDialog(png, court["name"], parent)
            if not d.exec():
                return None
            code = d.code.text().strip()
        url = sudrf.search_url(court["url"], delo_id, name=name, number=number, uid=uid,
                               captcha=code, captchaid=session.captcha_id(cid))
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            html = session.get(url)
            return sudrf.parse_search(html, url)
        except sudrf.SudrfError as e:
            if "проверочный код" in str(e) and attempt < 2:
                QMessageBox.information(parent, "Неверный код", "Код не принят сайтом, попробуйте ещё раз.")
                continue
            raise
        finally:
            QApplication.restoreOverrideCursor()
    return None


# ---------- фоновая проверка ----------
class CheckWorker(QObject):
    progress = Signal(str)
    finished = Signal(dict)

    def __init__(self, case_ids):
        super().__init__()
        self.case_ids = case_ids

    def run(self):
        db = Database(db_path())
        session = sudrf.Session()
        res = {"changes": [], "errors": [], "need_card": [], "checked": 0}
        for i, cid in enumerate(self.case_ids, 1):
            c = db.case(cid)
            label = f"{c['number'] or c['uid'] or 'без номера'} ({c['court_name'] or 'суд не указан'})"
            self.progress.emit(f"Проверка {i} из {len(self.case_ids)}: {label}")
            try:
                for ch in monitor.check_case(session, db, c):
                    res["changes"].append((label, c["client"], ch))
                res["checked"] += 1
            except monitor.NeedsCaptcha:
                res["need_card"].append(cid)
            except sudrf.SudrfError as e:
                res["errors"].append(f"{label}: {e}")
            except Exception as e:  # noqa
                res["errors"].append(f"{label}: непредвиденная ошибка — {e}")
        self.finished.emit(res)


class CheckRunner(QObject):
    """Запускает проверку в отдельном потоке, чтобы окно не «замирало»."""
    done = Signal(dict)
    progress = Signal(str)

    def start(self, case_ids):
        self.thread = QThread()
        self.worker = CheckWorker(case_ids)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.progress)
        self.worker.finished.connect(self._finish)
        self.thread.start()

    def _finish(self, res):
        self.thread.quit(); self.thread.wait()
        self.done.emit(res)


def find_card_interactive(parent, db, case_id):
    """Разовый поиск карточки дела по номеру или УИД через форму поиска (с капчей)."""
    c = db.case(case_id)
    court = db.court(c["court_id"]) if c["court_id"] else None
    if not court or not court["url"]:
        QMessageBox.information(parent, "Нет адреса сайта",
                                f"Для суда «{c['court_name']}» не указан адрес сайта. Укажите его на вкладке «Суды» "
                                "либо вставьте в карточку дела ссылку на страницу дела.")
        return False
    if court["platform"] != "sudrf":
        QMessageBox.information(parent, "Пока недоступно", "Поиск на mos-gorsud.ru будет подключён после получения образцов страниц.")
        return False
    delo_id = sudrf.DELO_IDS.get(c["category"])
    if not delo_id:
        QMessageBox.information(parent, "Пока недоступно",
                                "Для этой категории ещё не подтверждён код картотеки сайта. Вставьте в карточку дела "
                                "ссылку на страницу дела — проверка по ссылке работает для всех категорий.")
        return False
    session = sudrf.Session()
    number = (c["number"] or "").split("~")[0].strip()
    try:
        rows = run_search(parent, session, court, delo_id, number="" if c["uid"] else number, uid=c["uid"] or "")
    except sudrf.SudrfError as e:
        QMessageBox.warning(parent, "Ошибка", str(e)); return False
    if rows is None:
        return False
    if not rows:
        QMessageBox.information(parent, "Не найдено", "Сайт суда не нашёл дело с такими реквизитами.")
        return False
    row = monitor.pick_row(rows, number=number)
    if row is None:
        QMessageBox.information(parent, "Уточните дело",
                                f"Найдено несколько дел ({len(rows)}); однозначно определить нужное не удалось. "
                                "Откройте карточку дела на сайте суда и вставьте ссылку на неё в карточку дела в программе.")
        return False
    db.update_case_fields(case_id, url=row.url)
    return True


# ---------- движение дела ----------
class EventsDialog(QDialog):
    def __init__(self, db, case_id, parent=None):
        super().__init__(parent)
        c = db.case(case_id)
        self.setWindowTitle(f"Движение дела {c['number'] or c['uid'] or ''}")
        self.resize(1000, 560)
        t = QTableWidget(0, 4)
        t.setHorizontalHeaderLabels(["Дата", "Время", "Событие", "Место, результат, основание"])
        t.verticalHeader().setVisible(False)
        t.horizontalHeader().setStretchLastSection(True)
        t.setColumnWidth(0, 90); t.setColumnWidth(1, 60); t.setColumnWidth(2, 380)
        t.setWordWrap(True)
        rows = db.events(case_id)
        t.setRowCount(len(rows))
        for r, e in enumerate(rows):
            for col, v in enumerate([e["event_date"], e["event_time"], e["name"], e["result"]]):
                it = QTableWidgetItem(v or ""); it.setFlags(it.flags() & ~Qt.ItemIsEditable); t.setItem(r, col, it)
        t.resizeRowsToContents()
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Суд: {c['court_name'] or ''}\nСтороны: {c['parties'] or ''}\nПоследняя проверка: {c['last_checked'] or 'не проводилась'}"))
        lay.addWidget(t)
        b = QDialogButtonBox(QDialogButtonBox.Close); b.button(QDialogButtonBox.Close).setText("Закрыть")
        b.rejected.connect(self.reject); lay.addWidget(b)


# ---------- поиск по фамилии / наименованию ----------
class SearchDialog(QDialog):
    add_requested = Signal(dict)

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Поиск дел по фамилии или наименованию")
        self.resize(1150, 680)
        self.query = QLineEdit(); self.query.setPlaceholderText("Фамилия или наименование организации (например: Глухов, ИНЖСИСТЕМС)")
        self.category = QComboBox(); self.category.addItems(list(sudrf.DELO_IDS))
        go = QPushButton("Искать"); go.clicked.connect(self.search)
        top = QHBoxLayout(); top.addWidget(self.query, 3); top.addWidget(self.category, 1); top.addWidget(go)

        self.courts = QListWidget()
        avail = lambda c: c["platform"] == "sudrf" and bool(c["url"])
        for c in sorted(db.courts(only_enabled=True), key=lambda c: not avail(c)):
            it = QListWidgetItem(c["name"] + ("" if c["url"] else "  (адрес сайта не указан)"))
            it.setData(Qt.UserRole, c["id"])
            ok = c["platform"] == "sudrf" and bool(c["url"])
            it.setFlags((it.flags() | Qt.ItemIsUserCheckable) if ok else Qt.NoItemFlags)
            it.setCheckState(Qt.Checked if ok else Qt.Unchecked)
            self.courts.addItem(it)
        self.courts.setMaximumHeight(150)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Суд", "№ дела", "Поступило", "Категория / стороны", "Судья", "Решение", "Дата решения"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        for i, w in enumerate([200, 150, 80, 380, 150, 180]):
            self.table.setColumnWidth(i, w)
        self.table.setWordWrap(True)
        add = QPushButton("Добавить выбранное дело в мониторинг"); add.clicked.connect(self.add_selected)
        self.status = QLabel("")

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(QLabel("Суды для поиска (перечень и галочки по умолчанию задаются на вкладке «Суды»). "
                             "Каждый сайт запрашивает собственный проверочный код."))
        lay.addWidget(self.courts); lay.addWidget(self.table); lay.addWidget(self.status); lay.addWidget(add)
        self.rows = []

    def search(self):
        q = self.query.text().strip()
        if len(q) < 3:
            QMessageBox.information(self, "Поиск", "Введите не менее трёх символов."); return
        delo_id = sudrf.DELO_IDS[self.category.currentText()]
        session = sudrf.Session()
        self.rows = []; self.table.setRowCount(0)
        errors = []
        for i in range(self.courts.count()):
            it = self.courts.item(i)
            if it.checkState() != Qt.Checked:
                continue
            court = self.db.court(it.data(Qt.UserRole))
            self.status.setText(f"Поиск: {court['name']}…"); QApplication.processEvents()
            try:
                found = run_search(self, session, court, delo_id, name=q)
            except sudrf.SudrfError as e:
                errors.append(f"{court['name']}: {e}"); continue
            for r in found or []:
                self.rows.append((court, r))
                n = self.table.rowCount(); self.table.insertRow(n)
                for col, v in enumerate([court["name"], r.number, r.entry_date, r.parties, r.judge, r.decision, r.decision_date]):
                    cell = QTableWidgetItem(v); cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                    self.table.setItem(n, col, cell)
            self.table.resizeRowsToContents()
        self.status.setText(f"Найдено дел: {len(self.rows)}." + (" Ошибки: " + "; ".join(errors) if errors else ""))

    def add_selected(self):
        r = self.table.currentRow()
        if r < 0:
            return
        court, row = self.rows[r]
        self.add_requested.emit({
            "court_id": court["id"], "url": row.url, "number": row.number,
            "category": self.category.currentText(),
            "parties": row.parties.replace("\n", "; "),
        })
