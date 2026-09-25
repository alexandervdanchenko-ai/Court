"""Главное окно программы."""
import re
from datetime import datetime

from PySide6.QtCore import QDateTime, Qt, QUrl
from PySide6.QtGui import QAction, QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMainWindow, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
    QTabWidget, QToolBar, QVBoxLayout, QWidget, QDialog, QFormLayout, QDialogButtonBox,
)

from . import __version__
from .constants import CATEGORIES, PLATFORMS
from .export import export
from .paths import app_dir
from .ui_case_dialog import CaseDialog, DT_FMT
from .monitor import case_folder, add_linked_case
from .ui_check import EventsDialog, SearchDialog, find_card_interactive
from .ui_settings import SettingsTab
from .service import Service, setting

CASE_COLUMNS = ["Ближайшее заседание", "Доверитель", "Инстанция", "Суд", "Номер дела", "Категория",
                "Статус", "Состояние", "Стороны, предмет", "Последняя проверка"]


def safe_name(s: str) -> str:
    s = re.sub(r'[<>:"/\\|?*]+', "-", s or "").strip(" .")
    return s or "без названия"


def ro_item(text, data=None):
    it = QTableWidgetItem("" if text is None else str(text))
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    if data is not None:
        it.setData(Qt.UserRole, data)
    return it


