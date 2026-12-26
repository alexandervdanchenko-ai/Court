"""Вкладка «Мосгорсуд»: личный кабинет портала mos-gorsud.ru — «Мои документы» и «Мои ходатайства»;
добавление в реестр дел, к которым приобщены поданные документы."""
import json

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QHeaderView, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QMenu, QPushButton, QScrollArea, QSizePolicy, QSplitter, QTableWidget, QTableWidgetItem,
    QTabWidget, QTextBrowser, QVBoxLayout, QWidget,
)

from . import moslk
from . import mosgorsud as MG
from .ui_gas import _Item, _h, _run
from .ui_windows import show_window

DOC_COLS = ["Дата подачи", "Номер документа", "Суд", "В интересах кого", "Номер дела", "Статус", "Изменено", "Дело в реестре"]
ACC_COLS = ["Дата подачи", "Номер ходатайства", "Номер дела", "Статус", "Комментарий", "Изменено", "Дело в реестре"]
GOOD = ("Приобщён", "Предоставлен", "Доступ предоставлен", "Зарегистрирован")
BAD = ("Отказ", "Отклон", "Возвращ")


def _date_key(s):
    """«24.09.2026 18:50:26» -> «2026-09-24 18:50:26» (для сортировки)."""
    d, _sp, t = (s or "").partition(" ")
    p = d.split(".")
    return f"{p[2]}-{p[1]}-{p[0]} {t}" if len(p) == 3 else s or ""


def open_lk(port, url=MG.BASE + "/lk"):
    """Открыть личный кабинет в окне браузера программы (окно запускается, если закрыто)."""
    from .cdp import Chrome
    from .gas import profile_dir
    ch = Chrome(profile_dir(), port)
    if not ch.running():
        ch.launch(url)
        return
    with ch.tab(MG.BASE, url) as t:
        t.navigate(url)
        t.call("Page.bringToFront")


class _MosActions(QWidget):
    """Flowed toolbar keeps its real multi-row height inside a bounded scroll area."""
    def __init__(self, parent=None):
        super().__init__(parent)
        from .ui_common import FlowLayout
        self.flow = FlowLayout(self, spacing=4)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        height = self.flow.heightForWidth(max(1, self.width()))
        if height != self.minimumHeight():
            self.setMinimumHeight(height)


class _MosStatus(QLabel):
    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)
        self._fit_height()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_height()

    def _fit_height(self):
        height = max(self.fontMetrics().height(), self.heightForWidth(max(1, self.width())))
        if height != self.minimumHeight():
            self.setMinimumHeight(height)


