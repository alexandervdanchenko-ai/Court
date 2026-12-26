"""Вкладка карточки дела «Суммы»: заявленные к взысканию, взысканные и полученные суммы, расчёт по ст. 236 ТК РФ;
калькуляторы (ст. 236 ТК РФ, рабочие дни) — в отдельном окне CalculatorsWindow."""
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from . import calc236 as C

COLS = ["Статус", "Вид", "Наименование", "Расчёт / формула", "Сумма", "Ст. 236", "Итого", "Внёс"]


def _r(v):
    """Сумма с копейками: 638602.35 -> «638 602,35 ₽»."""
    return C.rub_kop(C.kop(f"{v:.2f}")) + " ₽"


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
        from PySide6.QtWidgets import QScrollArea
        body = QWidget()
        f = QFormLayout(body)
        self.form = f
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(body)
        scroll.setFrameShape(QScrollArea.NoFrame)
        outer = QVBoxLayout(self); outer.addWidget(scroll, 1)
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
        self.mode_help = QLabel(""); self.mode_help.setWordWrap(True); self.mode_help.setStyleSheet("color:#667085")
        f.addRow("", self.mode_help)
        amt = C.rub_kop(r["amount_kop"]) if r.get("amount_kop") is not None else r.get("amount")
        f.addRow("Сумма, ₽:", line("amount", "например 638 602,35", amt if amt is not None else ""))
        f.addRow("Средний дневной заработок, ₽:", line("rate", "например 6 722,13"))
        f.addRow("Период с:", line("date_from", "ДД.ММ.ГГГГ", _fmt_date(r.get("date_from"))))
        f.addRow("Период по:", line("date_to", "ДД.ММ.ГГГГ; пусто — по сегодня (сумма растёт каждый день)",
                                    _fmt_date(r.get("date_to"))))
        f.addRow("Количество (вручную):", line("units", "вместо подсчёта по датам"))
        f.addRow("Срок выплаты зарплаты:", line("due_day", "число следующего месяца (по умолчанию 15)"))
        f.addRow("Аванс (дважды в месяц):", line("advance_day", "число текущего месяца — за 1–15 число; пусто — раз в месяц"))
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
        f.addRow("Основание:", line("basis", "например: ст. 394 ТК РФ, п. 9 Положения, утв. ПП РФ от 24.04.2025 № 540"))
        f.addRow("Формула:", line("formula", "например: 6 722,13 × 95 раб. дн."))
        inc = r.get("increment_kop")
        f.addRow("Прирост после даты расчёта, ₽:", line("increment", "например 6 722,13", C.rub_kop(inc) if inc else ""))
        self.unit = QComboBox()
        self.unit.addItem("", "")
        for k, v in C.INCREMENT_UNITS.items():
            self.unit.addItem(f"за {v}", k)
        self.unit.setCurrentIndex(max(0, self.unit.findData(r.get("increment_unit") or "")))
        self.unit.currentIndexChanged.connect(self.preview)
        f.addRow("Единица прироста:", self.unit)
        f.addRow("Дата расчёта (начало прироста):", line("base_date", "ДД.ММ.ГГГГ", _fmt_date(r.get("base_date"))))
        self.included = QCheckBox("Учитывать в итогах")
        self.included.setChecked(bool(r.get("included", 1)))
        f.addRow("", self.included)
        f.addRow("Примечание:", line("note"))
        self.result = QLabel(""); self.result.setWordWrap(True)
        self.result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        f.addRow("Итог:", self.result)
        self.view = QPlainTextEdit(); self.view.setReadOnly(True); self.view.setMinimumHeight(150)
        f.addRow("Расчёт:", self.view)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Сохранить"); bb.button(QDialogButtonBox.Cancel).setText("Отмена")
        bb.accepted.connect(self._ok); bb.rejected.connect(self.reject)
        outer.addWidget(bb)
        for cb in (self.status, self.kind, self.mode):
            cb.currentIndexChanged.connect(self.preview)
        self.mode.currentIndexChanged.connect(self._mode_rows)
        for combo in (self.status, self.kind, self.mode, self.unit):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
            combo.setToolTip(combo.currentText())
            combo.currentTextChanged.connect(combo.setToolTip)
        self.i236.setAccessibleName(self.i236.text())
        self.i236.setToolTip(self.i236.text())
        self.i236.setText("Компенсация по ст. 236 ТК РФ")
        self.form.setContentsMargins(6, 6, 6, 6)
        self.form.setRowWrapPolicy(QFormLayout.WrapAllRows)
        self._mode_rows()
        self.resize(720, 760)
        self.preview()

    def _mode_rows(self, *_):
        """Поля по способу расчёта: фиксированная сумма — «Сумма»; средний дневной / месячный заработок — свой
        размер заработка, период и (для месячного) дни выплаты."""
        m = self.mode.currentData()
        f = self.form
        vis = {"amount": m == "fixed", "rate": m != "fixed", "units": m != "fixed",
               "due_day": m == "monthly", "advance_day": m == "monthly"}
        for k, on in vis.items():
            f.setRowVisible(self.e[k], on)
        lab = f.labelForField(self.e["rate"])
        if lab is not None:
            lab.setText(C.RATE_LABELS.get(m, "Размер, ₽:"))
        ul = f.labelForField(self.e["units"])
        if ul is not None:
            ul.setText({"workdays": "Рабочих дней (вручную):", "monthly": "Месяцев (вручную):",
                        "days": "Календарных дней (вручную):"}.get(m, "Количество (вручную):"))
        self.e["rate"].setPlaceholderText({"workdays": "средний дневной заработок, например 6 722,13",
                                           "monthly": "средний месячный заработок, например 85 000",
                                           "days": "сумма за один календарный день"}.get(m, ""))
        self.mode_help.setText(C.MODE_HELP.get(m, ""))

    def values(self):
        v = {k: w.text().strip() for k, w in self.e.items()}
        v.update(status=self.status.currentData(), kind=self.kind.currentData(), mode=self.mode.currentData(),
                 title=self.title.text().strip(), interest236=self.i236.isChecked())
        v["due_day"] = int(v["due_day"]) if v.get("due_day", "").isdigit() else None
        v["advance_day"] = int(v["advance_day"]) if v.get("advance_day", "").isdigit() else None
        try:
            v["amount_kop"] = C.kop(v["amount"]) if v.get("amount") else None
            v["increment_kop"] = C.kop(v.pop("increment")) if v.get("increment") else None
        except Exception:  # noqa — неверная сумма: сообщается при сохранении
            v.pop("increment", None); v["amount_kop"] = None
        v["increment_unit"] = self.unit.currentData() or ""
        v["included"] = self.included.isChecked()
        for k in ("date_from", "date_to", "interest_from", "paid_on", "decision_date", "base_date"):
            d = C._d(v.get(k))
            v[k] = d.isoformat() if d else ""
        return v

    def preview(self, *_):
        try:
            r = C.compute(self.values(), db=self.db)
            self.view.setPlainText("\n".join(r["lines"]) or "Заполните сумму или размер заработка и период.")
            tot = r["principal"] + r["interest"]
            self.result.setText(f"<b>{_r(r['principal'])}</b>"
                                + (f" + ст. 236 ТК РФ {_r(r['interest'])} = <b>{_r(tot)}</b>" if r["interest"] else ""))
        except Exception as ex:  # noqa — неполные данные при вводе
            self.view.setPlainText(f"Расчёт невозможен: {ex}"); self.result.setText("")

    def _ok(self):
        v = self.values()
        bad = [k for k in ("date_from", "date_to", "interest_from", "paid_on", "decision_date", "base_date")
               if self.e[k].text().strip() and not v[k]]
        for k in ("amount", "increment", "rate", "manual_amount", "manual_interest"):
            t = self.e[k].text().strip()
            if t:
                try:
                    C.kop(t)
                except Exception:  # noqa
                    QMessageBox.warning(self, "Сумма по делу", f"Сумма «{t}» не распознана (например 638 602,35)."); return
        if bad:
            QMessageBox.warning(self, "Сумма по делу", "Даты указываются в виде ДД.ММ.ГГГГ."); return
        self.accept()