class CasesTab(QWidget):
    def __init__(self, db, service, parent=None):
        super().__init__(parent)
        self.db = db
        self.svc = service
        from PySide6.QtWidgets import QStyle
        st = self.style()
        tb = QToolBar(); tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        for text, slot, icon in [("Добавить дело", self.add_case, QStyle.SP_FileDialogNewFolder),
                                 ("Добавить несколько…", self.add_many, QStyle.SP_FileDialogListView),
                                 ("Изменить", self.edit_case, QStyle.SP_FileDialogDetailedView),
                                 ("Удалить", self.delete_case, QStyle.SP_TrashIcon), (None, None, None),
                                 ("Проверить все", self.check_all, QStyle.SP_BrowserReload),
                                 ("Поиск", self.search_cases, QStyle.SP_FileDialogContentsView), (None, None, None),
                                 ("Папка дела", self.open_folder, QStyle.SP_DirOpenIcon),
                                 ("На сайте суда", self.open_url, QStyle.SP_DriveNetIcon),
                                 ("В Excel", self.export_excel, QStyle.SP_DialogSaveButton)]:
            if text is None:
                tb.addSeparator(); continue
            a = QAction(st.standardIcon(icon), text, self); a.triggered.connect(slot); tb.addAction(a)
        tb2 = QToolBar()
        for text, slot in [("Проверить все", self.check_all), ("Проверить выбранное", self.check_selected),
                           ("Движение дела", self.show_events), ("Найти карточку на сайте", self.find_card),
                           ("Цепочка дела", self.show_chain), ("Найти во всех инстанциях", self.find_appeal),
                           ("Связать с делом…", self.link_case), ("Отвязать", self.unlink_case),
                           (None, None), ("Поиск дел по фамилии", self.search_cases)]:
            if text is None:
                tb2.addSeparator(); continue
            a = QAction(text, self); a.triggered.connect(slot); tb2.addAction(a)
        self.svc.checked.connect(self.check_done)

        self.filter = QLineEdit(); self.filter.setPlaceholderText("доверитель, номер, УИД, суд, стороны…")
        self.filter.textChanged.connect(self.refresh)
        self.cat = QComboBox(); self.cat.addItem("Все категории"); self.cat.addItems(CATEGORIES)
        self.cat.currentIndexChanged.connect(self.refresh)
        fl = QHBoxLayout(); fl.setContentsMargins(4, 2, 4, 2)
        fl.addWidget(QLabel("Найти:")); fl.addWidget(self.filter, 3); fl.addWidget(self.cat, 1)

        self.table = QTableWidget(0, len(CASE_COLUMNS))
        self.table.setHorizontalHeaderLabels(CASE_COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.doubleClicked.connect(self.edit_case)
        for i, w in enumerate([140, 160, 120, 230, 150, 170, 120, 110, 280]):
            self.table.setColumnWidth(i, w)

        from .service import setting
        from .ui_common import TaskPane
        right = QWidget(); rl = QVBoxLayout(right); rl.setContentsMargins(0, 0, 0, 0); rl.setSpacing(0)
        rl.addWidget(tb); rl.addWidget(tb2); rl.addLayout(fl); rl.addWidget(self.table)
        outer = QHBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        self.details = None
        if setting(db, "theme") == "xp":
            pane = TaskPane()
            pane.add_group("Работа с делами", [("Добавить дело", self.add_case), ("Добавить несколько дел", self.add_many),
                                               ("Изменить карточку", self.edit_case), ("Движение дела", self.show_events),
                                               ("Цепочка дела", self.show_chain), ("Удалить дело", self.delete_case)], main=True)
            pane.add_group("Сайты судов", [("Проверить все дела", self.check_all), ("Проверить выбранное", self.check_selected),
                                           ("Найти во всех инстанциях", self.find_appeal),
                                           ("Найти карточку на сайте", self.find_card), ("Поиск дел по фамилии", self.search_cases)])
            pane.add_group("Связи", [("Связать с делом…", self.link_case), ("Отвязать от цепочки", self.unlink_case)])
            pane.add_group("Другие места", [("Папка дела", self.open_folder), ("Открыть на сайте суда", self.open_url),
                                            ("Выгрузить в Excel", self.export_excel)])
            self.details = pane.add_details()
            pane.finish()
            outer.addWidget(pane.frame)
            tb2.setVisible(False)    # те же действия — на панели задач
            self.table.itemSelectionChanged.connect(self.show_details)
        outer.addWidget(right)
        self.refresh()

    def refresh(self):
        from . import chains as CH
        text = self.filter.text().lower().strip()
        cat = self.cat.currentText() if self.cat.currentIndex() > 0 else None
        allc = self.db.cases()
        chain_of, basis = CH.build(self.db, allc)
        rows = []
        for c in allc:
            if cat and c["category"] != cat:
                continue
            hay = " ".join(str(c[k] or "") for k in ("client", "number", "uid", "court_name", "parties", "notes")).lower()
            if text and text not in hay:
                continue
            rows.append(c)
        # дела одной цепочки — подряд, по инстанциям; цепочки — по ближайшему заседанию
        first = {}
        for c in rows:
            k = chain_of[c["id"]]
            first[k] = min(first.get(k, "9999"), c["next_hearing"] or "9999")
        rows.sort(key=lambda c: (first[chain_of[c["id"]]], chain_of[c["id"]], CH.inst_num(c), c["id"]))
        sizes = {}
        for c in rows:
            sizes[chain_of[c["id"]]] = sizes.get(chain_of[c["id"]], 0) + 1
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        now = QDateTime.currentDateTime()
        shade, prev, band = False, None, [QColor("#FFFFFF"), QColor("#EEF3FA")]
        for r, c in enumerate(rows):
            k = chain_of[c["id"]]
            if k != prev:
                shade = not shade if sizes[k] > 1 or (prev is not None and sizes.get(prev, 1) > 1) else False
                prev = k
            hearing = ""
            dt = None
            if c["next_hearing"]:
                dt = QDateTime.fromString(c["next_hearing"], DT_FMT)
                hearing = dt.toString("yyyy-MM-dd HH:mm") if dt.isValid() else c["next_hearing"]
            inst = c["instance"] or ""
            if sizes[k] > 1:
                inst = ("↳ " if CH.inst_num(c) > 1 else "") + inst
                if basis.get(c["id"]) == "heur":
                    inst += " (?)"
            vals = [hearing, c["client"], inst, c["court_name"], c["number"] or c["uid"], c["category"],
                    c["status"], c["state"], c["parties"], c["last_checked"]]
            for col, v in enumerate(vals):
                self.table.setItem(r, col, ro_item(v, c["id"]))
                if sizes[k] > 1 and shade:
                    self.table.item(r, col).setBackground(QBrush(band[1]))
            if dt is not None and dt.isValid() and dt >= now and now.daysTo(dt) <= 7:
                for col in range(len(vals)):
                    self.table.item(r, col).setBackground(QBrush(QColor("#FFF2CC")))
            if basis.get(c["id"]) == "heur":
                self.table.item(r, 2).setToolTip("Связь установлена предположительно (стороны, суд, даты). "
                                                 "Подтвердите её кнопкой «Связать с делом…» или разорвите кнопкой «Отвязать».")
        self.table.setSortingEnabled(False)

    def show_details(self):
        if not self.details:
            return
        cid = self.current_id()
        c = self.db.case(cid) if cid is not None else None
        if not c:
            self.details.setText("Выберите дело в списке.")
            return
        from html import escape as h
        rows = [f"<b>{h(c['number'] or c['uid'] or 'без номера')}</b>", h(c["court_name"] or "")]
        for label, key in (("Инстанция", "instance"), ("Доверитель", "client"), ("Статус", "status"),
                           ("Состояние", "state"), ("Судья", "judge")):
            if c[key]:
                rows.append(f"{label}: {h(c[key])}")
        if c["next_hearing"]:
            rows.append(f"Заседание: <b>{h(c['next_hearing'])}</b>")
        rows.append(f"Проверено: {h(c['last_checked'] or 'не проводилась')}")
        self.details.setText("<br>".join(rows))

    def current_id(self):
        r = self.table.currentRow()
        if r < 0:
            return None
        return self.table.item(r, 0).data(Qt.UserRole)

    def add_case(self):
        d = CaseDialog(self.db, parent=self)
        if d.exec():
            cid = self.db.save_case(d.result_data)
            self.refresh()
            if d.result_data["monitored"]:
                self._check([cid])

    def add_many(self):
        from .ui_batch import BatchDialog
        d = BatchDialog(self)
        d.exec()
        self.refresh()
        if d.added_ids:
            self.window().statusBar().showMessage(f"Добавлено дел: {len(d.added_ids)}")

    def edit_case(self, *_):
        cid = self.current_id()
        if cid is None:
            return
        d = CaseDialog(self.db, self.db.case(cid), parent=self)
        if d.exec():
            self.db.save_case(d.result_data, cid)
            self.refresh()

    def delete_case(self):
        cid = self.current_id()
        if cid is None:
            return
        c = self.db.case(cid)
        if QMessageBox.question(self, "Удаление", f"Удалить дело {c['number'] or c['uid']} ({c['client'] or 'без доверителя'}) из программы?\n"
                                "Файлы в папке дела не удаляются.") == QMessageBox.Yes:
            self.db.delete_case(cid)
            self.refresh()

    def open_url(self):
        cid = self.current_id()
        if cid is None:
            return
        url = self.db.case(cid)["url"]
        if not url:
            QMessageBox.information(self, "Нет ссылки", "Для этого дела не указана ссылка на карточку.")
            return
        QDesktopServices.openUrl(QUrl(url))

    def open_folder(self):
        cid = self.current_id()
        if cid is None:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(case_folder(self.db.case(cid)))))

    # --- проверка на сайтах судов ---
    def check_all(self):
        ids = [c["id"] for c in self.db.cases() if c["monitored"]]
        self._check(ids)

    def check_selected(self):
        cid = self.current_id()
        if cid is not None:
            self._check([cid])

    def _check(self, ids):
        if not ids:
            QMessageBox.information(self, "Проверка", "Нет дел, отмеченных для отслеживания."); return
        if not self.svc.run_check(ids):
            QMessageBox.information(self, "Проверка", "Проверка уже выполняется, дождитесь её окончания."); return
        self.window().statusBar().showMessage(f"Выполняется проверка дел: {len(ids)}…")

    def check_done(self, res):
        self.refresh()
        if res.get("source") != "программа":
            self.window().statusBar().showMessage(
                f"Плановая проверка ({res.get('source')}): проверено {res['checked']}, изменений {len(res['changes'])}.")
            return
        self.window().statusBar().showMessage(f"Проверено дел: {res['checked']}. Изменений: {len(res['changes'])}.")
        lines = []
        if res["changes"]:
            lines.append("ИЗМЕНЕНИЯ:")
            lines += [f"• {lbl} [{cl or '—'}]: {ch}" for lbl, cl, ch in res["changes"]]
        if res["need_card"]:
            lines.append("")
            lines.append(f"Для {len(res['need_card'])} дел(а) нет ссылки на карточку. Выделите дело и нажмите "
                         "«Найти карточку на сайте» (один раз, с вводом проверочного кода) либо вставьте ссылку в карточку дела.")
        if res["errors"]:
            lines.append("")
            lines.append("ОШИБКИ:")
            lines += [f"• {e}" for e in res["errors"]]
        if not lines:
            lines = ["Изменений не выявлено."]
        box = QMessageBox(self); box.setWindowTitle("Результат проверки")
        box.setText(f"Проверено дел: {res['checked']}.")
        box.setDetailedText("\n".join(lines)) if len(lines) > 12 else box.setInformativeText("\n".join(lines))
        box.exec()

    def show_events(self):
        cid = self.current_id()
        if cid is not None:
            EventsDialog(self.db, cid, self).exec()

    def find_card(self):
        cid = self.current_id()
        if cid is None:
            return
        if find_card_interactive(self, self.db, cid):
            self._check([cid])

    def find_appeal(self):
        """Поиск дела во всех инстанциях по УИД (без капчи)."""
        cid = self.current_id()
        if cid is None:
            return
        from PySide6.QtWidgets import QApplication
        from . import monitor, sudrf
        c = self.db.case(cid)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            found, errors = monitor.find_all_instances(sudrf.Session(), self.db, c)
        except sudrf.SudrfError as ex:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Поиск в других инстанциях", str(ex)); return
        QApplication.restoreOverrideCursor()
        note = ("\n\nНе удалось проверить:\n" + "\n".join(errors[:8])) if errors else ""
        if not found:
            QMessageBox.information(self, "Поиск в других инстанциях",
                                    "Дел с этим УИД в других инстанциях, которых ещё нет в реестре, не найдено." + note)
            return
        text = "\n".join(f"• {card.number} — {court['name']} ({card.title})" for court, url, card in found)
        if QMessageBox.question(self, "Найдено в других инстанциях",
                                f"Найдено:\n{text}{note}\n\nДобавить в мониторинг (в ту же цепочку)?") != QMessageBox.Yes:
            return
        ids = [add_linked_case(self.db, c, court, url, card) for court, url, card in found]
        self.refresh()
        self._check(ids)

    def show_chain(self):
        cid = self.current_id()
        if cid is not None:
            ChainDialog(self.db, cid, self).exec()

    def link_case(self):
        from . import chains as CH
        cid = self.current_id()
        if cid is None:
            return
        c = self.db.case(cid)
        others = [x for x in self.db.cases() if x["id"] != cid]
        from PySide6.QtWidgets import QInputDialog
        labels = [f"{x['number'] or x['uid'] or 'без номера'} — {x['court_name'] or ''} — {x['client'] or ''} [{x['id']}]" for x in others]
        choice, ok = QInputDialog.getItem(self, "Связать с делом",
                                          f"Дело {c['number'] or c['uid']} — одно и то же дело в другой инстанции с:", labels, 0, False)
        if not ok:
            return
        other = others[labels.index(choice)]
        ms, _ = CH.members(self.db, other["id"])
        CH.link(self.db, [cid] + [m["id"] for m in ms])
        self.refresh()

    def unlink_case(self):
        from . import chains as CH
        cid = self.current_id()
        if cid is None:
            return
        if QMessageBox.question(self, "Отвязать", "Исключить дело из цепочки? Автоматическое связывание для него "
                                "будет отключено (вернуть можно кнопкой «Связать с делом…»).") == QMessageBox.Yes:
            CH.unlink(self.db, cid)
            self.refresh()

    def search_cases(self):
        d = SearchDialog(self.db, self)
        d.add_requested.connect(self._add_from_search)
        d.exec()

    def _add_from_search(self, pre):
        d = CaseDialog(self.db, parent=self, prefill=pre)
        if d.exec():
            cid = self.db.save_case(d.result_data)
            self.refresh()
            self._check([cid])

    def export_excel(self):
        default = str(app_dir() / f"Реестр дел {datetime.now():%Y-%m-%d}.xlsx")
        path, _ = QFileDialog.getSaveFileName(self, "Выгрузка в Excel", default, "Excel (*.xlsx)")
        if not path:
            return
        try:
            export(self.db, path)
        except PermissionError:
            QMessageBox.warning(self, "Ошибка", "Файл открыт в другой программе. Закройте его и повторите.")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))