class MosTab(QWidget):
    def __init__(self, db, service, parent=None):
        super().__init__(parent)
        self.db, self.svc = db, service
        self._sigs = []
        self.open_case = None
        self.action_scroll = QScrollArea()
        self.action_scroll.setObjectName("mosActionsScroll")
        self.action_scroll.setFrameShape(QFrame.NoFrame)
        self.action_scroll.setWidgetResizable(True)
        self.action_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.action_strip = _MosActions()
        self.action_scroll.setWidget(self.action_strip)
        for text, full, slot in (
            ("Кабинет Мосгорсуда", "Открыть личный кабинет mos-gorsud.ru", self.open_site),
            ("Обновить", "Обновить", self.refresh_site),
            ("Добавить дела…", "Добавить дела из личного кабинета…", self.import_cases),
            ("Поиск дел…", "Поиск дел на портале…", self.search_portal),
            ("Перепроверить связи", "Перепроверить связи", self.relink_all),
            ("Ознакомление…", "Подать ходатайство об ознакомлении…", self.new_access),
            ("Подать документ…", "Подать документ…", self.new_document),
            ("Как это работает", "Как это работает", self.help),
        ):
            b = QPushButton(text); b.setAccessibleName(full); b.setToolTip(full)
            b.clicked.connect(slot); self.action_strip.flow.addWidget(b)
        self.autoadd = QCheckBox("Ставить в мониторинг «Заведён первичный документ № …» автоматически")
        self.autoadd.setToolTip("Если по поданному документу суд завёл первичный документ (материал), он сразу "
                                "добавляется в реестр дел и проверяется вместе с остальными делами; доверителем "
                                "указывается лицо, в интересах которого подан документ")
        self.autoadd.setChecked(db.get_setting("mos_lk_autoadd", "1") == "1")
        self.autoadd.toggled.connect(lambda on: self.db.set_setting("mos_lk_autoadd", "1" if on else "0"))
        full_autoadd = self.autoadd.text()
        self.autoadd.setAccessibleName(full_autoadd)
        self.autoadd.setToolTip(full_autoadd + "\n\n" + self.autoadd.toolTip())
        self.autoadd.setText("Автодобавление первичных дел")
        self.action_strip.flow.addWidget(self.autoadd)
        self.state = _MosStatus("—")
        self.state.setWordWrap(True)
        self.state.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.state_scroll = QScrollArea()
        self.state_scroll.setObjectName("mosStatusScroll")
        self.state_scroll.setFrameShape(QFrame.NoFrame)
        self.state_scroll.setWidgetResizable(True)
        self.state_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.state_scroll.setWidget(self.state)
        self.state_scroll.setFixedHeight(38)
        self.find = QLineEdit(); self.find.setPlaceholderText("номер, суд, дело, доверитель, статус…")
        self.find.textChanged.connect(self.refresh)
        self.docs = self._table(DOC_COLS, [140, 110, 220, 220, 130, 330, 120])
        self.acc = self._table(ACC_COLS, [140, 130, 160, 260, 300, 120])
        self.inner = QTabWidget()
        self.inner.addTab(self.docs, "Мои документы")
        self.inner.addTab(self.acc, "Мои ходатайства (доступ к материалам)")
        self.details = QTextBrowser(); self.details.setOpenLinks(False)
        self.details.anchorClicked.connect(lambda u: __import__("courtmon.browser", fromlist=["x"]).open_link(u, self.db))
        self.inner.setMinimumHeight(100)
        self.split = QSplitter(Qt.Vertical)
        self.split.addWidget(self.inner); self.split.addWidget(self.details)
        self.split.setCollapsible(0, False)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        self.split.setSizes([520, 150])
        fl = QHBoxLayout(); fl.addWidget(QLabel("Найти:")); fl.addWidget(self.find)
        lay = QVBoxLayout(self)
        lay.addWidget(self.action_scroll); lay.addWidget(self.state_scroll)
        lay.addLayout(fl); lay.addWidget(self.split, 1)
        self.svc.mos_status.connect(self.state.setText)
        self.svc.mos_done.connect(self.refresh)
        last = db.get_setting("mos_lk_last", "")
        self.state.setText(f"Последнее обновление: {last}" if last else
                           "Откройте личный кабинет, войдите через mos.ru и нажмите «Обновить» — программа прочитает "
                           "«Мои документы» и «Мои ходатайства» и будет сообщать об изменении статусов.")
        self._fit_actions()
        self.refresh()

    def _fit_actions(self):
        # Reserve scrollbar/frame width; when vertical space is tight the action
        # strip scrolls independently, leaving the document table visible.
        available = max(1, self.width() - 38)
        height = self.action_strip.flow.heightForWidth(available)
        budget = max(38, min(112, self.height() // 3))
        self.action_scroll.setFixedHeight(min(max(34, height + 2), budget))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "action_strip"):
            self._fit_actions()

    def _table(self, cols, widths):
        t = QTableWidget(0, len(cols))
        t.setHorizontalHeaderLabels(cols)
        t.verticalHeader().setVisible(False)
        header = t.horizontalHeader()
        header.setMinimumSectionSize(24)
        header.setSectionResizeMode(QHeaderView.Stretch)
        for i, label in enumerate(cols):
            t.horizontalHeaderItem(i).setToolTip(label)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.setSortingEnabled(True)
        t.itemSelectionChanged.connect(lambda tt=t: self.show_details(tt))
        t.doubleClicked.connect(lambda _i, tt=t: self.open_linked(tt))
        t.setContextMenuPolicy(Qt.CustomContextMenu)
        t.customContextMenuRequested.connect(lambda pos, tt=t: self.link_menu(tt, pos))
        return t

    # ---------- данные ----------
    def refresh(self, *_):
        q = self.find.text().strip().lower()
        rows = self.db.conn.execute(
            "SELECT mos_lk.*, cases.number AS reg_number FROM mos_lk LEFT JOIN cases ON cases.id = mos_lk.case_id "
            "ORDER BY mos_lk.id").fetchall()
        for kind, table in (("doc", self.docs), ("access", self.acc)):
            data = [r for r in rows if r["kind"] == kind and (not q or q in " ".join(
                str(r[k] or "") for k in ("number", "court", "party", "case_number", "status", "comment")).lower())]
            table.setSortingEnabled(False)
            table.setRowCount(len(data))
            for i, r in enumerate(data):
                if kind == "doc":
                    vals = [r["filed"], r["number"], r["court"], r["party"], r["case_number"], r["status"], r["updated_at"],
                            (r["reg_number"] or "") + (" ✎" if r["case_manual"] and r["case_id"] else "")]
                else:
                    vals = [r["filed"], r["number"], r["case_number"], r["status"], r["comment"], r["updated_at"], (r["reg_number"] or "") + (" ✎" if r["case_manual"] and r["case_id"] else "")]
                for col, v in enumerate(vals):
                    it = _Item(v, _date_key(v) if col == 0 else (v or ""), r["id"])
                    it.setToolTip(str(v or ""))
                    status_col = 5 if kind == "doc" else 3
                    if col == status_col:
                        from . import theme as _t
                        if any(x in (v or "") for x in BAD):
                            it.setBackground(QBrush(QColor(_t.tint("#F4B8B8"))))
                        elif any((v or "").startswith(x) for x in GOOD):
                            it.setBackground(QBrush(QColor(_t.tint("#DCEFD8"))))
                    table.setItem(i, col, it)
            table.setSortingEnabled(True)
            table.sortItems(0, Qt.DescendingOrder)
        self.inner.setTabText(0, f"Мои документы ({sum(1 for r in rows if r['kind'] == 'doc')})")
        self.inner.setTabText(1, f"Мои ходатайства ({sum(1 for r in rows if r['kind'] == 'access')})")

    def current(self, table):
        r = table.currentRow()
        if r < 0 or not table.item(r, 0):
            return None
        return self.db.conn.execute("SELECT * FROM mos_lk WHERE id = ?", (table.item(r, 0).data(Qt.UserRole),)).fetchone()

    def show_details(self, table):
        r = self.current(table)
        if r is None:
            self.details.setHtml(""); return
        title = "Документ" if r["kind"] == "doc" else "Ходатайство об ознакомлении с материалами дела"
        parts = [f"<b>{title} № {_h(r['number'])}</b> от {_h(r['filed'])}"]
        if r["court"]:
            parts.append(_h(r["court"]))
        if r["party"]:
            parts.append(f"В интересах: {_h(r['party'])}")
        if r["case_number"]:
            parts.append(f"Дело: {_h(r['case_number'])}")
        if r["case_manual"]:
            parts.append("Связь подтверждена вручную.")
        elif not r["case_id"]:
            parts.append("Однозначная связь с реестром не установлена. Правой кнопкой → «Связать с делом…».")
        if r["comment"]:
            parts.append(f"Комментарий: {_h(r['comment'])}")
        parts.append("<b>История статусов (по сведениям программы):</b>")
        for when, st in json.loads(r["history"] or "[]"):
            parts.append(f"&nbsp;&nbsp;{_h(when)} — {_h(st)}")
        links = []
        if r["url"]:
            links.append(f"<a href='{_h(r['url'])}'>Открыть запись в личном кабинете</a>")
        if r["status_url"]:
            links.append(f"<a href='{_h(r['status_url'])}'>Карточка дела на портале</a>")
        if links:
            parts.append(" · ".join(links))
        self.details.setHtml("<br>".join(parts))

    # ---------- действия ----------
    def open_linked(self, table):
        r = self.current(table)
        if r is None:
            return
        if r["case_id"] and self.open_case:
            self.open_case(r["case_id"])
        elif r["status_url"] or r["url"]:
            from .browser import open_link
            open_link(r["status_url"] or r["url"], self.db, allow_local=False)

    def link_menu(self, table, pos):
        index = table.indexAt(pos)
        if not index.isValid():
            return
        table.selectRow(index.row())
        row = self.current(table)
        if row is None:
            return
        menu = QMenu(self)
        menu.addAction("Связать с делом…", lambda: self.link_case(table))
        if row["case_id"]:
            menu.addAction("Открыть дело", lambda: self.open_linked(table))
        if row["case_id"] or row["case_manual"]:
            menu.addAction("Отвязать (проверить автоматически)", lambda: self.unlink_case(row["id"]))
        menu.exec(table.viewport().mapToGlobal(pos))

    def link_case(self, table):
        row = self.current(table)
        if row is None:
            return
        from .ui_pick import pick_case

        def picked(cid):
            fresh = self.db.conn.execute("SELECT * FROM mos_lk WHERE id = ?", (row["id"],)).fetchone()
            if fresh is None or any(fresh[k] != row[k] for k in ("court", "party", "case_number", "status_url")):
                QMessageBox.warning(self, "Запись изменилась", "Обновите список и подтвердите связь заново.")
                return
            try:
                moslk.link_manual(self.db, row["id"], cid)
            except ValueError as exc:
                QMessageBox.warning(self, "Не удалось связать", str(exc))
                return
            self.refresh()

        pick_case(self.db, self, "Связать запись Мосгорсуда с делом",
                  f"Запись № {row['number']} ({row['court'] or 'суд не указан'}), "
                  f"дело {row['case_number'] or 'не указано'}, лицо {row['party'] or 'не указано'}. "
                  "Выберите нужное дело реестра вручную:",
                  (row["case_number"] or "").split("~")[0].strip(), on_pick=picked, require_explicit=True)

    def unlink_case(self, item_id):
        moslk.link_manual(self.db, item_id, None)
        self.refresh()

    def relink_all(self):
        n = moslk.relink(self.db, full=True)
        self.state.setText(f"Связи перепроверены: изменено {n}. Неопознанные записи можно связать вручную.")
        self.refresh()

    def open_site(self):
        from .gas import login_config, port_of
        port, cfg = port_of(self.db), login_config(self.db)
        cfg["interactive"] = True
        if cfg["method"] != "password" or not cfg["password"]:
            cfg = None
        self.state.setText("Открываю личный кабинет в окне браузера программы…")
        status = self.svc.mos_status.emit

        def done(msg, err):
            self.state.setText(f"Не удалось открыть окно: {err}" if err else (msg or "Окно открыто."))
            if not err and msg and "выполнен" in msg:
                self.refresh_site()
        self._sigs.append(_run(lambda: moslk.open_and_login(port, cfg, status), done))

    def refresh_site(self):
        self.state.setText("Читаю личный кабинет mos-gorsud.ru…")
        if not self.svc.mos_refresh(manual=True):
            self.state.setText("Обновление уже выполняется…")

    def import_cases(self):
        items = moslk.missing_cases(self.db)
        if not items:
            QMessageBox.information(self, "Дела из личного кабинета",
                                    "Все дела, к которым приобщены поданные документы, уже есть в реестре "
                                    "(или личный кабинет ещё не прочитан — нажмите «Обновить»)."); return
        dlg = QDialog(self); dlg.setWindowTitle("Добавить дела из личного кабинета mos-gorsud.ru")
        lst = QListWidget()
        for it in items:
            li = QListWidgetItem(f"{it['court']}: дело {it['number'] or '—'} — {it['client'] or 'доверитель не указан'}")
            li.setFlags(li.flags() | Qt.ItemIsUserCheckable); li.setCheckState(Qt.Checked)
            li.setData(Qt.UserRole, it); lst.addItem(li)
        all_box = QCheckBox("Отметить все"); all_box.setChecked(True)
        all_box.toggled.connect(lambda on: [lst.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked) for i in range(lst.count())])
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept); bb.rejected.connect(dlg.reject)
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel(f"Найдено дел, которых нет в реестре: {len(items)}. Доверителем указывается лицо, "
                             "в интересах которого подан документ. Сведения каждого дела загружаются с портала."))
        lay.addWidget(all_box); lay.addWidget(lst); lay.addWidget(bb)
        dlg.resize(760, 520)
        show_window(dlg, on_accept=lambda _d: self._import_chosen(lst), key="mos-import")

    def _import_chosen(self, lst):
        chosen = [lst.item(i).data(Qt.UserRole) for i in range(lst.count()) if lst.item(i).checkState() == Qt.Checked]
        if not chosen:
            return
        self.state.setText(f"Добавляю дела: {len(chosen)}…")
        from . import batch

        def work():
            from .db import Database
            from .paths import db_path
            tdb = Database(db_path())
            res = batch.add_many(tdb, [{"url": x["url"], "client": x["client"], "status": ""} for x in chosen],
                                 {"status": "", "client": "", "monitored": True})
            moslk.relink(tdb)
            return batch.summary(res)

        def done(text, err):
            self.state.setText(err or text)
            self.refresh()
            win = self.window()
            if hasattr(win, "cases_tab"):
                win.cases_tab.refresh()
        self._sigs.append(_run(work, done))

    def search_portal(self):
        def closed(_d):
            self.refresh()
            win = self.window()
            if hasattr(win, "cases_tab"):
                win.cases_tab.refresh()
        show_window(SearchDialog(self.db, self), on_close=closed, key="mos-search")

    def new_access(self):
        show_window(AccessDialog(self.db, self._current_case(), self))

    def new_document(self):
        show_window(DocDialog(self.db, self._current_case(), self))

    def _current_case(self):
        """Дело, выбранное в реестре (для заполнения реквизитов)."""
        win = self.window()
        try:
            cid = win.cases_tab.current_id()
            return self.db.case(cid) if cid else None
        except Exception:  # noqa
            return None

    def help(self):
        QMessageBox.information(self, "Мосгорсуд — как это работает", (
            "Дела судов г. Москвы (районные суды и Московский городской суд) отслеживаются по карточкам портала "
            "mos-gorsud.ru так же, как дела на сайтах sudrf.ru: движение дела, заседания, документы (опубликованные "
            "тексты скачиваются в папку дела), исполнительные листы. Дела других инстанций добавляются по ссылкам "
            "в карточках («Номер дела в суде вышестоящей / нижестоящей инстанции»).\n\n"
            "Личный кабинет: нажмите «Открыть личный кабинет». Вход — через Госуслуги: программа введёт логин и пароль "
            "из настроек (как для ГАС «Правосудие»), одноразовый код вводите вы или программа по ключу аутентификатора, "
            "затем выберет роль («Войдите как»: частное лицо, ИП или организация — Настройки → ГАС «Правосудие»). "
            "После этого программа читает «Мои документы» и «Мои ходатайства» "
            "(каждые 30 минут, пока окно открыто), сообщает о новых записях и изменении статусов, связывает их с делами "
            "реестра. Кнопка «Добавить дела из личного кабинета» добавит в реестр дела, к которым приобщены поданные "
            "вами документы, с доверителем — лицом, в интересах которого подан документ.\n\n"
            "«Поиск дел на портале» — поиск по фамилии (наименованию), номеру или УИД во всех судах Москвы без "
            "проверочного кода; найденные дела можно добавить в реестр.\n\n"
            "«Подать ходатайство об ознакомлении» и «Подать документ» — программа заполняет форму личного кабинета "
            "(суд, производство, номер дела, представитель, заявитель, тип документа, файлы — с количеством страниц "
            "в именах файлов), отправляете вы сами после проверки."))


