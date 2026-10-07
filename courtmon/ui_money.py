"""Вкладка карточки дела «Суммы»: взысканные и планируемые к взысканию суммы, расчёт по ст. 236 ТК РФ,
калькулятор рабочих дней по производственному календарю."""
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from . import calc236 as C

COLS = ["Статус", "Вид", "Описание", "Расчёт", "Сумма", "Ст. 236", "Итого"]


def _fmt_date(s):
    d = C._d(s)
    return d.strftime("%d.%m.%Y") if d else ""


class MoneyItemDialog(QDialog):
    """Запись о сумме: вид, статус, способ расчёта, период, ставка, ст. 236, ручные значения."""

    def __init__(self, db, row=None, parent=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Сумма по делу")
        r = dict(row) if row else {}
        f = QFormLayout(self)
        self.status = QComboBox()
        for k, v in C.STATUSES.items():
            self.status.addItem(v, k)
        self.status.setCurrentIndex(max(0, self.status.findData(r.get("status") or "planned")))
        self.kind = QComboBox()
        for k, v in C.KINDS.items():
            self.kind.addItem(v, k)
        self.kind.setCurrentIndex(max(0, self.kind.findData(r.get("kind") or "salary")))
        self.title = QLineEdit(r.get("title") or "")
        self.title.setPlaceholderText("например: средний заработок за время вынужденного прогула")
        self.mode = QComboBox()
        for k, v in C.MODES.items():
            self.mode.addItem(v, k)
        self.mode.setCurrentIndex(max(0, self.mode.findData(r.get("mode") or "fixed")))
        self.e = {}

        def line(key, ph="", val=None):
            v = r.get(key) if val is None else val
            w = QLineEdit("" if v is None else (f"{v:g}" if isinstance(v, float) else str(v)))
            w.setPlaceholderText(ph); w.textChanged.connect(self.preview); self.e[key] = w
            return w
        f.addRow("Статус:", self.status)
        f.addRow("Вид:", self.kind)
        f.addRow("Описание:", self.title)
        f.addRow("Способ расчёта:", self.mode)
        f.addRow("Сумма, ₽:", line("amount", "для фиксированной суммы"))
        f.addRow("Ставка, ₽:", line("rate", "средний дневной заработок / оклад в месяц / сумма за день"))
        f.addRow("Период с:", line("date_from", "ДД.ММ.ГГГГ", _fmt_date(r.get("date_from"))))
        f.addRow("Период по:", line("date_to", "ДД.ММ.ГГГГ; пусто — по сегодня (сумма растёт каждый день)",
                                    _fmt_date(r.get("date_to"))))
        f.addRow("Количество (вручную):", line("units", "дней или месяцев — вместо подсчёта по датам"))
        f.addRow("Срок выплаты зарплаты:", line("due_day", "число следующего месяца (по умолчанию 15)"))
        self.i236 = QCheckBox("Начислять компенсацию по ст. 236 ТК РФ")
        self.i236.setChecked(bool(r.get("interest236")))
        self.i236.toggled.connect(self.preview)
        f.addRow("", self.i236)
        f.addRow("Последний день срока выплаты:", line("interest_from", "ДД.ММ.ГГГГ — проценты со следующего дня",
                                                        _fmt_date(r.get("interest_from"))))
        f.addRow("Выплачено (дата):", line("paid_on", "ДД.ММ.ГГГГ — расчёт процентов по эту дату",
                                            _fmt_date(r.get("paid_on"))))
        f.addRow("Дата решения суда:", line("decision_date", "для взысканных сумм", _fmt_date(r.get("decision_date"))))
        f.addRow("Сумма вручную, ₽:", line("manual_amount", "заменяет расчёт (например, сумма из решения суда)"))
        f.addRow("Ст. 236 вручную, ₽:", line("manual_interest", "заменяет расчёт компенсации"))
        f.addRow("Примечание:", line("note"))
        self.view = QPlainTextEdit(); self.view.setReadOnly(True); self.view.setMinimumHeight(150)
        f.addRow("Расчёт:", self.view)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok); bb.rejected.connect(self.reject)
        f.addRow(bb)
        for cb in (self.status, self.kind, self.mode):
            cb.currentIndexChanged.connect(self.preview)
        self.resize(640, 0)
        self.preview()

    def values(self):
        v = {k: w.text().strip() for k, w in self.e.items()}
        v.update(status=self.status.currentData(), kind=self.kind.currentData(), mode=self.mode.currentData(),
                 title=self.title.text().strip(), interest236=self.i236.isChecked())
        v["due_day"] = int(v["due_day"]) if v.get("due_day", "").isdigit() else None
        for k in ("date_from", "date_to", "interest_from", "paid_on", "decision_date"):
            d = C._d(v.get(k))
            v[k] = d.isoformat() if d else ""
        return v

    def preview(self, *_):
        try:
            r = C.compute(self.values(), db=self.db)
            self.view.setPlainText("\n".join(r["lines"]) or "Заполните сумму или ставку и период.")
        except Exception as ex:  # noqa — неполные данные при вводе
            self.view.setPlainText(f"Расчёт невозможен: {ex}")

    def _ok(self):
        v = self.values()
        bad = [k for k in ("date_from", "date_to", "interest_from", "paid_on", "decision_date")
               if self.e[k].text().strip() and not v[k]]
        if bad:
            QMessageBox.warning(self, "Сумма по делу", "Даты указываются в виде ДД.ММ.ГГГГ."); return
        self.accept()