class ChainDialog(QDialog):
    """Дело во всех инстанциях: сведения и движение каждой инстанции."""

    def __init__(self, db, case_id, parent=None):
        super().__init__(parent)
        from . import chains as CH
        ms, basis = CH.members(db, case_id)
        self.setWindowTitle(f"Цепочка дела — {ms[0]['client'] or ''}")
        lay = QVBoxLayout(self)
        uid = next((m["uid"] for m in ms if m["uid"]), "")
        lay.addWidget(QLabel(f"<b>{ms[0]['client'] or ''}</b>  УИД: {uid or 'не известен'}<br>{ms[0]['parties'] or ''}"))
        tabs = QTabWidget()
        for m in ms:
            w = QWidget(); v = QVBoxLayout(w)
            info = (f"<b>{m['court_name'] or ''}</b>, № {m['number'] or '—'}; состояние: {m['state'] or '—'}"
                    + (f"; дата рассмотрения {m['decision_date']}" if m["decision_date"] else "")
                    + (f"<br>Дело первой инстанции: {m['fi_number']} ({m['fi_court'] or ''})" if m["fi_number"] else "")
                    + (f"<br><i>Связь: {CH.BASIS[basis[m['id']]]}</i>" if len(ms) > 1 and m["id"] in basis else ""))
            lbl = QLabel(info); lbl.setWordWrap(True); lbl.setTextFormat(Qt.RichText); v.addWidget(lbl)
            t = QTableWidget(0, 4); t.setHorizontalHeaderLabels(["Дата", "Время", "Событие", "Результат, основание"])
            t.verticalHeader().setVisible(False); t.horizontalHeader().setStretchLastSection(True)
            t.setColumnWidth(0, 90); t.setColumnWidth(1, 55); t.setColumnWidth(2, 380); t.setWordWrap(True)
            evs = db.events(m["id"]); t.setRowCount(len(evs))
            for r, ev in enumerate(evs):
                for col, val in enumerate([ev["event_date"], ev["event_time"], ev["name"], ev["result"]]):
                    t.setItem(r, col, ro_item(val))
            t.resizeRowsToContents(); v.addWidget(t)
            tabs.addTab(w, f"{m['instance'] or '?'}: {m['number'] or ''}")
        tabs.setCurrentIndex(len(ms) - 1)
        lay.addWidget(tabs)
        missing = [x for x in ("Первая инстанция", "Апелляция", "Кассация") if x not in {m["instance"] for m in ms}]
        if missing:
            lay.addWidget(QLabel("В реестре нет: " + ", ".join(x.lower() for x in missing)
                                 + ". Кнопка «Найти во всех инстанциях» ищет их по УИД."))
        b = QDialogButtonBox(QDialogButtonBox.Close); b.button(QDialogButtonBox.Close).setText("Закрыть")
        b.rejected.connect(self.reject); lay.addWidget(b)
        from .ui_common import fit_to_screen
        fit_to_screen(self, 1050, 680)


class CourtDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Новый суд")
        self.name = QLineEdit(); self.region = QLineEdit()
        self.platform = QComboBox()
        for k, v in PLATFORMS.items():
            self.platform.addItem(v, k)
        self.url = QLineEdit(); self.url.setPlaceholderText("https://…")
        f = QFormLayout(self)
        f.addRow("Наименование:", self.name); f.addRow("Регион:", self.region)
        f.addRow("Платформа сайта:", self.platform); f.addRow("Адрес сайта:", self.url)
        b = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        b.accepted.connect(self.accept); b.rejected.connect(self.reject); f.addRow(b)


class CourtsTab(QWidget):
    def __init__(self, db, parent=None):
        super().__init__(parent)
        from .ui_common import CourtTree
        self.db = db
        info = QLabel("Галочки определяют, в каких судах по умолчанию ведётся поиск (галочка группы отмечает или снимает "
                      "все суды группы). Наименование и адрес сайта можно исправить двойным щелчком.")
        info.setWordWrap(True)
        self.tree = CourtTree(db, mode="edit")
        btns = QHBoxLayout()
        for text, slot in [("Отметить все", lambda: self.tree.set_all(True)), ("Снять все", lambda: self.tree.set_all(False)),
                           ("Развернуть группы", self.tree.expandAll), ("Свернуть группы", self.tree.collapseAll),
                           ("Добавить суд", self.add), ("Удалить суд", self.delete)]:
            b = QPushButton(text); b.clicked.connect(slot); btns.addWidget(b)
        btns.addStretch()
        lay = QVBoxLayout(self); lay.addWidget(info); lay.addLayout(btns); lay.addWidget(self.tree)

    def refresh(self):
        self.tree.reload()

    def add(self):
        d = CourtDialog(self)
        if d.exec() and d.name.text().strip():
            try:
                self.db.add_court(d.name.text().strip(), d.region.text().strip(),
                                  d.platform.currentData(), d.url.text().strip())
            except Exception as e:
                QMessageBox.warning(self, "Ошибка", f"Не удалось добавить суд: {e}")
            self.refresh()

    def delete(self):
        it = self.tree.currentItem()
        cid = it.data(0, Qt.UserRole) if it else None
        if cid is None:
            return
        if QMessageBox.question(self, "Удаление", f"Удалить «{it.text(0)}» из перечня?") == QMessageBox.Yes:
            try:
                self.db.delete_court(cid)
            except ValueError as e:
                QMessageBox.information(self, "Удаление невозможно", str(e))
            self.refresh()


