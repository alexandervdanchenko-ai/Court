"""Окно «Стороны спора»: сведения об участниках дела для искового заявления и форм подачи документов."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QScrollArea, QSplitter,
                               QVBoxLayout, QWidget)

from . import case_parties as P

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

        head = QLabel(f"<b>Дело № {num}</b> · {(self.c['court_name'] or '') if self.c else ''}<br>"
                      "Сведения об участниках — для искового заявления (ст. 131 ГПК РФ) и для форм подачи документов "
                      "в личном кабинете mos-gorsud.ru и в ГАС «Правосудие». Вносите только достоверные сведения.")
        head.setWordWrap(True)

        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._select)
        b_add = QPushButton("Добавить ▾")
        menu = QMenu(b_add)
        for role in P.ROLES:
            menu.addAction(role, lambda r=role: self.add(r))
        b_add.setMenu(menu)
        b_del = QPushButton("Удалить"); b_del.setProperty("class", "danger"); b_del.clicked.connect(self.delete)
        b_imp = QPushButton("Из сведений суда"); b_imp.clicked.connect(self.import_site)
        lb = QHBoxLayout(); lb.addWidget(b_add); lb.addWidget(b_del); lb.addWidget(b_imp)
        left = QWidget(); ll = QVBoxLayout(left); ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(self.list, 1); ll.addLayout(lb)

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
        for key, label, _kinds in P.FIELDS:
            e = QLineEdit()
            if key == "birth_date":
                e.setPlaceholderText("ДД.ММ.ГГГГ")
            e.textEdited.connect(self._changed)
            self.edits[key] = e
            self.form.addRow(label + ":", e)
        self.role.currentTextChanged.connect(self._changed)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.client.toggled.connect(self._changed)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(form)
        self.check = QLabel(); self.check.setWordWrap(True); self.check.setTextFormat(Qt.RichText)
        self.check.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        right = QWidget(); rl = QVBoxLayout(right); rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(scroll, 3); rl.addWidget(self.check, 1)

        split = QSplitter(Qt.Horizontal); split.addWidget(left); split.addWidget(right); split.setSizes([300, 700])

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
        lay.addWidget(head); lay.addWidget(split, 1); lay.addLayout(bl)
        self.resize(1100, 720)
        self._loading = False
        self.reload()
        if self.list.count() == 0 and self.c is not None and (self.c["parties"] or "").strip():
            if P.import_from_case(self.db, self.c):
                self.reload()

    # ---------- список ----------
    def reload(self, select=None):
        self._loading = True
        self.list.clear()
        cat = (self.c["category"] if self.c else "") or ""
        for p in P.items(self.db, self.case_id):
            miss = P.missing(p, cat)
            bad = P.problems(p)
            mark = "⚠ " if bad else ("● " if miss else "✓ ")
            it = QListWidgetItem(f"{mark}{p['role'] or 'Участник'}: {P.display_name(p) or '(не заполнено)'}"
                                 + (" — доверитель" if p["is_client"] else ""))
            it.setData(Qt.UserRole, p["id"])
            it.setForeground(QBrush(QColor("#B42318" if bad else "#B54708" if miss else "#067647")))
            it.setToolTip("Не хватает: " + ", ".join(miss) if miss else "Обязательные сведения заполнены")
            self.list.addItem(it)
        self._loading = False
        target = select or self.current
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole) == target:
                self.list.setCurrentRow(i); break
        else:
            if self.list.count():
                self.list.setCurrentRow(0)
            else:
                self.current = None
                self._fill(None)

    def _select(self, item, prev):
        if self._loading:
            return
        target = item.data(Qt.UserRole) if item else None     # до сохранения: оно перестраивает список
        if self._dirty and self.current is not None:
            self.save(quiet=True, select=target)
            return
        self.current = target
        self._fill(P.get(self.db, self.current) if self.current else None)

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
        self.current = pid
        self.reload(select=pid)

    def save(self, quiet=False, select=None):
        if self.current is None:
            return
        v = self._values()
        P.save(self.db, self.case_id, v, pid=self.current)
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
                                + ("" if n else " Все участники из карточки уже есть в списке или сведения скрыты на сайте."))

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
        app = P.mos_applicant(self.db, c)
        if app is None:
            QMessageBox.information(self, "mos-gorsud.ru", "Отметьте доверителя (или добавьте истца / заявителя)."); return
        from . import mosforms as F
        from .gas import port_of
        try:
            rep = F.fill_applicant(port_of(self.db), app)
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "mos-gorsud.ru", str(ex)); return
        QMessageBox.information(self, "mos-gorsud.ru", "\n".join(("— " + r[1:]) if r.startswith("!") else ("✓ " + r) for r in rep))