class ReceiptDialog(QDialog):
    """Получение денег по делу — одной суммой, без разбивки по видам требований (исполнительное производство
    гасит задолженность в целом)."""

    def __init__(self, row=None, parent=None, amount=None, note=""):
        super().__init__(parent)
        self.setWindowTitle("Получено по делу")
        r = dict(row) if row else {}
        f = QFormLayout(self)
        self.date = QLineEdit(_fmt_date(r.get("paid_date")) or date.today().strftime("%d.%m.%Y"))
        self.date.setPlaceholderText("ДД.ММ.ГГГГ")
        a = C.rub_kop(r["amount_kop"]) if r.get("amount_kop") is not None else (amount or "")
        self.amount = QLineEdit(str(a)); self.amount.setPlaceholderText("например 150 000,00")
        self.way = QComboBox(); self.way.setEditable(True)
        self.way.addItems(C.RECEIPT_WAYS)
        if r.get("way"):
            self.way.setCurrentText(r["way"])
        self.document = QLineEdit(r.get("document") or "")
        self.document.setPlaceholderText("платёжное поручение, № исполнительного производства, инкассовое поручение…")
        self.note = QLineEdit(r.get("note") or note)
        f.addRow("Дата получения:", self.date)
        f.addRow("Сумма, ₽:", self.amount)
        f.addRow("Способ:", self.way)
        f.addRow("Документ:", self.document)
        f.addRow("Примечание:", self.note)
        hint = QLabel("Сумма вносится целиком, без разбивки на зарплату, средний заработок, моральный вред и т. п.: "
                      "в исполнительном производстве погашается задолженность в целом. Осталось получить = "
                      "взыскано по решениям − получено.")
        hint.setWordWrap(True); hint.setStyleSheet("color:#667085")
        f.addRow(hint)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Сохранить"); bb.button(QDialogButtonBox.Cancel).setText("Отмена")
        bb.accepted.connect(self._ok); bb.rejected.connect(self.reject)
        f.addRow(bb)
        self.resize(560, 0)

    def values(self):
        d = C._d(self.date.text())
        return {"paid_date": d.isoformat() if d else None, "amount_kop": C.kop(self.amount.text()),
                "way": self.way.currentText().strip(), "document": self.document.text().strip(),
                "note": self.note.text().strip()}

    def _ok(self):
        if not C._d(self.date.text()):
            QMessageBox.warning(self, "Получено", "Дата указывается в виде ДД.ММ.ГГГГ."); return
        try:
            if C.kop(self.amount.text()) <= 0:
                raise ValueError
        except Exception:  # noqa
            QMessageBox.warning(self, "Получено", "Укажите полученную сумму (например 150 000,00)."); return
        self.accept()


