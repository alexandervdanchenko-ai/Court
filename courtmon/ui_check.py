"""Проверка дел, окно капчи, поиск дел по фамилии или наименованию, просмотр движения дела."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QWidget, 
    QAbstractItemView, QApplication, QComboBox, QDialog, QDialogButtonBox,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from . import kartoteki as K
from . import monitor, sudrf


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


def run_search(parent, session, court, kart, **criteria):
    """Поиск в одном суде (с капчей, если сайт её требует). Возвращает список SearchRow или None, если суд пропущен."""
    kart = sudrf.complete_kartoteka(session, court["url"], kart)
    form_url = sudrf.search_form_url(court["url"], kart)
    for attempt in range(3):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            html = session.get(form_url)
        finally:
            QApplication.restoreOverrideCursor()
        png, cid = sudrf.extract_captcha(html)
        code = None
        if png:
            d = CaptchaDialog(png, court["name"], parent)
            if not d.exec():
                return None
            code = d.code.text().strip()
        url = sudrf.search_url(court["url"], kart, captcha=code, captchaid=session.captcha_id(cid),
                               **{k: v for k, v in criteria.items() if v})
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


def find_card_interactive(parent, db, case_id):
    """Разовый поиск карточки дела по номеру или УИД через форму поиска (с капчей)."""
    c = db.case(case_id)
    court = db.court(c["court_id"]) if c["court_id"] else None
    if not court or not court["url"]:
        QMessageBox.information(parent, "Нет адреса сайта",
                                f"Для суда «{c['court_name']}» не указан адрес сайта. Укажите его на вкладке «Суды» "
                                "либо вставьте в карточку дела ссылку на страницу дела.")
        return False
    if court["platform"] in ("vsrf", "ksrf"):
        from .ui_highcourt import HighCourtDialog
        from . import highcourt_search as HS
        # Заявитель — поисковый критерий; выбор всегда подтверждает пользователь.
        platform = court["platform"]
        number = (c["number"] or "").strip()
        dialog = HighCourtDialog(parent, platform=platform, fio="" if HS.number_matches(platform, number) else (c["client"] or ""),
                                 number=number if HS.number_matches(platform, number) else "")
        if not dialog.exec() or dialog.selected_card is None:
            return False
        try:
            HS.bind_existing(db, c, dialog.selected_card)
        except sudrf.SudrfError as e:
            QMessageBox.warning(parent, "Не удалось связать карточку", str(e))
            return False
        return True
    if court["platform"] == "mos-gorsud":
        from .gas import port_of
        if not (c["uid"] or c["number"]):
            QMessageBox.information(parent, "Нужен номер или УИД", "Укажите в карточке дела номер дела или УИД.")
            return False
        session = sudrf.Session()
        session.browser_port = port_of(db)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            url = monitor.find_mos_card(session, db, c)
        except monitor.NeedsCaptcha:
            url = None
        except sudrf.SudrfError as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(parent, "Ошибка", str(e)); return False
        QApplication.restoreOverrideCursor()
        if not url:
            QMessageBox.information(parent, "Не найдено", "Портал mos-gorsud.ru не нашёл дело с такими реквизитами. "
                                    "Откройте карточку дела на портале и вставьте её адрес в карточку дела в программе.")
            return False
        db.update_case_fields(case_id, url=url)
        return True
    if court["platform"] != "sudrf":
        QMessageBox.information(parent, "Пока недоступно", "Поиск на сайте этого суда пока не поддерживается.")
        return False
    kart = K.for_case(db, c["category"], court["level"])
    if not kart:
        QMessageBox.information(parent, "Картотека ещё не известна",
                                "Код картотеки для этого вида дел в этой инстанции программе пока не известен. "
                                "Вставьте в карточку дела ссылку на страницу дела: после первой проверки программа "
                                "запомнит картотеку и сможет искать в ней.")
        return False
    session = sudrf.Session()
    number = (c["number"] or "").split("~")[0].strip()
    try:
        rows = run_search(parent, session, court, kart, number="" if c["uid"] else number, uid=c["uid"] or "")
    except sudrf.SudrfError as e:
        QMessageBox.warning(parent, "Ошибка", str(e)); return False
    if rows is None:
        return False
    if not rows:
        QMessageBox.information(parent, "Не найдено", "Сайт суда не нашёл дело с такими реквизитами.")
        return False
    with_cursor = QApplication.instance() is not None
    if with_cursor:
        QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        row = monitor.pick_row(rows, number=number, uid=c["uid"], session=session, court_url=court["url"])
    finally:
        if with_cursor:
            QApplication.restoreOverrideCursor()
    if not monitor.bind_sudrf_search_row(db, c, row):
        QMessageBox.information(parent, "Уточните дело",
                                "Не подтверждено однозначное соответствие карточки делу. "
                                "Данные не изменены. Проверьте ссылку на сайте суда.")
        return False
    return True


# ---------- движение дела ----------
class EventsDialog(QDialog):
    def __init__(self, db, case_id, parent=None):
        super().__init__(parent)
        c = db.case(case_id)
        self.setWindowTitle(f"Движение дела {c['number'] or c['uid'] or ''}")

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
        from .ui_common import fit_to_screen
        fit_to_screen(self, 1000, 600)


# ---------- поиск по фамилии / наименованию ----------
class SearchDialog(QDialog):
    add_requested = Signal(dict)

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Поиск дел по фамилии или наименованию")

        self.query = QLineEdit(); self.query.setPlaceholderText("Значение для поиска (например: Иванов, Ромашка, 7700000000)")
        self.crit = QComboBox()
        for k, t in [("name", "Фамилия / наименование"), ("inn", "ИНН"), ("ogrn", "ОГРН"), ("ogrnip", "ОГРНИП"),
                     ("number", "Номер дела"), ("uid", "УИД"), ("number_i", "Номер дела в 1-й инстанции (апелляция)")]:
            self.crit.addItem(t, k)
        self.date_from = QLineEdit(); self.date_from.setPlaceholderText("поступило с (ДД.ММ.ГГГГ)")
        self.date_to = QLineEdit(); self.date_to.setPlaceholderText("по (ДД.ММ.ГГГГ)")
        self.date_from.setProperty("compactChars", 12)
        self.date_to.setProperty("compactChars", 12)
        self.kind = QComboBox()
        for k, t in K.KINDS.items():
            if k != "offense":
                self.kind.addItem(t, t)
        for combo in (self.kind, self.crit):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
        go = QPushButton("Искать"); go.clicked.connect(self.search)
        high = QPushButton("ВС РФ и КС РФ…"); high.clicked.connect(self.search_highcourts)
        high.setToolTip("Поиск по ФИО заявителя или номеру высшего суда с ручным выбором карточки")
        top = QVBoxLayout()
        r1 = QHBoxLayout(); r1.addWidget(QLabel("Вид дел:")); r1.addWidget(self.kind, 1)
        r1.addWidget(QLabel("Искать по:")); r1.addWidget(self.crit, 1)
        r2 = QHBoxLayout(); r2.addWidget(self.query, 3); r2.addWidget(QLabel("Поступило:"))
        r2.addWidget(self.date_from, 1); r2.addWidget(self.date_to, 1); r2.addWidget(go)
        high_row = QHBoxLayout(); high_row.addWidget(high); high_row.addStretch()
        self.date_from.setPlaceholderText("с ДД.ММ.ГГГГ"); self.date_to.setPlaceholderText("по ДД.ММ.ГГГГ")
        top.addLayout(r1); top.addLayout(r2); top.addLayout(high_row)

        from .ui_common import CourtTree
        self.courts = CourtTree(db, mode="select",
                                available=lambda c: (c["platform"] == "sudrf" and bool(c["url"])) or c["platform"] == "mos-gorsud")
        self.courts.setMinimumHeight(60)
        cb = QHBoxLayout()
        for text, slot in [("Отметить все", lambda: self.courts.set_all(True)), ("Снять все", lambda: self.courts.set_all(False)),
                           ("Развернуть", self.courts.expandAll), ("Свернуть", self.courts.collapseAll)]:
            bt = QPushButton(text); bt.clicked.connect(slot); cb.addWidget(bt)
        cb.addStretch()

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
        self.status.setTextFormat(Qt.PlainText)
        self.status.setProperty("boundedInfo", True)

        from PySide6.QtWidgets import QScrollArea, QFrame
        outer = QVBoxLayout(self)
        body = QWidget()
        lay = QVBoxLayout(body); lay.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(); scroll.setObjectName("searchContentScroll"); scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True); scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        lay.addLayout(top)
        lay.addWidget(QLabel("Суды для поиска (перечень и галочки по умолчанию задаются на вкладке «Суды»). "
                             "Если сайт требует проверочный код, программа покажет его (у кассационных судов кода нет). "
                             "Картотека выбирается по виду дела и уровню суда: первая инстанция, апелляция, кассация."))
        from PySide6.QtWidgets import QSplitter
        split = QSplitter(Qt.Vertical)
        top_w = QWidget(); tl = QVBoxLayout(top_w); tl.setContentsMargins(0, 0, 0, 0); tl.addLayout(cb); tl.addWidget(self.courts)
        split.addWidget(top_w); split.addWidget(self.table); split.setSizes([220, 400])
        lay.addWidget(split)
        outer.addWidget(self.status)
        outer.addWidget(add)
        from .ui_common import wrap_rows, fit_to_screen
        wrap_rows(self, min_width=300)
        fit_to_screen(self, 1150, 720)
        self.rows = []

    def search(self):
        q = self.query.text().strip()
        if len(q) < 3:
            QMessageBox.information(self, "Поиск", "Введите не менее трёх символов."); return
        key = self.crit.currentData()
        criteria = {key: q.upper() if key == "uid" else q,
                    "entry_from": self.date_from.text().strip(), "entry_to": self.date_to.text().strip()}
        session = sudrf.Session()
        self.rows = []; self.table.setRowCount(0)
        errors = []
        ids = self.courts.checked_ids()
        mos = [i for i in ids if (self.db.court(i)["platform"] or "") == "mos-gorsud"]
        if mos:
            errors += self._search_mos(session, key, q, set(mos))
        for court_id in [i for i in ids if i not in mos]:
            court = self.db.court(court_id)
            self.status.setText(f"Поиск: {court['name']}…"); QApplication.processEvents()
            try:
                if key == "number_i" and court["level"] == "district":
                    continue
                kart = K.for_case(self.db, self.kind.currentData(), court["level"])
                if not kart:
                    errors.append(f"{court['name']}: картотека «{self.kind.currentText()}» для этой инстанции ещё не известна")
                    continue
                found = run_search(self, session, court, kart, **criteria)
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

    def search_highcourts(self):
        from .ui_highcourt import HighCourtDialog
        from . import highcourt_search as HS
        query = self.query.text().strip()
        platform = "vsrf" if HS.number_matches("vsrf", query) else "ksrf" if HS.number_matches("ksrf", query) else None
        # Для нового поиска выбор суда не закреплён: пользователь сам указывает нужный.
        d = HighCourtDialog(self, fio=query if self.crit.currentData() == "name" and platform is None else "",
                            number=query if platform else "")
        if platform:
            d.platform.setCurrentIndex(d.platform.findData(platform))
        if not d.exec() or d.selected_card is None:
            return
        try:
            pre = HS.prefill_for(self.db, d.selected_card, self.kind.currentData())
        except sudrf.SudrfError as e:
            QMessageBox.warning(self, "Карточка высшего суда", str(e))
            return
        self.add_requested.emit(pre)

    def _add_row(self, court, r):
        self.rows.append((court, r))
        n = self.table.rowCount(); self.table.insertRow(n)
        for col, v in enumerate([court["name"], r.number, r.entry_date, r.parties, r.judge, r.decision, r.decision_date]):
            cell = QTableWidgetItem(v); cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(n, col, cell)

    def _search_mos(self, session, key, q, ids):
        """Суды г. Москвы: один запрос к поиску портала mos-gorsud.ru (капчи нет), результаты — по отмеченным судам."""
        from . import mosgorsud as MG
        from .gas import port_of
        crit = {"name": "participant", "number": "number", "uid": "uid"}.get(key)
        if not crit:
            return ["суды г. Москвы (mos-gorsud.ru): поиск по ИНН, ОГРН и номеру дела в 1-й инстанции порталом не "
                    "поддерживается — используйте фамилию (наименование), номер дела или УИД"]
        self.status.setText("Поиск: суды г. Москвы (mos-gorsud.ru)…"); QApplication.processEvents()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            found = MG.search(session, port_of(self.db), **{crit: q.upper() if crit == "uid" else q})
        except sudrf.SudrfError as e:
            return [f"суды г. Москвы (mos-gorsud.ru): {e}"]
        finally:
            QApplication.restoreOverrideCursor()
        for r in found:
            court = self.db.mos_court(r["url"], r["court"] or "")
            if court is None or court["id"] not in ids:
                continue
            parties = "; ".join(f"{a.capitalize()}: {b}" for a, b in r["parties"])
            number = r["number"] + (f" ~ {r['alt']}" if r["alt"] else "")
            self._add_row(court, sudrf.SearchRow(number, r["url"], "", "\n".join(x for x in (r["category"], parties) if x),
                                                  r["judge"], "", r["state"], []))
        return []

    def add_selected(self):
        r = self.table.currentRow()
        if r < 0:
            return
        court, row = self.rows[r]
        self.add_requested.emit({
            "court_id": court["id"], "url": row.url, "number": row.number,
            "category": self.kind.currentData(),
            "instance": {"regional": "Апелляция", "cassation": "Кассация"}.get(court["level"], "Первая инстанция"),
            "parties": row.parties.replace("\n", "; "),
        })
