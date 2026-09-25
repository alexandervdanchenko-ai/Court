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

CASE_COLUMNS = ["Ближайшее заседание", "Доверитель", "Суд", "Номер дела", "Категория",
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
        tb = QToolBar()
        for text, slot in [("Добавить дело", self.add_case), ("Изменить", self.edit_case),
                           ("Удалить", self.delete_case), (None, None),
                           ("Открыть на сайте суда", self.open_url), ("Папка дела", self.open_folder),
                           (None, None), ("Выгрузить в Excel", self.export_excel)]:
            if text is None:
                tb.addSeparator(); continue
            a = QAction(text, self); a.triggered.connect(slot); tb.addAction(a)
        tb2 = QToolBar()
        for text, slot in [("Проверить все", self.check_all), ("Проверить выбранное", self.check_selected),
                           ("Движение дела", self.show_events), ("Найти карточку на сайте", self.find_card),
                           ("Найти в апелляции (по УИД)", self.find_appeal),
                           (None, None), ("Поиск дел по фамилии", self.search_cases)]:
            if text is None:
                tb2.addSeparator(); continue
            a = QAction(text, self); a.triggered.connect(slot); tb2.addAction(a)
        self.svc.checked.connect(self.check_done)

        self.filter = QLineEdit(); self.filter.setPlaceholderText("Поиск по доверителю, номеру, суду, сторонам…")
        self.filter.textChanged.connect(self.refresh)
        self.cat = QComboBox(); self.cat.addItem("Все категории"); self.cat.addItems(CATEGORIES)
        self.cat.currentIndexChanged.connect(self.refresh)
        fl = QHBoxLayout(); fl.addWidget(self.filter, 3); fl.addWidget(self.cat, 1)

        self.table = QTableWidget(0, len(CASE_COLUMNS))
        self.table.setHorizontalHeaderLabels(CASE_COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.doubleClicked.connect(self.edit_case)
        for i, w in enumerate([150, 170, 230, 120, 170, 130, 110, 280]):
            self.table.setColumnWidth(i, w)

        lay = QVBoxLayout(self); lay.addWidget(tb); lay.addWidget(tb2); lay.addLayout(fl); lay.addWidget(self.table)
        self.refresh()

    def refresh(self):
        text = self.filter.text().lower().strip()
        cat = self.cat.currentText() if self.cat.currentIndex() > 0 else None
        rows = []
        for c in self.db.cases():
            if cat and c["category"] != cat:
                continue
            hay = " ".join(str(c[k] or "") for k in ("client", "number", "uid", "court_name", "parties", "notes")).lower()
            if text and text not in hay:
                continue
            rows.append(c)
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        now = QDateTime.currentDateTime()
        for r, c in enumerate(rows):
            hearing = ""
            dt = None
            if c["next_hearing"]:
                dt = QDateTime.fromString(c["next_hearing"], DT_FMT)
                hearing = dt.toString("yyyy-MM-dd HH:mm") if dt.isValid() else c["next_hearing"]
            vals = [hearing, c["client"], c["court_name"], c["number"] or c["uid"], c["category"],
                    c["status"], c["state"], c["parties"], c["last_checked"]]
            for col, v in enumerate(vals):
                self.table.setItem(r, col, ro_item(v, c["id"]))
            if dt is not None and dt.isValid() and dt >= now and now.daysTo(dt) <= 7:
                for col in range(len(vals)):
                    self.table.item(r, col).setBackground(QBrush(QColor("#FFF2CC")))
        self.table.setSortingEnabled(True)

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
        cid = self.current_id()
        if cid is None:
            return
        from PySide6.QtWidgets import QApplication
        from . import monitor, sudrf
        c = self.db.case(cid)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            found = monitor.find_other_instances(sudrf.Session(), self.db, c)
        except sudrf.SudrfError as ex:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Поиск в апелляции", str(ex)); return
        QApplication.restoreOverrideCursor()
        if not found:
            QMessageBox.information(self, "Поиск в апелляции",
                                    "В апелляционных судах дел с этим УИД, которых ещё нет в реестре, не найдено.")
            return
        text = "\n".join(f"• {card.number} — {court['name']} ({card.title})" for court, url, card in found)
        if QMessageBox.question(self, "Найдено в апелляции", f"Найдено:\n{text}\n\nДобавить в мониторинг?") != QMessageBox.Yes:
            return
        ids = [add_linked_case(self.db, c, court, url, card) for court, url, card in found]
        self.refresh()
        self._check(ids)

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
    COLS = ["Искать", "Наименование суда", "Регион", "Платформа", "Адрес сайта"]

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self._loading = False
        info = QLabel("Галочка «Искать» определяет, в каких судах выполняется поиск по фамилии или наименованию. "
                      "Наименование и адрес сайта можно исправить двойным щелчком.")
        info.setWordWrap(True)
        btns = QHBoxLayout()
        for text, slot in [("Добавить суд", self.add), ("Удалить суд", self.delete),
                           ("Отметить все", lambda: self.set_all(1)), ("Снять все", lambda: self.set_all(0))]:
            b = QPushButton(text); b.clicked.connect(slot); btns.addWidget(b)
        btns.addStretch()
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        for i, w in enumerate([60, 380, 150, 200]):
            self.table.setColumnWidth(i, w)
        self.table.itemChanged.connect(self.on_changed)
        lay = QVBoxLayout(self); lay.addWidget(info); lay.addLayout(btns); lay.addWidget(self.table)
        self.refresh()

    def refresh(self):
        self._loading = True
        courts = self.db.courts()
        self.table.setRowCount(len(courts))
        for r, c in enumerate(courts):
            chk = QTableWidgetItem(); chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked if c["enabled"] else Qt.Unchecked); chk.setData(Qt.UserRole, c["id"])
            self.table.setItem(r, 0, chk)
            name = QTableWidgetItem(c["name"]); name.setData(Qt.UserRole, c["id"])
            self.table.setItem(r, 1, name)
            self.table.setItem(r, 2, ro_item(c["region"], c["id"]))
            self.table.setItem(r, 3, ro_item(PLATFORMS.get(c["platform"], c["platform"]), c["id"]))
            url = QTableWidgetItem(c["url"] or ""); url.setData(Qt.UserRole, c["id"])
            self.table.setItem(r, 4, url)
        self._loading = False

    def on_changed(self, item):
        if self._loading:
            return
        cid = item.data(Qt.UserRole)
        col = item.column()
        try:
            if col == 0:
                self.db.update_court(cid, enabled=1 if item.checkState() == Qt.Checked else 0)
            elif col == 1:
                self.db.update_court(cid, name=item.text().strip())
            elif col == 4:
                self.db.update_court(cid, url=item.text().strip())
        except Exception as e:
            QMessageBox.warning(self, "Ошибка", str(e)); self.refresh()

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
        r = self.table.currentRow()
        if r < 0:
            return
        cid = self.table.item(r, 1).data(Qt.UserRole)
        if QMessageBox.question(self, "Удаление", f"Удалить «{self.table.item(r, 1).text()}» из перечня?") == QMessageBox.Yes:
            try:
                self.db.delete_court(cid)
            except ValueError as e:
                QMessageBox.information(self, "Удаление невозможно", str(e))
            self.refresh()

    def set_all(self, value):
        for c in self.db.courts():
            self.db.update_court(c["id"], enabled=value)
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
        self.resize(1300, 760)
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