class WorkdaysBox(QGroupBox):
    """Калькулятор рабочих дней по производственному календарю."""

    def __init__(self, db, parent=None):
        super().__init__("Рабочие дни в периоде (производственный календарь, пятидневная неделя)", parent)
        self.db = db
        lay = QVBoxLayout(self)
        h = QHBoxLayout()
        self.a = QLineEdit(); self.a.setPlaceholderText("с ДД.ММ.ГГГГ")
        self.b = QLineEdit(date.today().strftime("%d.%m.%Y")); self.b.setPlaceholderText("по ДД.ММ.ГГГГ")
        self.res = QLabel(""); self.res.setTextInteractionFlags(Qt.TextSelectableByMouse); self.res.setWordWrap(True)
        for w in (self.a, self.b):
            w.setMinimumWidth(max(110, w.fontMetrics().horizontalAdvance("88.88.8888") + 32))
            w.setMaximumWidth(150); w.textChanged.connect(self.calc)
        h.addWidget(QLabel("с")); h.addWidget(self.a); h.addWidget(QLabel("по")); h.addWidget(self.b)
        h.addStretch(); lay.addLayout(h); lay.addWidget(self.res)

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
    """Калькулятор ст. 236 ТК РФ: разовая сумма или начисление по нарастающей — ежемесячно или дважды в месяц
    (аванс и окончательный расчёт), с процентами по каждой выплате."""

    def __init__(self, db, parent=None):
        super().__init__("Калькулятор ст. 236 ТК РФ", parent)
        self.db = db
        self.mode = QComboBox()
        self.mode.addItem("Разовая сумма", "once")
        self.mode.addItem("Ежемесячно (зарплата за месяц)", "monthly")
        self.mode.addItem("Дважды в месяц (аванс и зарплата)", "half")
        self.sum = QLineEdit(); self.sum.setPlaceholderText("сумма / в месяц, ₽")
        self.d1 = QLineEdit(); self.d1.setPlaceholderText("период с ДД.ММ.ГГГГ")
        self.d2 = QLineEdit(); self.d2.setPlaceholderText("по ДД.ММ.ГГГГ")
        self.due = QLineEdit(); self.due.setPlaceholderText("срок выплаты ДД.ММ.ГГГГ")
        self.pay = QLineEdit("15"); self.pay.setPlaceholderText("зарплата: число след. мес.")
        self.adv = QLineEdit("30"); self.adv.setPlaceholderText("аванс: число тек. мес.")
        self.to = QLineEdit(date.today().strftime("%d.%m.%Y")); self.to.setPlaceholderText("проценты по ДД.ММ.ГГГГ")
        self.shift = QCheckBox("выплата накануне выходного (ч. 8 ст. 136)"); self.shift.setChecked(True)
        # Keep dates readable and long payment labels from forcing an off-screen dialog.
        row1 = QHBoxLayout()
        self.mode.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.mode.setMinimumContentsLength(20)
        self.mode.setToolTip(self.mode.currentText())
        self.mode.currentTextChanged.connect(self.mode.setToolTip)
        row1.addWidget(self.mode, 1); row1.addWidget(QLabel("Сумма, ₽")); row1.addWidget(self.sum)
        dates = QHBoxLayout()
        self.date_groups = {}
        for w, title in ((self.d1, "Период с"), (self.d2, "по"), (self.due, "Срок выплаты"), (self.to, "Проценты по")):
            w.setMinimumWidth(max(110, w.fontMetrics().horizontalAdvance("88.88.8888") + 32))
            w.setMaximumWidth(150)
            w.setToolTip(w.placeholderText())
            group = QWidget(); group_layout = QVBoxLayout(group)
            group_layout.setContentsMargins(0, 0, 0, 0); group_layout.setSpacing(2)
            label = QLabel(title); label.setBuddy(w)
            group_layout.addWidget(label); group_layout.addWidget(w)
            self.date_groups[w] = group
            dates.addWidget(group)
        dates.addStretch()
        self.sum.setMaximumWidth(150)
        row2 = QHBoxLayout()
        self.pay_label = QLabel("Зарплата:")
        self.adv_label = QLabel("Аванс:")
        self.pay_label.setToolTip("Зарплата — число следующего месяца")
        self.adv_label.setToolTip("Аванс — число текущего месяца")
        for label, w in ((self.pay_label, self.pay), (self.adv_label, self.adv)):
            label.setBuddy(w)
            w.setMinimumWidth(55); w.setMaximumWidth(65)
            w.setToolTip(label.toolTip())
            row2.addWidget(label); row2.addWidget(w)
        self.shift.setToolTip(self.shift.text())
        self.shift.setAccessibleName(self.shift.text())
        self.shift.setText("Накануне выходного")
        row2.addWidget(self.shift); row2.addStretch()
        self.res = QLabel(""); self.res.setTextInteractionFlags(Qt.TextSelectableByMouse); self.res.setWordWrap(True)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Период", "Начислено", "Срок выплаты", "Дней просрочки", "Проценты",
                                              "Ставки"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        for i, w in enumerate([180, 110, 100, 110, 110]):
            self.table.setColumnWidth(i, w)
        b_copy = QPushButton("Копировать расчёт"); b_copy.clicked.connect(self.copy)
        b_copy.setToolTip("Таблица расчёта — в буфер обмена (вставляется в Word и Excel)")
        top = QHBoxLayout(); top.addWidget(self.res, 1); top.addWidget(b_copy)
        lay = QVBoxLayout(self)
        lay.addLayout(row1); lay.addLayout(dates); lay.addLayout(row2)
        lay.addLayout(top); lay.addWidget(self.table, 1)
        for w in (self.sum, self.d1, self.d2, self.due, self.pay, self.adv, self.to):
            w.textChanged.connect(self.calc)
        self.mode.currentIndexChanged.connect(self.calc)
        self.shift.toggled.connect(self.calc)
        self.rows = []
        self.calc()

    def calc(self, *_):
        m = self.mode.currentData()
        once = m == "once"
        self.due.setVisible(once); self.date_groups[self.due].setVisible(once)
        for w in (self.d1, self.d2):
            w.setVisible(not once); self.date_groups[w].setVisible(not once)
        for w in (self.pay, self.shift):
            w.setVisible(not once)
        self.adv.setVisible(m == "half")
        self.pay_label.setVisible(not once); self.adv_label.setVisible(m == "half")
        s, b = C._num(self.sum.text()), C._d(self.to.text())
        self.rows = []
        if not s or not b:
            self.res.setText("Укажите сумму и дату, по которую считать проценты."); self.table.setRowCount(0); return
        table = C.rates(self.db)
        if once:
            a = C._d(self.due.text())
            if not a:
                self.res.setText("Укажите последний день срока выплаты."); self.table.setRowCount(0); return
            v, rr = C.interest236(s, a, b, table)
            self.rows = [(None, None, s, a, sum(x[2] for x in rr), v, rr)]
        else:
            d1, d2 = C._d(self.d1.text()), C._d(self.d2.text())
            if not d1 or not d2:
                self.res.setText("Укажите период работы, за который начислялась зарплата."); self.table.setRowCount(0); return
            pay = int(self.pay.text()) if self.pay.text().isdigit() else 15
            adv = (int(self.adv.text()) if self.adv.text().isdigit() else 30) if m == "half" else None
            for a1, b1, amt, due in C.schedule(s, d1, d2, pay, adv, self.db, self.shift.isChecked()):
                v, rr = C.interest236(amt, due, b, table)
                self.rows.append((a1, b1, amt, due, sum(x[2] for x in rr), v, rr))
        self.table.setRowCount(len(self.rows) + 1)
        tot_s = tot_v = 0.0
        for i, (a1, b1, amt, due, n, v, rr) in enumerate(self.rows):
            per = f"{a1:%d.%m.%Y}–{b1:%d.%m.%Y}" if a1 else "—"
            rates_txt = "; ".join(f"{x:%d.%m}–{y:%d.%m}: {nn} дн. × {C.num(r)}%/{dv}" for x, y, nn, r, dv, _ in rr)
            vals = [per, C.rub(amt), due.strftime("%d.%m.%Y"), str(n), C.rub(v), rates_txt]
            for j, t in enumerate(vals):
                it = QTableWidgetItem(t)
                if j in (1, 3, 4):
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if j == 5:
                    it.setToolTip("\n".join(f"{x:%d.%m.%Y}–{y:%d.%m.%Y}: {nn} дн. × {C.num(r)}% × 1/{dv} = {C.rub(sv)}"
                                            for x, y, nn, r, dv, sv in rr))
                self.table.setItem(i, j, it)
            tot_s += amt; tot_v += v
        for j, t in enumerate(["Итого", C.rub(tot_s), "", "", C.rub(tot_v), ""]):
            it = QTableWidgetItem(t)
            f = it.font(); f.setBold(True); it.setFont(f)
            if j in (1, 4):
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(len(self.rows), j, it)
        self.res.setText(f"Компенсация по ст. 236 ТК РФ по {b:%d.%m.%Y}: <b>{C.rub(tot_v)}</b> на сумму {C.rub(tot_s)}"
                         + (f" ({len(self.rows)} {'выплата' if len(self.rows) == 1 else 'выплат'})" if not once else ""))

    def copy(self):
        from PySide6.QtGui import QGuiApplication
        lines = ["\t".join(self.table.horizontalHeaderItem(j).text() for j in range(self.table.columnCount()))]
        for i in range(self.table.rowCount()):
            lines.append("\t".join((self.table.item(i, j).text() if self.table.item(i, j) else "")
                                   for j in range(self.table.columnCount())))
        QGuiApplication.clipboard().setText("\n".join(lines))