# ---------- общие элементы диалогов ----------
def moscow_courts(db):
    """Наименования судов г. Москвы так, как они указаны на портале (без «г. Москвы»)."""
    out = []
    for c in db.courts():
        if c["region"] == "г. Москва":
            out.append(c["name"].replace(" г. Москвы", "").strip())
    return out


class _Files(QWidget):
    """Список файлов с кнопками «Добавить…» и «Убрать»."""

    def __init__(self, title="Файлы", single=False, parent=None, *, compact=False):
        super().__init__(parent)
        self.single = single
        self.list = QListWidget(); self.list.setMaximumHeight(60 if single else 90)
        add = QPushButton("Выбрать…"); add.clicked.connect(self.add)
        rm = QPushButton("Убрать"); rm.clicked.connect(lambda: [self.list.takeItem(self.list.row(i)) for i in self.list.selectedItems()])
        if compact:
            b = QHBoxLayout(); b.addWidget(add); b.addWidget(rm); b.addStretch()
            lay = QVBoxLayout(self)
        else:
            b = QVBoxLayout(); b.addWidget(add); b.addWidget(rm); b.addStretch()
            lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0); lay.addWidget(self.list); lay.addLayout(b)
        if compact:
            lay.setSpacing(6); b.setSpacing(6)
            minimum_list = 36 if single else 50
            self.list.setMinimumHeight(minimum_list)
            button_height = max(add.sizeHint().height(), rm.sizeHint().height())
            self.setMinimumHeight(minimum_list + button_height + 14)
        self.title = title

    def add(self):
        if self.single:
            p, _ = QFileDialog.getOpenFileName(self, self.title, "", "Документы (*.pdf *.doc *.docx *.rtf *.jpg *.png *.tif *.sig);;Все файлы (*)")
            paths = [p] if p else []
            if paths:
                self.list.clear()
        else:
            paths, _ = QFileDialog.getOpenFileNames(self, self.title, "", "Документы (*.pdf *.doc *.docx *.rtf *.jpg *.png *.tif *.sig);;Все файлы (*)")
        for p in paths:
            self.list.addItem(p)

    def set(self, paths):
        self.list.clear()
        for p in paths:
            if p:
                self.list.addItem(p)

    def files(self):
        return [self.list.item(i).text() for i in range(self.list.count())]


