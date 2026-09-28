"""Вкладка «Мосгорсуд»: личный кабинет портала mos-gorsud.ru — «Мои документы» и «Мои ходатайства»;
добавление в реестр дел, к которым приобщены поданные документы."""
import json

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QSplitter, QTableWidget, QTabWidget, QTextBrowser, QVBoxLayout, QWidget,
)

from . import moslk
from . import mosgorsud as MG
from .ui_gas import _Item, _h, _run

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


class MosTab(QWidget):
    def __init__(self, db, service, parent=None):
        super().__init__(parent)
        self.db, self.svc = db, service
        self._sigs = []
        self.open_case = None
        top = QHBoxLayout()
        for text, slot in (("Открыть личный кабинет mos-gorsud.ru", self.open_site), ("Обновить", self.refresh_site),
                           ("Добавить дела из личного кабинета…", self.import_cases), ("Как это работает", self.help)):
            b = QPushButton(text); b.clicked.connect(slot); top.addWidget(b)
        top.addStretch()
        self.state = QLabel("—"); self.state.setWordWrap(True)
        self.find = QLineEdit(); self.find.setPlaceholderText("номер, суд, дело, доверитель, статус…")
        self.find.textChanged.connect(self.refresh)
        self.docs = self._table(DOC_COLS, [140, 110, 220, 220, 130, 330, 120])
        self.acc = self._table(ACC_COLS, [140, 130, 160, 260, 300, 120])
        self.inner = QTabWidget()
        self.inner.addTab(self.docs, "Мои документы")
        self.inner.addTab(self.acc, "Мои ходатайства (доступ к материалам)")
        self.details = QTextBrowser(); self.details.setOpenLinks(False)
        self.details.anchorClicked.connect(lambda u: QDesktopServices.openUrl(u))
        split = QSplitter(Qt.Vertical); split.addWidget(self.inner); split.addWidget(self.details); split.setSizes([520, 200])
        fl = QHBoxLayout(); fl.addWidget(QLabel("Найти:")); fl.addWidget(self.find)
        lay = QVBoxLayout(self); lay.addLayout(top); lay.addWidget(self.state); lay.addLayout(fl); lay.addWidget(split)
        self.svc.mos_status.connect(self.state.setText)
        self.svc.mos_done.connect(self.refresh)
        last = db.get_setting("mos_lk_last", "")
        self.state.setText(f"Последнее обновление: {last}" if last else
                           "Откройте личный кабинет, войдите через mos.ru и нажмите «Обновить» — программа прочитает "
                           "«Мои документы» и «Мои ходатайства» и будет сообщать об изменении статусов.")
        self.refresh()

    def _table(self, cols, widths):
        t = QTableWidget(0, len(cols))
        t.setHorizontalHeaderLabels(cols)
        t.verticalHeader().setVisible(False)
        t.horizontalHeader().setStretchLastSection(True)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.setSortingEnabled(True)
        for i, w in enumerate(widths):
            t.setColumnWidth(i, w)
        t.itemSelectionChanged.connect(lambda tt=t: self.show_details(tt))
        t.doubleClicked.connect(lambda _i, tt=t: self.open_linked(tt))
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
                            r["reg_number"] or ""]
                else:
                    vals = [r["filed"], r["number"], r["case_number"], r["status"], r["comment"], r["updated_at"], r["reg_number"] or ""]
                for col, v in enumerate(vals):
                    it = _Item(v, _date_key(v) if col == 0 else (v or ""), r["id"])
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
            QDesktopServices.openUrl(QUrl(r["status_url"] or r["url"]))

    def open_site(self):
        from .gas import port_of
        port = port_of(self.db)
        self.state.setText("Открываю личный кабинет в окне браузера программы…")

        def done(_r, err):
            self.state.setText(f"Не удалось открыть окно: {err}" if err else
                               "Войдите в личный кабинет (через mos.ru) и нажмите «Обновить». Вход сохраняется в окне программы.")
        self._sigs.append(_run(lambda: open_lk(port), done))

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
        if dlg.exec() != QDialog.Accepted:
            return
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
            for x in tdb.conn.execute("SELECT id, status_url, case_number, court FROM mos_lk WHERE case_id IS NULL").fetchall():
                cid = moslk._link_case(tdb, dict(x))
                if cid:
                    tdb.conn.execute("UPDATE mos_lk SET case_id = ? WHERE id = ?", (cid, x["id"]))
            tdb.conn.commit()
            return batch.summary(res)

        def done(text, err):
            self.state.setText(err or text)
            self.refresh()
            win = self.window()
            if hasattr(win, "cases_tab"):
                win.cases_tab.refresh()
        self._sigs.append(_run(work, done))

    def help(self):
        QMessageBox.information(self, "Мосгорсуд — как это работает", (
            "Дела судов г. Москвы (районные суды и Московский городской суд) отслеживаются по карточкам портала "
            "mos-gorsud.ru так же, как дела на сайтах sudrf.ru: движение дела, заседания, документы (опубликованные "
            "тексты скачиваются в папку дела), исполнительные листы. Дела других инстанций добавляются по ссылкам "
            "в карточках («Номер дела в суде вышестоящей / нижестоящей инстанции»).\n\n"
            "Личный кабинет: нажмите «Открыть личный кабинет», войдите через mos.ru в окне браузера программы "
            "(том же, что и для ГАС «Правосудие»). После этого программа читает «Мои документы» и «Мои ходатайства» "
            "(каждые 30 минут, пока окно открыто), сообщает о новых записях и изменении статусов, связывает их с делами "
            "реестра. Кнопка «Добавить дела из личного кабинета» добавит в реестр дела, к которым приобщены поданные "
            "вами документы, с доверителем — лицом, в интересах которого подан документ."))