class WorkdaysBox(QGroupBox):
    """Калькулятор рабочих дней по производственному календарю."""

    def __init__(self, db, parent=None):
        super().__init__("Рабочие дни в периоде (производственный календарь, пятидневная неделя)", parent)
        self.db = db
        h = QHBoxLayout(self)
        self.a = QLineEdit(); self.a.setPlaceholderText("с ДД.ММ.ГГГГ")
        self.b = QLineEdit(date.today().strftime("%d.%m.%Y")); self.b.setPlaceholderText("по ДД.ММ.ГГГГ")
        self.res = QLabel(""); self.res.setTextInteractionFlags(Qt.TextSelectableByMouse)
        for w in (self.a, self.b):
            w.setMaximumWidth(110); w.textChanged.connect(self.calc)
        h.addWidget(QLabel("с")); h.addWidget(self.a); h.addWidget(QLabel("по")); h.addWidget(self.b)
        h.addWidget(self.res, 1)

    def calc(self, *_):
        a, b = C._d(self.a.text()), C._d(self.b.text())
        if not a or not b or b < a:
            self.res.setText(""); return
        s = C.period_stats(a, b, self.db)
        txt = (f"рабочих дней: <b>{s['work']}</b> (в т. ч. сокращённых {s['short']}), календарных: {s['calendar']}, "
               f"выходных и праздничных: {s['off']}, часов при 40-часовой неделе: {s['hours40']}")
        if s["decree"]:
            txt += f"; из рабочих — {s['decree']} нерабочих дн. по указам Президента РФ с сохранением зарплаты"
        if s["no_calendar"]:
            txt += f"<br><span style='color:#B54708'>Нет производственного календаря на {', '.join(map(str, s['no_calendar']))} " \
                   "год — посчитано по выходным и праздникам ст. 112 ТК РФ без переносов.</span>"
        self.res.setText(txt)


class Calc236Box(QGroupBox):
    """Разовый расчёт компенсации по ст. 236 ТК РФ (без записи в дело)."""

    def __init__(self, db, parent=None):
        super().__init__("Калькулятор ст. 236 ТК РФ", parent)
        self.db = db
        h = QHBoxLayout(self)
        self.sum = QLineEdit(); self.sum.setPlaceholderText("сумма, ₽")
        self.due = QLineEdit(); self.due.setPlaceholderText("срок выплаты ДД.ММ.ГГГГ")
        self.to = QLineEdit(date.today().strftime("%d.%m.%Y")); self.to.setPlaceholderText("по ДД.ММ.ГГГГ")
        self.res = QLabel(""); self.res.setTextInteractionFlags(Qt.TextSelectableByMouse); self.res.setWordWrap(True)
        for w in (self.sum, self.due, self.to):
            w.setMaximumWidth(150); w.textChanged.connect(self.calc)
        h.addWidget(self.sum); h.addWidget(self.due); h.addWidget(self.to); h.addWidget(self.res, 1)

    def calc(self, *_):
        s, a, b = C._num(self.sum.text()), C._d(self.due.text()), C._d(self.to.text())
        if not s or not a or not b:
            self.res.setText(""); return
        v, rows = C.interest236(s, a, b, C.rates(self.db))
        self.res.setText(f"<b>{C.rub(v)}</b>; "
                         + "; ".join(f"{x:%d.%m.%y}–{y:%d.%m.%y}: {n} дн. × {r:g}%/{dv}" for x, y, n, r, dv, _s in rows[:6])
                         + (" …" if len(rows) > 6 else ""))
        self.res.setToolTip("\n".join(f"{x:%d.%m.%Y}–{y:%d.%m.%Y}: {n} дн. × {C.num(r)}% × 1/{dv} = {C.rub(s2)}"
                                      for x, y, n, r, dv, s2 in rows))


