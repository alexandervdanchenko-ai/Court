"""Вкладка карточки дела «Исполнительные листы»: выданные листы (с сайта суда), запросы о выдаче, задержка."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QScrollArea, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from . import writs as WR

COLS = [("kind", "Вид", 140), ("source", "Источник", 120), ("requested", "Запрошен", 85), ("request_way", "Способ", 150),
        ("request_ref", "№ заявления", 130), ("issued", "Выдан", 85), ("number", "Номер листа", 150),
        ("recipient", "Получатель", 170), ("sent", "Направлен", 85), ("received", "Получен", 85), ("note", "Примечание", 220)]
STATE_COLORS = {"delayed": "#B42318", "need_request": "#B54708", "requested": "#175CD3", "issued": "#067647", "sent": "#067647"}


class WritDialog(QDialog):
    def __init__(self, row=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Исполнительный лист" if row else "Запрос исполнительного листа")
        r = dict(row) if row else {}
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        f = QFormLayout(body)
        f.setContentsMargins(0, 0, 0, 0)
        f.setRowWrapPolicy(QFormLayout.WrapLongRows)
        f.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        self.kind = QComboBox()
        for k, v in WR.KINDS.items():
            self.kind.addItem(v, k)
        self.kind.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.kind.setMinimumContentsLength(8)
        self.kind.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.kind.setCurrentIndex(max(0, self.kind.findData(r.get("kind") or "main")))
        self.way = QComboBox(); self.way.setEditable(True); self.way.addItems([""] + WR.WAYS)
        self.way.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.way.setMinimumContentsLength(8)
        self.way.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.way.setCurrentText(r.get("request_way") or "")
        self.e = {}
        f.addRow("Вид:", self.kind)
        for key, label, ph in (("requested", "Заявление подано:", "ДД.ММ.ГГГГ"), ("request_ref", "№ заявления / обращения:", ""),
                               ("issued", "Лист выдан:", "ДД.ММ.ГГГГ"), ("number", "Серия и номер листа:", "ФС № …"),
                               ("recipient", "Получатель:", "взыскатель, ФССП, банк, работодатель…"),
                               ("sent", "Направлен судом:", "ДД.ММ.ГГГГ"), ("received", "Получен:", "ДД.ММ.ГГГГ"),
                               ("note", "Примечание:", "")):
            w = QLineEdit(r.get(key) or ""); w.setPlaceholderText(ph); self.e[key] = w
            f.addRow(label, w)
            if key == "requested":
                f.addRow("Способ подачи:", self.way)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        outer.addWidget(bb)
        self.resize(520, 480)

    def values(self):
        v = {k: w.text().strip() for k, w in self.e.items()}
        v["kind"] = self.kind.currentData()
        v["request_way"] = self.way.currentText().strip()
        return v


class WritsPanel(QWidget):
    def __init__(self, db, case_id, parent=None):
        super().__init__(parent)
        self.db, self.case_id = db, case_id
        self.state = QLabel(); self.state.setWordWrap(True); self.state.setTextFormat(Qt.RichText)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels([t for _k, t, _w in COLS])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        for i, (_k, _t, w) in enumerate(COLS):
            self.table.setColumnWidth(i, w)
        self.table.doubleClicked.connect(self.edit)
        b_add = QPushButton("Добавить запрос или лист…"); b_add.clicked.connect(self.add)
        b_edit = QPushButton("Изменить…"); b_edit.clicked.connect(self.edit)
        b_del = QPushButton("Удалить"); b_del.setProperty("class", "danger"); b_del.clicked.connect(self.delete)
        b_upd = QPushButton("Обновить сведения"); b_upd.clicked.connect(self.refresh_from_site)
        b_upd.setToolTip("Обновить из сведений суда и обращений")
        self.b_doc = QPushButton("Подготовить документ (ИИ)…"); self.b_doc.clicked.connect(self.document)
        from .ui_common import FlowLayout
        self._actions = QWidget()
        bl = FlowLayout(spacing=6)
        self._actions.setLayout(bl)
        self._actions.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        for b in (b_add, b_edit, b_del, b_upd, self.b_doc):
            bl.addWidget(b)
        note = QLabel("Листы с сайта суда и заявления о выдаче, поданные через ГАС «Правосудие» и личный кабинет "
                      "mos-gorsud.ru, добавляются автоматически. Листы на взыскание государственной пошлины в бюджет "
                      "показываются отдельно и не считаются выдачей листа взыскателю.")
        note.setWordWrap(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._panel_scroll = QScrollArea()
        self._panel_scroll.setWidgetResizable(True)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.addWidget(self.state); lay.addWidget(self.table, 1)
        lay.addWidget(self._actions); lay.addWidget(note)
        self._panel_scroll.setWidget(body)
        outer.addWidget(self._panel_scroll)
        self.load()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_actions"):
            # Reserve every wrapped toolbar row; vertical scrolling handles
            # cramped workareas instead of letting the rows obscure the note.
            width = max(1, self.width() - 40)
            self._actions.setMinimumHeight(self._actions.layout().heightForWidth(width))

    def load(self):
        c = self.db.case(self.case_id)
        if c is None:
            return
        st = WR.state(self.db, c)
        color = STATE_COLORS.get(st["state"], "#475467")
        parts = []
        if st["title"]:
            parts.append(f"<b style='color:{color}'>{st['title'].capitalize()}</b>" + (f": {st['detail']}" if st["detail"] else ""))
        elif st["detail"]:
            parts.append(st["detail"])
        if st["force"]:
            parts.append(f"Вступление в законную силу: {st['force']}")
        if st["immediate"]:
            parts.append("Решение о восстановлении на работе подлежит немедленному исполнению (ст. 211 ГПК РФ).")
        for e in st["events"][-3:]:
            parts.append(f"Движение дела: {e['event_date'] or ''} — {e['name'] or ''}" + (f" ({e['result']})" if e["result"] else ""))
        if st["template"]:
            parts.append(f"Рекомендуется обращение по шаблону «{st['template']}» — кнопка «Подготовить документ (ИИ)».")
        elif st["state"] == "need_request":
            parts.append("Рекомендуется заявление о выдаче (направлении) исполнительного листа — кнопка «Подготовить документ (ИИ)».")
        self.state.setText("<br>".join(parts) or "Сведений об исполнительных листах нет.")
        self._st = st
        rows = WR.requests(self.db, self.case_id)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for j, (k, _t, _w) in enumerate(COLS):
                v = WR.KINDS.get(r[k], r[k]) if k == "kind" else (r[k] or "")
                it = QTableWidgetItem(str(v)); it.setData(Qt.UserRole, r["id"])
                self.table.setItem(i, j, it)

    def _current(self):
        r = self.table.currentRow()
        return self.table.item(r, 0).data(Qt.UserRole) if r >= 0 and self.table.item(r, 0) else None

    def add(self):
        from .ui_windows import show_window

        def done(d):
            v = d.values()
            WR.add(self.db, self.case_id, v.pop("kind"), requested=v["requested"], way=v["request_way"], ref=v["request_ref"],
                   issued=v["issued"], number=v["number"], recipient=v["recipient"], sent=v["sent"],
                   received=v["received"], note=v["note"])
            self._load_safe()
        show_window(WritDialog(parent=self), on_accept=done)

    def _load_safe(self):
        try:
            self.load()
        except RuntimeError:
            pass

    def edit(self, *_):
        wid = self._current()
        if wid is None:
            return
        row = self.db.conn.execute("SELECT * FROM writs WHERE id = ?", (wid,)).fetchone()
        from .ui_windows import show_window

        def done(d):
            WR.update(self.db, wid, **d.values())
            self._load_safe()
        show_window(WritDialog(row, self), on_accept=done, key=("writ", wid))

    def delete(self):
        wid = self._current()
        if wid is not None and QMessageBox.question(self, "Исполнительные листы", "Удалить запись?") == QMessageBox.Yes:
            WR.delete(self.db, wid)
            self.load()

    def refresh_from_site(self):
        c = self.db.case(self.case_id)
        n = WR.refresh_case(self.db, c) if c else 0
        self.load()
        QMessageBox.information(self, "Исполнительные листы", f"Новых записей: {n}. Сведения с сайта суда обновляются при "
                                                              "проверке дела.")

    def document(self):
        st = getattr(self, "_st", None) or {}
        tpl = st.get("template") or ("Заявление о выдаче исполнительного листа" if st.get("state") in ("need_request", "not_in_force", "none")
                                     else "Не выдан исполнительный лист")
        from .ui_ai import AIDialog
        from .ui_windows import show_window
        dlg = AIDialog(self.db, self.case_id, self.window())
        i = dlg.task.findData(tpl)
        if i >= 0:
            dlg.task.setCurrentIndex(i)
        show_window(dlg, key=("ai", self.case_id))