def _court_short(db, case):
    if not case or not case["court_id"]:
        return ""
    c = db.court(case["court_id"])
    return (c["name"] if c else "").replace(" г. Москвы", "").strip()


def _report_html(rep):
    from . import theme as _t
    ok = [x for x in rep if not x.startswith("!")]
    todo = [x[1:] for x in rep if x.startswith("!")]
    return ("Заполнено: " + (", ".join(_h(x) for x in ok) if ok else "—") + "."
            + ("<br><b>Сделайте вручную:</b> " + "; ".join(_h(x) for x in todo) if todo else ""))


class AccessDialog(QDialog):
    """Ходатайство об ознакомлении с материалами дела (доступ к материалам в личном кабинете)."""

    def __init__(self, db, case=None, parent=None):
        super().__init__(parent)
        from . import mosforms as F
        self.db, self._sigs = db, []
        self.setWindowTitle("Ходатайство об ознакомлении с материалами дела (mos-gorsud.ru)")
        self.court = QComboBox(); self.court.setEditable(True); self.court.addItems(moscow_courts(db))
        self.process = QComboBox(); self.process.addItems(F.PROCESSES)
        self.number = QLineEdit()
        self.status = QComboBox(); self.status.setEditable(True)
        self.status.addItems(["Представитель", "Истец", "Ответчик", "Заявитель", "Третье лицо", "Административный истец",
                              "Административный ответчик", "Потерпевший", "Защитник"])
        self.title = QLineEdit("Ходатайство об ознакомлении с материалами дела")
        self.file = _Files("Файл ходатайства", single=True, compact=True)
        self.auth = _Files("Документы, подтверждающие участие в деле (доверенность и т. п.)", compact=True)
        self.agree = QCheckBox("Отметить обязательные согласия (конфиденциальность, ознакомление с оригиналами)")
        self.agree.setChecked(True)
        if case is not None:
            self.court.setCurrentText(_court_short(db, case))
            self.process.setCurrentText(F.CATEGORY_PROCESS.get(case["category"], F.PROCESSES[0]))
            self.number.setText((case["number"] or "").split("~")[0].strip())
        from .ui_gas import _compact_form_combo, _compact_check, _scroll_dialog_body
        for combo in (self.court, self.process, self.status):
            _compact_form_combo(combo)
        f = QFormLayout()
        f.setRowWrapPolicy(QFormLayout.WrapAllRows)
        f.setVerticalSpacing(10)
        for label, w in (("Суд:", self.court), ("Производство:", self.process), ("Номер дела:", self.number),
                         ("Статус участника:", self.status), ("Название документа:", self.title),
                         ("Файл ходатайства:", self.file), ("Документы о полномочиях:", self.auth)):
            f.addRow(label, w)
        _compact_check(f, self.agree, "Обязательные согласия")
        self.result = QLabel(""); self.result.setWordWrap(True)
        self.go = QPushButton("Заполнить форму на сайте"); self.go.clicked.connect(self.fill)
        close = QPushButton("Закрыть"); close.clicked.connect(self.reject)
        from .ui_common import FlowLayout
        bl = FlowLayout(); bl.addWidget(self.go); bl.addWidget(close)
        lay = QVBoxLayout(self)
        intro = QLabel("Программа заполнит форму «Подать ходатайство» в окне браузера программы (вход в личный "
                       "кабинет должен быть выполнен). Количество страниц PDF-файлов указывается в именах копий "
                       "файлов автоматически. Нажать «Подать ходатайство» нужно вам.")
        intro.setWordWrap(True)
        # Both labels are already bounded by the surrounding vertical form scroll.
        intro.setProperty("_courtInfoBounded", True)
        self.result.setProperty("_courtInfoBounded", True)
        body = _scroll_dialog_body(f, intro, f, self.result)
        body.setObjectName("mosAccessContentScroll")
        from PySide6.QtWidgets import QLayout
        body.widget().layout().setSizeConstraint(QLayout.SetMinimumSize)
        lay.addWidget(body, 1); lay.addLayout(bl)
        self.resize(760, 560)

    def fill(self):
        from . import mosforms as F
        from .gas import port_of
        if not self.court.currentText().strip() or not self.number.text().strip():
            QMessageBox.information(self, "Проверьте данные", "Укажите суд и номер дела."); return
        data = {"court": self.court.currentText().strip(), "process": self.process.currentText(),
                "number": self.number.text().strip(), "status": self.status.currentText().strip(),
                "title": self.title.text().strip(), "file": (self.file.files() or [""])[0],
                "authority": self.auth.files(), "agree": self.agree.isChecked()}
        port = port_of(self.db)
        self.go.setEnabled(False); self.result.setText("Заполняю форму…")

        def done(rep, err):
            self.go.setEnabled(True)
            self.result.setText(f"<span style='color:#B00000'>{_h(err)}</span>" if err else _report_html(rep))
        self._sigs.append(_run(lambda: F.fill_access(port, data), done))