class MoneyPanel(QWidget):
    def __init__(self, db, case_id, parent=None):
        super().__init__(parent)
        self.db, self.case_id = db, case_id
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        for i, w in enumerate([95, 170, 240, 230, 110, 100]):
            self.table.setColumnWidth(i, w)
        self.table.doubleClicked.connect(self.edit)
        self.table.itemSelectionChanged.connect(self.show_detail)
        self.total = QLabel(""); self.total.setWordWrap(True)
        self.detail = QPlainTextEdit(); self.detail.setReadOnly(True); self.detail.setMaximumHeight(130)
        b_add = QPushButton("Добавить…"); b_add.clicked.connect(self.add)
        b_edit = QPushButton("Изменить…"); b_edit.clicked.connect(self.edit)
        b_del = QPushButton("Удалить"); b_del.clicked.connect(self.delete)
        b_award = QPushButton("Отметить как взысканное"); b_award.clicked.connect(self.award)
        b_award.setToolTip("Требование удовлетворено решением суда: запись переходит в «Взыскано»; "
                           "сумму из решения можно указать вручную")
        bl = QHBoxLayout()
        for b in (b_add, b_edit, b_del, b_award):
            bl.addWidget(b)
        bl.addStretch()
        note = QLabel("Средний заработок за вынужденный прогул и задолженность, растущая каждый день, считаются по "
                      "сегодняшний день, если не указан конец периода. Ставки Банка России и производственный календарь "
                      "встроены в программу и обновляются автоматически.")
        note.setWordWrap(True); note.setStyleSheet("color:#667085")
        lay = QVBoxLayout(self)
        lay.addWidget(self.total); lay.addWidget(self.table, 1); lay.addLayout(bl); lay.addWidget(self.detail)
        lay.addWidget(WorkdaysBox(db)); lay.addWidget(Calc236Box(db)); lay.addWidget(note)
        self.reload()

    def _rows(self):
        return list(C.items(self.db, self.case_id))

    def reload(self):
        rows = self._rows()
        self.table.setRowCount(len(rows))
        for i, it in enumerate(rows):
            r = C.compute(it, db=self.db)
            mode = C.MODES.get(it["mode"], "")
            calc = (f"{C.num(r['units'])} {r['unit']}" if r["units"] is not None else "") if it["mode"] != "fixed" else "сумма"
            if it["manual_amount"] is not None:
                calc += " (вручную)"
            vals = [C.STATUSES.get(it["status"], it["status"]), C.KINDS.get(it["kind"], it["kind"]), it["title"] or "",
                    calc, C.money(r["principal"]), C.money(r["interest"]) if it["interest236"] else "—",
                    C.money(r["principal"] + r["interest"])]
            for j, v in enumerate(vals):
                item = QTableWidgetItem(v)
                item.setData(Qt.UserRole, it["id"])
                item.setToolTip(mode)
                if j >= 4:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if it["status"] == "awarded":
                    item.setForeground(QBrush(QColor("#067647")))
                self.table.setItem(i, j, item)
        t = C.case_totals(self.db, self.case_id)
        aw, pl = sum(t["awarded"].values()), sum(t["planned"].values())
        self.total.setText(f"<b>Взыскано: {C.money(aw)}</b>" + (f" ({C.breakdown(t['awarded'])})" if aw else "")
                           + f"<br><b>К взысканию: {C.money(pl)}</b>" + (f" ({C.breakdown(t['planned'])})" if pl else ""))
        self.show_detail()

    def current(self):
        r = self.table.currentRow()
        it = self.table.item(r, 0) if r >= 0 else None
        return it.data(Qt.UserRole) if it else None

    def show_detail(self):
        mid = self.current()
        row = next((x for x in self._rows() if x["id"] == mid), None)
        self.detail.setPlainText("\n".join(C.compute(row, db=self.db)["lines"]) if row else "")

    def add(self):
        d = MoneyItemDialog(self.db, None, self)
        if d.exec():
            C.save(self.db, self.case_id, d.values()); self.reload()

    def edit(self, *_):
        mid = self.current()
        row = next((x for x in self._rows() if x["id"] == mid), None)
        if row is None:
            return
        d = MoneyItemDialog(self.db, row, self)
        if d.exec():
            C.save(self.db, self.case_id, d.values(), mid); self.reload()

    def delete(self):
        mid = self.current()
        if mid and QMessageBox.question(self, "Суммы", "Удалить запись?") == QMessageBox.Yes:
            C.delete(self.db, mid); self.reload()

    def award(self):
        mid = self.current()
        if mid:
            C.save(self.db, self.case_id, {"status": "awarded"}, mid); self.reload()