class CalculatorsWindow(QDialog):
    """Отдельное окно калькуляторов: компенсация по ст. 236 ТК РФ (разовая сумма, ежемесячно, дважды в месяц) и
    рабочие дни по производственному календарю. Открывается из вкладки «Суммы» карточки дела и из главного окна."""

    def __init__(self, db, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QTabWidget
        self.db = db
        self.setWindowTitle("Калькуляторы: ст. 236 ТК РФ, рабочие дни")
        self.calc236 = Calc236Box(db)
        self.calc236.setTitle("")
        self.workdays = WorkdaysBox(db)
        self.workdays.setTitle("")
        wd = QWidget(); wl = QVBoxLayout(wd); wl.addWidget(self.workdays); wl.addStretch()
        self.tabs = QTabWidget()
        self.tabs.addTab(self.calc236, "Компенсация по ст. 236 ТК РФ")
        self.tabs.addTab(wd, "Рабочие дни (производственный календарь)")
        note = QLabel("Ставки Банка России и производственный календарь встроены в программу и обновляются "
                      "автоматически. Ctrl+1 / Ctrl+2 — переключение калькуляторов.")
        note.setToolTip(note.text())
        note.setText("Ставки и календарь обновляются автоматически. Ctrl+1 / Ctrl+2")
        note.setWordWrap(True); note.setStyleSheet("color:#667085")
        bb = QDialogButtonBox(QDialogButtonBox.Close); bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.Close).setText("Закрыть")
        lay = QVBoxLayout(self); lay.addWidget(self.tabs, 1); lay.addWidget(note); lay.addWidget(bb)
        from . import hotkeys as HK
        HK.bind(self, "Ctrl+1", lambda: self.tabs.setCurrentIndex(0))
        HK.bind(self, "Ctrl+2", lambda: self.tabs.setCurrentIndex(1))
        try:
            w, h = [int(x) for x in (db.get_setting("calc_window_size", "") or "").split(",")]
            self.resize(max(w, 600), max(h, 400))
        except ValueError:
            self.resize(1100, 640)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        try:
            self.db.set_setting("calc_window_size", f"{self.width()},{self.height()}")
        except Exception:  # noqa
            pass

    def prefill(self, row):
        """Подставить в калькулятор ст. 236 данные строки вкладки «Суммы» (сумма, период, дни выплаты)."""
        if not row:
            return
        k = row.keys()
        g = lambda key: row[key] if key in k else None  # noqa: E731
        b = self.calc236
        mode = g("mode")
        if mode == "monthly" and g("rate"):
            b.sum.setText(C.num(g("rate")))
            b.d1.setText(_fmt_date(g("date_from")) or ""); b.d2.setText(_fmt_date(g("date_to")) or "")
            if g("due_day"):
                b.pay.setText(str(g("due_day")))
            if g("advance_day"):
                b.adv.setText(str(g("advance_day")))
            b.mode.setCurrentIndex(2 if g("advance_day") else 1)
        else:
            amt = g("amount") or 0
            if g("amount_kop") is not None:
                amt = g("amount_kop") / 100
            if amt:
                b.sum.setText(C.num(amt))
            b.mode.setCurrentIndex(0)
        self.tabs.setCurrentIndex(0)
        b.calc()