class ChangesTab(QWidget):
    COLS = ["Дата выявления", "Суд", "Номер дела", "Доверитель", "Изменение"]

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        for i, w in enumerate([140, 250, 120, 180]):
            self.table.setColumnWidth(i, w)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Здесь будут отображаться изменения, выявленные при проверках сайтов судов."))
        lay.addWidget(self.table)
        self.refresh()

    def refresh(self):
        rows = self.db.changes()
        self.table.setRowCount(len(rows))
        for r, ch in enumerate(rows):
            for col, v in enumerate([ch["detected_at"], ch["court_name"], ch["number"], ch["client"], ch["description"]]):
                self.table.setItem(r, col, ro_item(v))


class MainWindow(QMainWindow):
    def __init__(self, db):
        super().__init__()
        self.db = db
        self.setWindowTitle(f"Мониторинг судебных дел — {__version__}")
        self.svc = Service(db)
        self.tabs = QTabWidget()
        self.cases_tab = CasesTab(db, self.svc)
        self.changes_tab = ChangesTab(db)
        self.tabs.addTab(self.cases_tab, "Дела")
        self.tabs.addTab(self.changes_tab, "Журнал изменений")
        self.tabs.addTab(CourtsTab(db), "Суды")
        self.settings_tab = SettingsTab(db, self.svc)
        self.tabs.addTab(self.settings_tab, "Настройки")
        self.tabs.currentChanged.connect(self._tab_changed)
        self.setCentralWidget(self.tabs)
        self.statusBar().showMessage("Готово")
        self._quit = False
        self._make_tray()
        self.svc.toast.connect(self._toast)
        from .ui_common import fit_to_screen
        fit_to_screen(self, 1300, 780, 0.96, 0.92)
        if db.get_setting("tg_token"):
            self.svc.start_bot()

    def _make_tray(self):
        from PySide6.QtWidgets import QMenu, QStyle, QSystemTrayIcon
        self.tray = QSystemTrayIcon(self.style().standardIcon(QStyle.SP_FileDialogDetailedView), self)
        self.tray.setToolTip("Мониторинг судебных дел")
        m = QMenu()
        m.addAction("Открыть", self.show_normal)
        m.addAction("Проверить все дела", self.cases_tab.check_all)
        m.addSeparator()
        m.addAction("Выход", self.quit_app)
        self.tray.setContextMenu(m)
        self.tray.activated.connect(lambda r: self.show_normal() if r == QSystemTrayIcon.Trigger else None)
        self.tray.show()
        self.setWindowIcon(self.tray.icon())

    def _toast(self, title, text):
        from PySide6.QtWidgets import QSystemTrayIcon
        self.tray.showMessage(title, text, QSystemTrayIcon.Information, 10000)

    def show_normal(self):
        self.showNormal(); self.raise_(); self.activateWindow()

    def quit_app(self):
        self._quit = True
        self.svc.stop_bot()
        from PySide6.QtWidgets import QApplication
        QApplication.quit()

    def closeEvent(self, ev):
        if not self._quit and setting(self.db, "close_to_tray") == "1":
            ev.ignore(); self.hide()
            self._toast("Программа продолжает работать",
                        "Мониторинг и Telegram-бот работают в фоне. Выход — через значок в трее.")
            return
        self.svc.stop_bot()
        ev.accept()
        from PySide6.QtWidgets import QApplication
        QApplication.quit()

    def _tab_changed(self, i):
        w = self.tabs.widget(i)
        if hasattr(w, "refresh"):
            w.refresh()