class DocDialog(QDialog):
    """Подача процессуального документа в электронном виде (форма «Подать документ»)."""

    def __init__(self, db, case=None, parent=None):
        super().__init__(parent)
        from . import mosforms as F
        self.db, self._sigs = db, []
        self.setWindowTitle("Подача документа в электронном виде (mos-gorsud.ru)")
        self.court = QComboBox(); self.court.setEditable(True); self.court.addItems(moscow_courts(db))
        self.process = QComboBox(); self.process.addItems(F.PROCESSES)
        self.process.currentTextChanged.connect(self._types)
        self.rep = QCheckBox("Я являюсь представителем"); self.rep.setChecked(True)
        self.auth = _Files("Документ, подтверждающий полномочия (доверенность, ордер)")
        self.diploma = QLineEdit(db.get_setting("rep_diploma", ""))
        self.diploma.setPlaceholderText("диплом — прикладывается при обращении в Московский городской суд")
        self.atype = QComboBox(); self.atype.addItems(["Физическое лицо", "Юридическое лицо", "Индивидуальный предприниматель"])
        self.last, self.first, self.middle = QLineEdit(), QLineEdit(), QLineEdit()
        self.dtype = QComboBox(); self.dtype.setEditable(True)
        self.main = _Files("Документ (суть заявления)", single=True)
        self.att = _Files("Приложения")
        self.receipt = _Files("Квитанция об оплате госпошлины", single=True)
        self.free = QCheckBox("Заявитель освобождён от уплаты госпошлины (ст. 333.35, 333.36 НК РФ)")
        self._types(self.process.currentText())
        if case is not None:
            self.court.setCurrentText(_court_short(db, case))
            self.process.setCurrentText(F.CATEGORY_PROCESS.get(case["category"], F.PROCESSES[0]))
            parts = (case["client"] or "").replace(",", " ").split()
            if len(parts) >= 2 and not any(x in (case["client"] or "") for x in ("ООО", "АО", "«", '"')):
                self.last.setText(parts[0]); self.first.setText(parts[1]); self.middle.setText(" ".join(parts[2:]))
            elif case["client"]:
                self.atype.setCurrentText("Юридическое лицо")
        from .ui_gas import _compact_form_combo, _compact_check, _scroll_dialog_body
        for combo in (self.court, self.process, self.atype, self.dtype):
            _compact_form_combo(combo)
        fio = QVBoxLayout()
        for w, ph in ((self.last, "Фамилия"), (self.first, "Имя"), (self.middle, "Отчество")):
            w.setPlaceholderText(ph); fio.addWidget(w)
        f = QFormLayout()
        f.setRowWrapPolicy(QFormLayout.WrapAllRows)
        f.addRow("Суд:", self.court); f.addRow("Производство:", self.process); f.addRow("", self.rep)
        f.addRow("Полномочия:", self.auth); f.addRow("Диплом:", self.diploma)
        f.addRow("Заявитель:", self.atype); f.addRow("", _wrap(fio))
        f.addRow("Тип документа:", self.dtype); f.addRow("Документ:", self.main); f.addRow("Приложения:", self.att)
        f.addRow("Квитанция:", self.receipt)
        _compact_check(f, self.free, "Освобождение от госпошлины")
        self.result = QLabel(""); self.result.setWordWrap(True)
        self.s1 = QPushButton("Шаг 1: суд, представитель, заявитель"); self.s1.clicked.connect(self.step1)
        self.s2 = QPushButton("Шаг «Электронный документ»: документ и файлы"); self.s2.clicked.connect(self.step2)
        close = QPushButton("Закрыть"); close.clicked.connect(self.reject)
        for button, label in ((self.s1, "Шаг 1: заявитель"), (self.s2, "Шаг 2: документ и файлы")):
            button.setToolTip(button.text()); button.setAccessibleName(button.text()); button.setText(label)
        from .ui_common import FlowLayout
        bl = FlowLayout(); bl.addWidget(self.s1); bl.addWidget(self.s2); bl.addWidget(close)
        lay = QVBoxLayout(self)
        intro = QLabel("Форма «Подать документ» заполняется в два приёма. Шаг 1 — суд, производство, представитель, "
                             "документ о полномочиях, тип и ФИО заявителя; остальные сведения о заявителе (дата и место "
                             "рождения, документ, телефон, адреса) дополните в окне браузера и нажмите «Продолжить». "
                             "Затем — «Шаг «Электронный документ»»: тип документа и файлы. Отправляете вы сами.")
        intro.setWordWrap(True)
        lay.addWidget(_scroll_dialog_body(f, intro, f, self.result), 1); lay.addLayout(bl)
        self.resize(820, 760)

    def _types(self, process):
        from . import mosforms as F
        cur = self.dtype.currentText()
        self.dtype.clear(); self.dtype.addItems(F.DOC_TYPES.get(process, []))
        if cur:
            self.dtype.setCurrentText(cur)

    def _go(self, fn, data):
        from .gas import port_of
        port = port_of(self.db)
        self.s1.setEnabled(False); self.s2.setEnabled(False); self.result.setText("Заполняю форму…")

        def done(rep, err):
            self.s1.setEnabled(True); self.s2.setEnabled(True)
            self.result.setText(f"<span style='color:#B00000'>{_h(err)}</span>" if err else _report_html(rep))
        self._sigs.append(_run(lambda: fn(port, data), done))

    def step1(self):
        from . import mosforms as F
        if not self.court.currentText().strip():
            QMessageBox.information(self, "Проверьте данные", "Укажите суд."); return
        self._go(F.fill_document_step1, {
            "court": self.court.currentText().strip(), "process": self.process.currentText(),
            "representative": self.rep.isChecked(), "authority": self.auth.files(), "diploma": self.diploma.text().strip(),
            "applicant_type": self.atype.currentText(), "last": self.last.text().strip(), "first": self.first.text().strip(),
            "middle": self.middle.text().strip()})

    def step2(self):
        from . import mosforms as F
        self._go(F.fill_document_step2, {
            "doc_type": self.dtype.currentText().strip(), "main": (self.main.files() or [""])[0],
            "attachments": self.att.files(), "receipt": (self.receipt.files() or [""])[0], "free": self.free.isChecked()})