def open_calculators(db, parent=None, row=None):
    """Открыть (или вывести на передний план) окно калькуляторов; row — строка «Сумм» для подстановки."""
    from .ui_windows import _alive, _by_key, raise_window, show_window
    old = _by_key.get(("calculators",))
    if old is not None and _alive(old) and old.isVisible():
        old.prefill(row)
        return raise_window(old)
    w = CalculatorsWindow(db, parent)
    w.prefill(row)
    return show_window(w, key=("calculators",))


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
        for i, w in enumerate([95, 175, 250, 230, 105, 90, 105]):
            self.table.setColumnWidth(i, w)
        self.table.doubleClicked.connect(self.edit)
        self.table.itemSelectionChanged.connect(self.show_detail)
        self.total = QLabel(""); self.total.setWordWrap(True)
        self.meta = QLabel(""); self.meta.setWordWrap(True); self.meta.setStyleSheet("color:#667085")
        self.detail = QPlainTextEdit(); self.detail.setReadOnly(True); self.detail.setMaximumHeight(130)
        b_add = QPushButton("Добавить…"); b_add.clicked.connect(self.add)
        b_edit = QPushButton("Изменить…"); b_edit.clicked.connect(self.edit)
        b_del = QPushButton("Удалить"); b_del.setProperty("class", "danger"); b_del.clicked.connect(self.delete)
        b_ref = QPushButton("Обновить"); b_ref.clicked.connect(self.reload)
        b_ref.setToolTip("Перечитать вкладку (например, после того как ИИ-помощник внёс расчёт через set_sums)")
        b_award = QPushButton("Отметить как взысканное"); b_award.clicked.connect(self.award)
        b_award.setToolTip("Требование удовлетворено решением суда: запись переходит в «Взыскано»; "
                           "сумму из решения можно указать вручную")
        b_got = QPushButton("Отметить как полученное…"); b_got.clicked.connect(self.receive_row)
        b_got.setToolTip("Деньги по выбранной строке поступили: запись в графу «Получено» на сумму строки "
                         "(сумму и дату можно исправить)")
        b_calc = QPushButton("Калькуляторы…"); b_calc.clicked.connect(self.calculators)
        b_calc.setToolTip("Отдельное окно: компенсация по ст. 236 ТК РФ (разовая сумма, ежемесячно, дважды в месяц) и "
                          "рабочие дни по производственному календарю; данные выбранной строки подставляются (Ctrl+L)")
        from .ui_common import FlowLayout
        from PySide6.QtWidgets import QSizePolicy
        class _ActionRow(QWidget):
            def __init__(self, controls):
                super().__init__()
                self.flow = FlowLayout(self, spacing=6)
                for control in controls:
                    self.flow.addWidget(control)
                self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

            def resizeEvent(self, event):
                super().resizeEvent(event)
                height = self.flow.heightForWidth(event.size().width())
                if height != self.minimumHeight():
                    self.setFixedHeight(height)

        for button, text in ((b_award, "Взыскано"), (b_got, "Получено…")):
            button.setAccessibleName(button.text())
            button.setText(text)
        actions = _ActionRow((b_add, b_edit, b_del, b_award, b_got, b_ref, b_calc))
        note = QLabel("Средний заработок за вынужденный прогул и задолженность, растущая каждый день, считаются по "
                      "сегодняшний день, если не указан конец периода. Ставки Банка России и производственный календарь "
                      "встроены в программу и обновляются автоматически.")
        note.setWordWrap(True); note.setStyleSheet("color:#667085")
        # таблица сумм, расшифровка и калькуляторы — с перетаскиваемыми границами; размеры запоминаются
        from PySide6.QtWidgets import QScrollArea, QSplitter
        top = QWidget(); tl = QVBoxLayout(top); tl.setContentsMargins(0, 0, 0, 0)
        tl.addWidget(self.table, 1); tl.addWidget(actions)
        self.detail.setMaximumHeight(16777215)
        bottom = QWidget(); btl = QVBoxLayout(bottom); btl.setContentsMargins(0, 0, 0, 0)
        btl.addWidget(self.detail, 1); btl.addWidget(note)
        # графа «Получено»: поступившие деньги одной суммой, без разбивки по видам требований
        self.rec = QTableWidget(0, 6)
        self.rec.setHorizontalHeaderLabels(["Дата", "Получено", "Осталось получить", "Способ", "Документ",
                                            "Примечание"])
        self.rec.verticalHeader().setVisible(False)
        self.rec.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.rec.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.rec.horizontalHeader().setStretchLastSection(True)
        for i, w in enumerate([95, 130, 140, 250, 270]):
            self.rec.setColumnWidth(i, w)
        self.rec.doubleClicked.connect(self.edit_receipt)
        r_add = QPushButton("Добавить получение…"); r_add.clicked.connect(lambda: self.add_receipt())
        r_edit = QPushButton("Изменить…"); r_edit.clicked.connect(self.edit_receipt)
        r_del = QPushButton("Удалить"); r_del.setProperty("class", "danger"); r_del.clicked.connect(self.delete_receipt)
        self.rec_total = QLabel("")
        r_add.setAccessibleName(r_add.text())
        r_add.setToolTip(r_add.text())
        r_add.setText("Добавить…")
        receipt_actions = _ActionRow((r_add, r_edit, r_del))
        recw = QGroupBox("Получено")
        recw.setToolTip("Поступления доверителю общей суммой, без разбивки по видам")
        self.rec_total.setWordWrap(True)
        rl = QVBoxLayout(recw)
        rl.addWidget(self.rec, 1)
        rl.addWidget(receipt_actions)
        rl.addWidget(self.rec_total)
        self.split = QSplitter(Qt.Vertical)
        self.split.setChildrenCollapsible(False)
        for w in (top, recw, bottom):
            self.split.addWidget(w)
        self.split.setStretchFactor(0, 3); self.split.setStretchFactor(1, 1); self.split.setStretchFactor(2, 1)
        self.split.setSizes([420, 170, 130])
        try:
            sizes = [int(x) for x in (db.get_setting("money_split3", "") or "").split(",") if x]
            if len(sizes) == 3:
                self.split.setSizes(sizes)
        except ValueError:
            pass
        self.split.splitterMoved.connect(lambda *_: db.set_setting("money_split3", ",".join(map(str, self.split.sizes()))))
        from . import hotkeys as HK
        HK.bind(self, "Ctrl+L", self.calculators, context=Qt.WidgetWithChildrenShortcut)
        HK.hint(b_calc, "Ctrl+L")
        self.meta.setMaximumHeight(16777215)
        head = QWidget(); hl = QVBoxLayout(head); hl.setContentsMargins(0, 0, 0, 0)
        hl.addWidget(self.total); hl.addWidget(self.meta)
        outer = QSplitter(Qt.Vertical); outer.setChildrenCollapsible(False)
        meta_scroll = QScrollArea(); meta_scroll.setWidgetResizable(True); meta_scroll.setWidget(head)
        meta_scroll.setFrameShape(QScrollArea.NoFrame)
        outer.addWidget(meta_scroll); outer.addWidget(self.split)
        outer.setStretchFactor(0, 0); outer.setStretchFactor(1, 1)
        try:
            osz = [int(x) for x in (db.get_setting("money_split_head", "") or "").split(",") if x]
            outer.setSizes(osz if len(osz) == 2 else [90, 600])
        except ValueError:
            outer.setSizes([90, 600])
        outer.splitterMoved.connect(lambda *_: db.set_setting("money_split_head", ",".join(map(str, outer.sizes()))))
        lay = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(outer)
        lay.addWidget(scroll)
        self.reload()

    def calculators(self):
        mid = self.current()
        row = next((r for r in self._rows() if r["id"] == mid), None) if mid else None
        open_calculators(self.db, self.window(), row)

    def showEvent(self, ev):
        super().showEvent(ev)
        self.reload()                         # изменения, внесённые ИИ-помощником, видны при открытии вкладки

    def _rows(self):
        return list(C.items(self.db, self.case_id))

    def reload(self):
        rows = self._rows()
        self.table.setRowCount(len(rows))
        for i, it in enumerate(rows):
            r = C.compute(it, db=self.db)
            mode = C.MODES.get(it["mode"], "")
            unit_rate = {"workdays": "в день", "monthly": "в месяц", "days": "за кал. день"}.get(it["mode"], "")
            calc = (f"{_r(it['rate'] or 0)} {unit_rate} × {C.num(r['units'])} {r['unit']}" if r["units"] is not None
                    else "") if it["mode"] != "fixed" else "сумма"
            if it["manual_amount"] is not None:
                calc += " (вручную)"
            if it["formula"]:
                calc = it["formula"]
            if it["increment_kop"]:
                calc += f"; +{C.rub_kop(it['increment_kop'])} за {C.INCREMENT_UNITS.get(it['increment_unit'], 'день')}"
            vals = [C.STATUSES.get(it["status"], it["status"]), C.KINDS.get(it["kind"], it["kind"]), it["title"] or "",
                    calc, _r(r["principal"]), _r(r["interest"]) if it["interest236"] else "—",
                    _r(r["principal"] + r["interest"]), it["source"] or "пользователь"]
            for j, v in enumerate(vals):
                item = QTableWidgetItem(v)
                item.setData(Qt.UserRole, it["id"])
                item.setToolTip(mode)
                if j >= 4:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if it["status"] == "awarded":
                    item.setForeground(QBrush(QColor("#067647")))
                if not it["included"]:
                    item.setForeground(QBrush(QColor("#98A2B3")))
                    item.setToolTip("Не учитывается в итогах")
                if j == 2 and it["basis"]:
                    item.setToolTip(f"Основание: {it['basis']}")
                self.table.setItem(i, j, item)
        from . import sums
        m = sums.meta(self.db, self.case_id)
        self.meta.setText(" · ".join(x for x in (
            f"Расчёт на {sums._ru(m['calc_date'])}" if m.get("calc_date") else "", m.get("source") or "",
            m.get("note") or "") if x))
        self.meta.setVisible(bool(m))
        case = self.db.case(self.case_id)
        g = sums.get_sums(self.db, case) if case is not None and rows else None
        t = C.case_totals(self.db, self.case_id)
        aw, pl = sum(t["awarded"].values()), sum(t["planned"].values())
        got = self._reload_receipts()
        parts = []
        if aw or got:
            parts.append(f"<b style='color:#B54708'>Осталось получить: {_r(max(aw - got, 0))}</b>")
        if pl:
            parts.append(f"<b style='color:#175CD3'>Заявлено к взысканию: {_r(pl)}</b>")
        self.total.setText("<br>".join(parts or ["Сумм по делу нет — «Добавить…»"])
                           + (f"<br>Итого имущественные требования: <b>{g['totals']['Итого имущественные требования']} ₽</b>"
                              f" · всего: <b>{g['totals']['Всего']} ₽</b> (на {g['totals_date']})" if g else ""))
        self.show_detail()

    def current(self):
        r = self.table.currentRow()
        it = self.table.item(r, 0) if r >= 0 else None
        return it.data(Qt.UserRole) if it else None

    def show_detail(self):
        mid = self.current()
        row = next((x for x in self._rows() if x["id"] == mid), None)
        if not row:
            self.detail.setPlainText(""); return
        extra = [x for x in (f"Основание: {row['basis']}" if row["basis"] else "",
                             f"Формула: {row['formula']}" if row["formula"] else "",
                             f"Период: {_fmt_date(row['date_from'])}–{_fmt_date(row['date_to'])}" if row["date_from"] or row["date_to"] else "",
                             f"Примечание: {row['note']}" if row["note"] else "",
                             f"Внёс: {row['source'] or 'пользователь'}") if x]
        self.detail.setPlainText("\n".join(C.compute(row, db=self.db)["lines"] + extra))

    def add(self):
        from .ui_windows import show_window

        def done(d):
            C.save(self.db, self.case_id, d.values()); self._reload_safe()
        show_window(MoneyItemDialog(self.db, None, self), on_accept=done)

    def edit(self, *_):
        from .ui_windows import show_window
        mid = self.current()
        row = next((x for x in self._rows() if x["id"] == mid), None)
        if row is None:
            return

        def done(d):
            C.save(self.db, self.case_id, d.values(), mid); self._reload_safe()
        show_window(MoneyItemDialog(self.db, row, self), on_accept=done, key=("money_item", mid))

    def _reload_safe(self):
        try:
            self.reload()
        except RuntimeError:          # вкладка уже закрыта — данные сохранены, обновлять нечего
            pass

    # ---- графа «Получено»
    def _reload_receipts(self):
        rows = list(C.receipts(self.db, self.case_id))
        self.rec.setRowCount(len(rows))
        total = 0
        t = C.case_totals(self.db, self.case_id)
        aw_kop = C.kop(f"{sum(t['awarded'].values()):.2f}")
        for i, r in enumerate(rows):
            total += r["amount_kop"] or 0
            left = _r(max(aw_kop - total, 0) / 100) if aw_kop else "—"
            vals = [_fmt_date(r["paid_date"]), _r((r["amount_kop"] or 0) / 100), left, r["way"] or "", r["document"] or "",
                    (r["note"] or "") + (f" (внёс: {r['source']})" if r["source"] and r["source"] != "пользователь" else "")]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v); it.setData(Qt.UserRole, r["id"])
                if j in (1, 2):
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if j == 2:
                    it.setToolTip("Остаток взысканного по решениям после этого получения "
                                  "(с учётом процентов по ст. 236 ТК РФ на сегодня)")
                self.rec.setItem(i, j, it)
        self.rec_total.setText(f"  Осталось получить: <b>{_r(max(aw_kop - total, 0) / 100)}</b>" if aw_kop else "")
        return total / 100

    def _rec_current(self):
        r = self.rec.currentRow()
        it = self.rec.item(r, 0) if r >= 0 else None
        return it.data(Qt.UserRole) if it else None

    def add_receipt(self, amount=None, note=""):
        from .ui_windows import show_window

        def done(d):
            C.save_receipt(self.db, self.case_id, d.values())
            self.db.add_change(self.case_id, f"Получено по делу: {_r(d.values()['amount_kop'] / 100)}", "Суммы")
            self._reload_safe()
        show_window(ReceiptDialog(None, self, amount, note), on_accept=done)

    def edit_receipt(self, *_):
        from .ui_windows import show_window
        rid = self._rec_current()
        row = next((r for r in C.receipts(self.db, self.case_id) if r["id"] == rid), None)
        if row is None:
            return

        def done(d):
            C.save_receipt(self.db, self.case_id, d.values(), rid); self._reload_safe()
        show_window(ReceiptDialog(row, self), on_accept=done, key=("receipt", rid))

    def delete_receipt(self):
        rid = self._rec_current()
        if rid and QMessageBox.question(self, "Получено", "Удалить запись о получении?") == QMessageBox.Yes:
            C.delete_receipt(self.db, rid); self.reload()

    def receive_row(self):
        mid = self.current()
        row = next((x for x in self._rows() if x["id"] == mid), None)
        if row is None:
            self.add_receipt(); return
        r = C.compute(row, db=self.db)
        self.add_receipt(C.rub_kop(C.kop(f"{r['principal'] + r['interest']:.2f}")),
                         f"по строке: {row['title'] or C.KINDS.get(row['kind'], '')}")

    def delete(self):
        mid = self.current()
        if mid and QMessageBox.question(self, "Суммы", "Удалить запись?") == QMessageBox.Yes:
            C.delete(self.db, mid); self.reload()

    def award(self):
        mid = self.current()
        if mid:
            C.save(self.db, self.case_id, {"status": "awarded"}, mid); self.reload()
