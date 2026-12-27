"""Окно «Стороны спора»: сведения об участниках дела для искового заявления и форм подачи документов."""
from pathlib import Path
from collections import Counter
from html import escape

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QScrollArea, QSplitter,
                               QVBoxLayout, QWidget, QTabWidget)

from . import case_parties as P
from . import arb_participants as AP
from .ui_participants import SiteParticipantsWidget

LEVEL_TITLES = {"закон": "ст. 131 ГПК РФ", "если известно": "ст. 131 ГПК РФ — если известно", "формы": "формы подачи",
                "примечание": ""}


class PartiesWindow(QDialog):
    def __init__(self, db, case_id, parent=None):
        super().__init__(parent)
        self.db, self.case_id = db, case_id
        self.c = db.case(case_id)
        num = ((self.c["number"] or self.c["uid"] or "") if self.c else "").split("~")[0].strip()
        self.setWindowTitle(f"Стороны спора — № {num}")
        self.current = None
        self._dirty = False
        self._client_confirmed = False

        head = QLabel(f"<b>Дело № {escape(num)}</b> · {escape((self.c['court_name'] or '') if self.c else '')}<br>"
                      "Сведения об участниках — для искового заявления (ст. 131 ГПК РФ) и для форм подачи документов "
                      "в личном кабинете mos-gorsud.ru и в ГАС «Правосудие». Опубликованные сведения отдельно; "
                      "доверителя всегда выбирает пользователь.")
        head.setWordWrap(True)
        head.setToolTip(head.text())
        head.setAccessibleDescription(head.text())
        head.setText(f"<b>Дело № {escape(num)}</b> · {escape((self.c['court_name'] or '') if self.c else '')}")

        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._select)
        self.role_filter = QComboBox()
        self.role_filter.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.role_filter.setMinimumContentsLength(12)
        self.search = QLineEdit()
        self.search.setPlaceholderText("ФИО, организация, ИНН или ID")
        self.local_status = QLabel("")
        self.local_status.setTextFormat(Qt.PlainText)
        self.local_status.setWordWrap(True)
        self._rows = []
        b_add = QPushButton("Добавить ▾")
        menu = QMenu(b_add)
        for role in P.ROLES:
            menu.addAction(role, lambda r=role: self.add(r))
        b_add.setMenu(menu)
        b_del = QPushButton("Удалить"); b_del.setProperty("class", "danger"); b_del.clicked.connect(self.delete)
        b_imp = QPushButton("Из сведений суда"); b_imp.clicked.connect(self.import_site)
        lb = QHBoxLayout(); lb.addWidget(b_add); lb.addWidget(b_del); lb.addWidget(b_imp)
        local = QWidget(); ll = QVBoxLayout(local); ll.setContentsMargins(0, 0, 0, 0)
        filters = QHBoxLayout(); filters.addWidget(self.role_filter); filters.addWidget(self.search, 1)
        ll.addLayout(filters); ll.addWidget(self.list, 1); ll.addWidget(self.local_status); ll.addLayout(lb)
        self.site = SiteParticipantsWidget()
        left = QTabWidget(); left.addTab(local, "Локальные реквизиты"); left.addTab(self.site, "Сведения суда")
        self._participants_tabs = left
        left.tabBar().setExpanding(False)
        left.tabBar().setElideMode(Qt.ElideNone)
        self.role_filter.currentIndexChanged.connect(self._filter_changed)
        self.search.textChanged.connect(self._filter_changed)

        # форма
        self.role = QComboBox(); self.role.addItems(P.ROLES); self.role.setEditable(True)
        self.kind = QComboBox()
        for k, t in P.KINDS.items():
            self.kind.addItem(t, k)
        self.client = QCheckBox("Доверитель (наш клиент)")
        self.edits = {}
        form = QWidget(); self.form = QFormLayout(form)
        self.form.addRow("Процессуальное положение:", self.role)
        self.form.addRow("Вид лица:", self.kind)
        self.form.addRow("", self.client)
        from .build_config import COMMERCIAL_BUILD
        if COMMERCIAL_BUILD:
            b_client = QPushButton("Карточка клиента…"); b_client.clicked.connect(self.open_client_card)
            self.form.addRow("", b_client)
        compact_labels = {"passport_issued": "Паспорт: выдача и код",
                          "driver_license": "Вод. удостоверение: серия и №",
                          "vehicle_cert": "СТС: серия и номер"}
        for key, label, _kinds in P.FIELDS:
            e = QLineEdit()
            if key == "birth_date":
                e.setPlaceholderText("ДД.ММ.ГГГГ")
            e.textEdited.connect(self._changed)
            self.edits[key] = e
            self.form.addRow(compact_labels.get(key, label) + ":", e)
            if key in compact_labels:
                field_label = self.form.labelForField(e)
                field_label.setToolTip(label)
                field_label.setAccessibleDescription(label)
                e.setToolTip(label)
                e.setAccessibleName(label)
        self.role.currentTextChanged.connect(self._changed)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.client.toggled.connect(self._client_changed)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(form)
        self.check = QLabel(); self.check.setWordWrap(True); self.check.setTextFormat(Qt.RichText)
        self.check.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        right = QWidget(); rl = QVBoxLayout(right); rl.setContentsMargins(0, 0, 0, 0)
        check_scroll = QScrollArea(); check_scroll.setWidgetResizable(True); check_scroll.setWidget(self.check)
        check_scroll.setFrameShape(QScrollArea.NoFrame)
        check_scroll.setMinimumHeight(60); check_scroll.setMaximumHeight(140)
        self.check.setProperty("_courtInfoBounded", True)
        self.check.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._validation_scroll = check_scroll
        self._form_scroll = scroll
        rl.addWidget(scroll, 3); rl.addWidget(check_scroll, 1)

        self._parts_left, self._parts_right = left, right
        self._parts_split = QSplitter(Qt.Horizontal)
        self._parts_split.addWidget(left); self._parts_split.addWidget(right)
        self._parts_split.setSizes([450, 650])
        self._compact_tabs = QTabWidget(); self._compact_tabs.hide()
        self._compact_tabs.tabBar().setExpanding(False)
        self._compact_tabs.tabBar().setElideMode(Qt.ElideNone)
        self._compact_mode = False
        self._pane_index = 0

        b_save = QPushButton("Сохранить"); b_save.clicked.connect(self.save)
        b_copy = QPushButton("Копировать для формы"); b_copy.clicked.connect(self.copy_one)
        b_copy_all = QPushButton("Копировать всех"); b_copy_all.clicked.connect(self.copy_all)
        b_word = QPushButton("Шапка иска (Word)…"); b_word.clicked.connect(self.shapka)
        b_mos = QPushButton("Заявитель → форма mos-gorsud.ru"); b_mos.clicked.connect(self.mos_form)
        b_close = QPushButton("Закрыть"); b_close.clicked.connect(self.close)
        bl = QHBoxLayout()
        for b in (b_save, b_copy, b_copy_all, b_word, b_mos):
            bl.addWidget(b)
        bl.addStretch(); bl.addWidget(b_close)
        lay = QVBoxLayout(self)
        lay.addWidget(head); lay.addWidget(self._parts_split, 1); lay.addWidget(self._compact_tabs, 1); lay.addLayout(bl)
        from .ui_common import wrap_rows, fit_to_screen
        wrap_rows(self, min_width=300)
        fit_to_screen(self, 1100, 720)
        self._update_parties_layout()
        self._loading = False
        self.reload()
        if self.list.count() == 0 and self.c is not None and (self.c["parties"] or "").strip():
            if P.import_from_case(self.db, self.c):
                self.reload()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_compact_tabs"):
            self._update_parties_layout()

    def _update_parties_layout(self):
        compact = self.width() < 1040 or self.height() < 550
        if compact == self._compact_mode:
            return
        self._compact_mode = compact
        if compact:
            self._parts_split.hide()
            self._compact_tabs.addTab(self._parts_left, "Участники")
            self._compact_tabs.addTab(self._parts_right, "Реквизиты и проверка")
            self._compact_tabs.setCurrentIndex(self._pane_index)
            self._compact_tabs.show()
        else:
            self._pane_index = self._compact_tabs.currentIndex()
            while self._compact_tabs.count():
                self._compact_tabs.removeTab(0)
            self._compact_tabs.hide()
            self._parts_split.addWidget(self._parts_left)
            self._parts_split.addWidget(self._parts_right)
            self._parts_split.setSizes([450, 650])
            self._parts_split.show()
            self._parts_left.show(); self._parts_right.show()

    # ---------- список ----------
    def reload(self, select=None):
        self._rows = P.items(self.db, self.case_id)
        self.c = self.db.case(self.case_id)
        self.site.set_rows(P.site_rows(self.c) if self.c is not None else [], AP.snapshot_note(self.c) if self.c is not None else "")
        selected_role = self.role_filter.currentData()
        self.role_filter.blockSignals(True)
        self.role_filter.clear(); self.role_filter.addItem(f"Все роли ({len(self._rows)})", "")
        for role, count in sorted(Counter(p["role"] or "Иное" for p in self._rows).items()):
            self.role_filter.addItem(f"{role} ({count})", role)
        self.role_filter.setCurrentIndex(max(0, self.role_filter.findData(selected_role)))
        self.role_filter.blockSignals(False)
        self._draw(select)
        self._notify_clients()

    def _filter_changed(self, *_):
        if self._loading:
            return
        if self._dirty and self.current is not None:
            self.save(quiet=True)
        else:
            self._draw()

    def _draw(self, select=None):
        self._loading = True
        self.list.setUpdatesEnabled(False)
        self.list.clear()
        cat = (self.c["category"] if self.c else "") or ""
        role, query = self.role_filter.currentData() or "", self.search.text()
        duplicates = Counter((p["role"], AP.identity_text(P.display_name(p))) for p in self._rows)
        visible = []
        for p in self._rows:
            if not P.matches_filter(p, query, role):
                continue
            visible.append(p)
            miss = P.missing(p, cat)
            bad = P.problems(p)
            mark = "⚠ " if bad else ("● " if miss else "✓ ")
            name = P.display_name(p) or "(не заполнено)"
            extra = f" · ИНН {p['inn']}" if p["inn"] else ""
            if duplicates[(p["role"], AP.identity_text(P.display_name(p)))] > 1:
                extra += f" · запись № {p['id']}"
            it = QListWidgetItem(f"{mark}{p['role'] or 'Участник'}: {name}{extra}"
                                 + (" — доверитель" if p["is_client"] else ""))
            it.setData(Qt.UserRole, p["id"])
            it.setForeground(QBrush(QColor("#B42318" if bad else "#B54708" if miss else "#067647")))
            tip = "Не хватает: " + ", ".join(miss) if miss else "Обязательные сведения заполнены"
            if p["is_client"] and p["source"] == "сайт суда":
                tip += "\\nСтарая отметка доверителя не подтверждена: снимите и установите её вручную."
            it.setToolTip(tip)
            self.list.addItem(it)
        self.local_status.setText(f"Записей: {len(visible)} из {len(self._rows)}. Одноимённые лица не объединяются.")
        target = select if select is not None else self.current
        selected = next((i for i, p in enumerate(visible) if p["id"] == target), None)
        if selected is None and visible and not role and not query.strip():
            selected = 0
        if selected is not None:
            self.list.setCurrentRow(selected)
            self.current = visible[selected]["id"]
            self._fill(visible[selected])
        else:
            self.current = None
            self._fill(None)
        self.list.setUpdatesEnabled(True)
        self._loading = False

    def _select(self, item, prev):
        if self._loading:
            return
        target = item.data(Qt.UserRole) if item else None     # до сохранения: оно перестраивает список
        if self._dirty and self.current is not None:
            self.save(quiet=True, select=target)
            return
        self.current = target
        self._fill(P.get(self.db, self.current) if self.current else None)
        self._notify_clients()

    def _fill(self, p):
        self._loading = True
        p = dict(p) if p else {}
        self.role.setCurrentText(p.get("role") or "")
        self.kind.setCurrentIndex(max(0, self.kind.findData(p.get("kind") or "person")))
        self.client.setChecked(bool(p.get("is_client")))
        for k, e in self.edits.items():
            e.setText(p.get(k) or "")
        self._loading = False
        self._dirty = False
        self._client_confirmed = False
        self._kind_changed(refresh=False)
        self._show_check(p)

    def _kind_changed(self, *_a, refresh=True):
        kind = self.kind.currentData() or "person"
        for key, _label, kinds in P.FIELDS:
            vis = kind in kinds
            self.edits[key].setVisible(vis)
            lab = self.form.labelForField(self.edits[key])
            if lab is not None:
                lab.setVisible(vis)
        if refresh:
            self._changed()

    def _client_changed(self, *_a):
        if not self._loading:
            self._client_confirmed = True
            self._changed()

    def _changed(self, *_a):
        if self._loading:
            return
        self._dirty = True
        self._show_check(self._values())

    def _values(self):
        v = {k: e.text() for k, e in self.edits.items()}
        v.update(role=self.role.currentText().strip(), kind=self.kind.currentData() or "person",
                 is_client=1 if self.client.isChecked() else 0)
        return v

    def _show_check(self, p):
        if not p:
            self.check.setText("Добавьте участника или загрузите участников из сведений суда.")
            return
        cat = (self.c["category"] if self.c else "") or ""
        rows = []
        for text, ok, level in P.requirements(p, cat):
            if level == "примечание":
                rows.append(f"<i>{text}</i>")
                continue
            color = "#067647" if ok else ("#B42318" if level == "закон" else "#B54708")
            rows.append(f"<span style='color:{color}'>{'✓' if ok else '✗'} {text}</span>"
                        f" <span style='color:#667085'>({LEVEL_TITLES[level]})</span>")
        for e in P.problems(p):
            rows.append(f"<span style='color:#B42318'>⚠ {e}</span>")
        self.check.setText("<b>Проверка сведений</b><br>" + "<br>".join(rows))

    # ---------- действия ----------
    def add(self, role):
        if self._dirty and self.current is not None:
            self.save(quiet=True)
        kind = "person"
        if role in P.DEFENDANT and self.c is not None and (self.c["category"] or "").startswith("Административ"):
            kind = "gov"
        data = {"role": role, "kind": kind}
        if role == "Представитель" and self.db.get_setting("rep_name", ""):
            data.update(P.split_fio(self.db.get_setting("rep_name", "")))
            data.update(post_address=self.db.get_setting("rep_address", ""), phone=self.db.get_setting("rep_phone", ""),
                        email=self.db.get_setting("rep_email", ""))
        pid = P.save(self.db, self.case_id, data)
        # Новая запись должна стать доступна даже при активном фильтре другой роли.
        self._loading = True
        self.role_filter.setCurrentIndex(0); self.search.clear()
        self._loading = False
        self.current = pid
        self.reload(select=pid)

    def save(self, quiet=False, select=None):
        if self.current is None:
            return
        v = self._values()
        P.save(self.db, self.case_id, v, pid=self.current, confirmed_client=self._client_confirmed)
        self._dirty = False
        if select is not None:
            self.current = select
        self.reload(select=self.current)
        if select is not None:
            self._fill(P.get(self.db, self.current))
        bad = P.problems(v)
        if bad and not quiet:
            QMessageBox.warning(self, "Стороны спора", "Сохранено, но проверьте:\n" + "\n".join(bad))

    def delete(self):
        if self.current is None:
            return
        p = P.get(self.db, self.current)
        if QMessageBox.question(self, "Стороны спора", f"Удалить участника «{P.display_name(p) or p['role']}»?") != QMessageBox.Yes:
            return
        P.delete(self.db, self.current)
        self.current = None
        self.reload()

    def import_site(self):
        n = P.import_from_case(self.db, self.db.case(self.case_id))
        self.reload()
        QMessageBox.information(self, "Стороны спора", f"Добавлено участников из сведений суда: {n}."
                                + ("" if n else " Все строки уже импортированы или сведения скрыты на сайте.")
                                + "\\nРанее внесённые реквизиты не объединяются по имени и не перезаписываются. "
                                  "Доверителя отметьте вручную.")

    def _notify_clients(self):
        from .build_config import COMMERCIAL_BUILD
        if COMMERCIAL_BUILD:
            from .ui_client_directory_integration import notify_clients
            notify_clients(self, self.db)

    def open_client_card(self):
        if self._dirty or self.current is None or not self.client.isChecked():
            QMessageBox.information(self, "Клиенты", "Отметьте доверителя и сохраните выбранную роль."); return
        from .ui_client_directory_integration import open_case_clients
        pid, cid = self.current, self.case_id
        open_case_clients(self, self.db, cid, party_id=pid,
                          source_current=lambda: self.isVisible() and self.case_id == cid and self.current == pid)

    def copy_one(self):
        if self.current is None:
            return
        if self._dirty:
            self.save(quiet=True)
        QGuiApplication.clipboard().setText(P.form_text(P.get(self.db, self.current)))

    def copy_all(self):
        if self._dirty:
            self.save(quiet=True)
        QGuiApplication.clipboard().setText(P.case_text(self.db, self.db.case(self.case_id)))

    def shapka(self):
        if self._dirty:
            self.save(quiet=True)
        from .monitor import case_folder
        c = self.db.case(self.case_id)
        default = str(case_folder(c) / "Shapka_iska.docx")
        path, _ = QFileDialog.getSaveFileName(self, "Шапка искового заявления", default, "Документ Word (*.docx)")
        if not path:
            return
        try:
            P.save_shapka(self.db, c, Path(path))
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "Шапка иска", f"Не удалось сохранить: {ex}"); return
        miss = [f"{P.display_name(p) or p['role']}: {', '.join(P.missing(p))}" for p in P.items(self.db, self.case_id) if P.missing(p)]
        QMessageBox.information(self, "Шапка иска", f"Сохранено: {path}"
                                + ("\n\nВ шапке отмечено «НЕТ СВЕДЕНИЙ»:\n" + "\n".join(miss) if miss else ""))

    def mos_form(self):
        """Заполнить заявителя на первом шаге формы «Подать документ» личного кабинета mos-gorsud.ru."""
        if self._dirty:
            self.save(quiet=True)
        c = self.db.case(self.case_id)
        party = P.get(self.db, self.current) if self.current is not None else None
        if party is None or party["case_id"] != self.case_id or not P.display_name(party):
            QMessageBox.information(self, "mos-gorsud.ru", "Выберите конкретного участника, который подаёт документ."); return
        # Даже если текущая строка была выбрана по умолчанию, пользователь явно подтверждает лицо.
        inn = f", ИНН {party['inn']}" if party["inn"] else ""
        if QMessageBox.question(self, "Проверьте заявителя",
                                f"Заполнить форму от имени: {party['role']} — {P.display_name(party)}{inn} "
                                f"(запись № {party['id']})?") != QMessageBox.Yes:
            return
        app = P.mos_applicant(self.db, c, party_id=party["id"])
        if app is None:
            return
        from . import mosforms as F
        from .gas import port_of
        try:
            rep = F.fill_applicant(port_of(self.db), app)
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "mos-gorsud.ru", str(ex)); return
        QMessageBox.information(self, "mos-gorsud.ru", "\n".join(("— " + r[1:]) if r.startswith("!") else ("✓ " + r) for r in rep))
