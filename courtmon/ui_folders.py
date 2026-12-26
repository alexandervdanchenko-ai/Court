"""Окно «Папки дел»: подбор существующих папок (OneDrive) для дел, у которых папка не указана."""
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFileDialog, QHBoxLayout, QLabel, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from . import folders as F

COLS = ["", "Номер дела", "Доверитель", "Ответчик", "Предлагаемая папка", "Основание", "Сейчас"]
NOW = {"missing": "папки нет", "service": "служебная папка программы"}


class FoldersDialog(QDialog):
    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Папки дел")
        head = QLabel("Дела, у которых не указана папка, и (если в настройках заданы «Корни папок дел») дела, привязанные "
                      "лишь к служебной папке программы. Папки ищутся в «Корнях папок дел» и там, где уже лежат привязанные "
                      "к делам папки, — по фамилии доверителя, ответчику, номеру дела, году и инстанции. Уверенные "
                      "совпадения отмечены; проверьте остальные и при необходимости укажите папку кнопкой «Выбрать папку…».")
        head.setWordWrap(True)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        for i, w in enumerate([28, 170, 150, 160, 430, 260]):
            self.table.setColumnWidth(i, w)
        self.table.doubleClicked.connect(lambda *_: self.choose())
        self.state = QLabel("")
        b_pick = QPushButton("Выбрать папку…"); b_pick.clicked.connect(self.choose)
        b_open = QPushButton("Открыть папку"); b_open.clicked.connect(self.open_folder)
        b_all = QPushButton("Отметить все с предложением"); b_all.clicked.connect(lambda: self._check_all(True))
        b_none = QPushButton("Снять отметки"); b_none.clicked.connect(lambda: self._check_all(False))
        self.b_save = QPushButton("Привязать отмеченные"); self.b_save.clicked.connect(self.apply)
        b_close = QPushButton("Закрыть"); b_close.clicked.connect(self.close)
        b_moved = QPushButton("Найти перенесённые"); b_moved.clicked.connect(self.relocate)
        b_moved.setToolTip("Папки дел, которые были перенесены (например, из одной папки OneDrive в другую), "
                           "ищутся в «Корнях папок дел» и привязываются заново")
        b_inbox = QPushButton("Разобрать «Входящие» всех дел"); b_inbox.clicked.connect(self.sort_inboxes)
        from PySide6.QtWidgets import QCheckBox
        self.only_active = QCheckBox("только действующие дела"); self.only_active.setChecked(True)
        self.only_active.toggled.connect(lambda *_: self.reload())
        from PySide6.QtWidgets import QGridLayout, QScrollArea, QWidget
        for button, text in ((b_all, "Отметить все"), (b_none, "Снять всё"),
                             (b_moved, "Перенесённые"), (b_inbox, "Входящие дел"),
                             (self.b_save, "Привязать")):
            button.setAccessibleName(button.text())
            if not button.toolTip():
                button.setToolTip(button.text())
            button.setText(text)
        body = QWidget()
        content = QVBoxLayout(body)
        content.setContentsMargins(2, 4, 2, 4)
        content.addWidget(head)
        content.addWidget(self.only_active)
        tools = QGridLayout()
        for i, button in enumerate((b_moved, b_inbox, b_pick, b_open, b_all, b_none)):
            tools.addWidget(button, i // 2, i % 2)
        content.addLayout(tools)
        self.table.setMinimumHeight(100)
        content.addWidget(self.table, 1)
        self.state.setWordWrap(True)
        content.addWidget(self.state)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        scroll.setFrameShape(QScrollArea.NoFrame)
        footer = QHBoxLayout()
        footer.addStretch(); footer.addWidget(self.b_save); footer.addWidget(b_close)
        lay = QVBoxLayout(self)
        lay.addWidget(scroll, 1)
        lay.addLayout(footer)
        self.resize(1250, 700)
        self.rows = []
        self.reload()

    def reload(self):
        from .display import defendant, short_org
        active = getattr(self, "only_active", None)
        self.rows = F.missing(self.db, active_only=bool(active is None or active.isChecked()))
        self.rows.sort(key=lambda x: (0 if x[1] and x[1]["strong"] else 1 if x[1] else 2, x[0]["client"] or ""))
        self.table.setRowCount(len(self.rows))
        for i, (c, s) in enumerate(self.rows):
            chk = QTableWidgetItem(); chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked if s and s["strong"] else Qt.Unchecked)
            self.table.setItem(i, 0, chk)
            vals = [(c["number"] or c["uid"] or "").split("~")[0].strip(), c["client"] or "",
                    short_org(c["opponent"] or defendant(c["parties"])), s["path"] if s else "— не найдена —",
                    (("уверенно: " if s["strong"] else "проверьте: ") + s["why"]) if s else "",
                    NOW.get(F.status(c, F.case_roots(self.db)), "")]
            for j, v in enumerate(vals, start=1):
                it = QTableWidgetItem(v)
                if j == 4 and s:
                    it.setToolTip(s["path"])
                if not s:
                    it.setForeground(QBrush(QColor("#888888")))
                elif s["strong"]:
                    it.setForeground(QBrush(QColor("#067647")))
                self.table.setItem(i, j, it)
        found = sum(1 for _c, s in self.rows if s)
        self.state.setText(f"Дел без папки материалов: {len(self.rows)}; найдено предложений: {found}, "
                           f"из них уверенных: {sum(1 for _c, s in self.rows if s and s['strong'])}.")

    def _check_all(self, on):
        for i, (_c, s) in enumerate(self.rows):
            if s or not on:
                self.table.item(i, 0).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def _row(self):
        r = self.table.currentRow()
        return r if 0 <= r < len(self.rows) else None

    def choose(self):
        r = self._row()
        if r is None:
            return
        c, s = self.rows[r]
        start = (s or {}).get("path") or (F.roots(self.db) or [""])[0]
        path = QFileDialog.getExistingDirectory(self, f"Папка дела {c['number'] or ''}", start)
        if not path:
            return
        self.rows[r] = (c, {"path": path, "score": 99, "strong": True, "why": "выбрано вручную"})
        self.table.item(r, 4).setText(path)
        self.table.item(r, 5).setText("выбрано вручную")
        self.table.item(r, 0).setCheckState(Qt.Checked)

    def open_folder(self):
        r = self._row()
        if r is not None and self.rows[r][1]:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.rows[r][1]["path"]))

    def relocate(self):
        moved = F.relocate(self.db)
        self.reload()
        self.state.setText((f"Найдено перенесённых папок: {len(moved)}. " if moved else
                            "Перенесённых папок не найдено (или не заданы «Корни папок дел»). ") + self.state.text())

    def sort_inboxes(self):
        from PySide6.QtWidgets import QMessageBox
        from . import inbox as IB
        res = IB.sort_all(self.db)
        moved = sum(r.get("moved", 0) for r in res); dup = sum(r.get("duplicates", 0) for r in res)
        left = sum(r.get("left_in_inbox", 0) for r in res)
        errs = [e for r in res for e in r.get("errors", [])]
        QMessageBox.information(self, "Разбор «Входящих»",
                                f"Папок дел: {len(res)}\nПеренесено файлов: {moved}\nДубликатов: {dup}\n"
                                f"Осталось во «Входящих» (см. «_ОПИСЬ\\Предложения по входящим.txt»): {left}"
                                + ("\n\nОшибки:\n" + "\n".join(errs[:10]) if errs else ""))

    def apply(self):
        n = 0
        for i, (c, s) in enumerate(self.rows):
            if s and self.table.item(i, 0).checkState() == Qt.Checked:
                self.db.update_case_fields(c["id"], folder=str(Path(s["path"])))
                n += 1
        self.reload()
        self.state.setText(f"Привязано папок: {n}. " + self.state.text())
        if self.parent() is not None and hasattr(self.parent(), "refresh"):
            self.parent().refresh()


def open_window(db, parent=None):
    from .ui_windows import show_window
    return show_window(FoldersDialog(db, parent), key=("folders",))