def _wrap(layout):
    w = QWidget(); layout.setContentsMargins(0, 0, 0, 0); w.setLayout(layout)
    return w


class SearchDialog(QDialog):
    """Поиск дел на портале mos-gorsud.ru (по сторонам, номеру, УИД) и добавление найденных в реестр."""
    COLS = ["", "Номер дела", "Суд / список дел", "Стороны", "Состояние", "Категория", "В реестре"]

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db, self._sigs, self.rows = db, [], []
        self.setWindowTitle("Поиск дел на портале mos-gorsud.ru")
        self.part, self.num, self.uid = QLineEdit(), QLineEdit(), QLineEdit()
        self.part.setPlaceholderText("Фамилия И.О. или наименование организации")
        self.num.setPlaceholderText("например, 02-1234/2026"); self.uid.setPlaceholderText("77RS0003-02-2025-011439-70")
        self.client = QLineEdit(); self.client.setPlaceholderText("доверитель для добавляемых дел (по умолчанию — из поля «Стороны»)")
        find = QPushButton("Найти"); find.clicked.connect(self.search)
        f = QFormLayout(); f.addRow("Стороны:", self.part); f.addRow("Номер дела:", self.num); f.addRow("УИД:", self.uid)
        self.table = QTableWidget(0, len(self.COLS)); self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False); self.table.horizontalHeader().setStretchLastSection(True)
        for i, w in enumerate([28, 150, 300, 320, 180, 260]):
            self.table.setColumnWidth(i, w)
        self.table.doubleClicked.connect(lambda i: __import__("courtmon.browser", fromlist=["x"]).open_link(
            self.rows[i.row()]["url"], getattr(self, "db", None), allow_local=False))
        self.state = QLabel(""); self.state.setWordWrap(True)
        self.add_btn = QPushButton("Добавить отмеченные в реестр"); self.add_btn.clicked.connect(self.add)
        close = QPushButton("Закрыть"); close.clicked.connect(self.reject)
        bl = QHBoxLayout(); bl.addWidget(QLabel("Доверитель:")); bl.addWidget(self.client, 1); bl.addWidget(self.add_btn); bl.addWidget(close)
        top = QHBoxLayout(); top.addLayout(f, 1); top.addWidget(find)
        lay = QVBoxLayout(self); lay.addLayout(top); lay.addWidget(self.state); lay.addWidget(self.table); lay.addLayout(bl)
        self.resize(1250, 720)

    def search(self):
        from .gas import port_of
        crit = {"participant": self.part.text().strip(), "number": self.num.text().strip(), "uid": self.uid.text().strip()}
        if not any(crit.values()):
            QMessageBox.information(self, "Поиск", "Укажите стороны, номер дела или УИД."); return
        port = port_of(self.db)
        self.state.setText("Ищу на портале…")

        def work():
            from . import sudrf
            return MG.search(sudrf.Session(), port, **crit)

        def done(rows, err):
            if err:
                self.state.setText(f"Ошибка: {err}"); return
            self.show_rows(rows or [])
        self._sigs.append(_run(work, done))

    def show_rows(self, rows):
        from .batch import case_key
        known = {case_key(c["url"]) for c in self.db.cases() if c["url"]}
        self.rows = rows
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            have = case_key(r["url"]) in known
            chk = QTableWidgetItem(); chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Unchecked if have else Qt.Checked)
            self.table.setItem(i, 0, chk)
            vals = [r["number"] + (f" ({r['alt']})" if r["alt"] else ""), r["section"] or r["court"],
                    "; ".join(f"{a.capitalize()}: {b}" for a, b in r["parties"]), r["state"], r["category"],
                    "да" if have else ""]
            for j, v in enumerate(vals, 1):
                it = QTableWidgetItem(v); it.setFlags(it.flags() & ~Qt.ItemIsEditable); it.setToolTip(v)
                self.table.setItem(i, j, it)
        self.state.setText(f"Найдено дел: {len(rows)}; уже в реестре: "
                           f"{sum(1 for i in range(len(rows)) if self.table.item(i, 6).text())}. Двойной щелчок — открыть карточку.")

    def add(self):
        chosen = [self.rows[i] for i in range(self.table.rowCount())
                  if self.table.item(i, 0).checkState() == Qt.Checked and not self.table.item(i, 6).text()]
        if not chosen:
            return
        client = self.client.text().strip() or self.part.text().strip()
        self.add_btn.setEnabled(False); self.state.setText(f"Добавляю дела: {len(chosen)}…")
        from . import batch

        def work():
            from .db import Database
            from .paths import db_path
            tdb = Database(db_path())
            return batch.summary(batch.add_many(tdb, [{"url": r["url"], "client": client, "status": ""} for r in chosen],
                                                {"status": "", "client": client, "monitored": True}))

        def done(text, err):
            self.add_btn.setEnabled(True)
            self.state.setText(err or text)
            self.show_rows(self.rows)
        self._sigs.append(_run(work, done))
