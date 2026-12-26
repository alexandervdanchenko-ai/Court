"""Проверка дел, окно капчи, поиск дел по фамилии или наименованию, просмотр движения дела."""
from dataclasses import replace
from threading import Event
from weakref import ref

from PySide6.QtCore import QEvent, QObject, Qt, Signal, Slot
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QWidget, 
    QAbstractItemView, QApplication, QComboBox, QDialog, QDialogButtonBox,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from . import kartoteki as K
from . import monitor, sudrf
from .constants import ARB_CATEGORY
from .courts_seed import search_court_available
from . import license as LIC, maintenance


def _kad_allowed(db):
    try:
        return not LIC.COMMERCIAL_BUILD or (LIC.background_allowed(db) and not maintenance.pending(db))
    except Exception:
        return False


def _kad_permit_identity(db):
    """Fingerprint the exact admitted signed lease without retaining credentials."""
    if not LIC.COMMERCIAL_BUILD:
        return None
    try:
        from hashlib import sha256
        blob = LIC._load_state(db).get("blob")
        if isinstance(blob, str) and blob:
            return sha256(blob.encode("utf-8")).digest()
    except Exception:
        pass
    return None


def _kad_same_permit(db, identity):
    return not LIC.COMMERCIAL_BUILD or (identity is not None and _kad_permit_identity(db) == identity)


# ---------- капча ----------
class CaptchaDialog(QDialog):
    def __init__(self, png: bytes, court_name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Проверочный код")
        pm = QPixmap(); pm.loadFromData(png)
        img = QLabel()
        if not pm.isNull():
            screen = (self.parentWidget().window().screen() if self.parentWidget() is not None
                      else self.screen()) or QApplication.primaryScreen()
            area = screen.availableGeometry() if screen is not None else None
            width, height = pm.width() * 2, pm.height() * 2
            if area is not None:
                width = min(width, max(1, int(area.width() * 0.88) - 40))
                height = min(height, max(1, int(area.height() * 0.45)))
            img.setPixmap(pm.scaled(width, height, Qt.KeepAspectRatio))
        self.code = QLineEdit(); self.code.setPlaceholderText("Введите цифры с картинки")
        b = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        b.button(QDialogButtonBox.Ok).setText("Продолжить")
        b.button(QDialogButtonBox.Cancel).setText("Пропустить этот суд")
        b.accepted.connect(self.accept); b.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        heading = QLabel(f"Сайт суда запрашивает проверочный код:\n{court_name}")
        heading.setWordWrap(True)
        lay.addWidget(heading)
        lay.addWidget(img); lay.addWidget(self.code); lay.addWidget(b)
        from .ui_common import fit_to_screen
        fit_to_screen(self, None, None)
        self.code.setFocus()


def run_search(parent, session, court, kart, **criteria):
    """Поиск в одном суде (с капчей, если сайт её требует). Возвращает список SearchRow или None, если суд пропущен."""
    kart = sudrf.complete_kartoteka(session, court["url"], kart)
    form_url = sudrf.search_form_url(court["url"], kart)
    for attempt in range(3):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            html = session.get(form_url)
        finally:
            QApplication.restoreOverrideCursor()
        png, cid = sudrf.extract_captcha(html)
        code = None
        if png:
            d = CaptchaDialog(png, court["name"], parent)
            if not d.exec():
                return None
            code = d.code.text().strip()
        url = sudrf.search_url(court["url"], kart, captcha=code, captchaid=session.captcha_id(cid),
                               **{k: v for k, v in criteria.items() if v})
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            html = session.get(url)
            return sudrf.parse_search(html, url)
        except sudrf.SudrfError as e:
            if "проверочный код" in str(e) and attempt < 2:
                QMessageBox.information(parent, "Неверный код", "Код не принят сайтом, попробуйте ещё раз.")
                continue
            raise
        finally:
            QApplication.restoreOverrideCursor()
    return None


class _KadResult(QObject):
    # The worker retains only this relay, never the owner widget. The marker
    # remains until result delivery even if the cancelled dialog is destroyed.
    ready = Signal(object, str)

    def __init__(self, owner):
        super().__init__(QApplication.instance())
        self._owner_ref = ref(owner)

    @Slot(object, str)
    def _release_owner(self, *_):
        try:
            owner = self._owner_ref()
            if owner is not None and getattr(owner, "_kad_read_inflight", None) is self:
                owner._kad_read_inflight = None
        except RuntimeError:
            # A destroyed Qt wrapper cannot be revived by completion.
            pass
        finally:
            self.deleteLater()


def _kad_read_pending(owner):
    return getattr(owner, "_kad_read_inflight", None) is not None


class _KadRead(QDialog):
    def __init__(self, parent, callback):
        super().__init__(parent)
        self.setWindowTitle("КАД")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.cancel = Event()
        self.callback = callback
        cancel = self.cancel
        self.destroyed.connect(lambda *_: cancel.set())
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Чтение карточки КАД…"))
        stop = QPushButton("Отменить")
        stop.clicked.connect(self.reject)
        layout.addWidget(stop)
        parent.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Hide and obj is self.parent() and self.isVisible():
            self.reject()
        return super().eventFilter(obj, event)

    def hideEvent(self, event):
        self.cancel.set()
        self.callback = None
        super().hideEvent(event)

    @Slot(object, str)
    def _deliver(self, result, error):
        if self.cancel.is_set() or not self.isVisible():
            return
        callback = self.callback
        self.accept()
        callback(result, error)


def _start_kad_read(parent, db, case, callback):
    from . import kad, kad_navigation as KN, ui_jobs
    from .gas import port_of
    if (not _kad_allowed(db) or _kad_read_pending(parent)
            or any(d.isVisible() for d in parent.findChildren(_KadRead))):
        return
    permit = _kad_permit_identity(db)
    if not _kad_same_permit(db, permit):
        return
    port = port_of(db)
    snapshot = {k: case[k] for k in ("number", "url")}

    def deliver(result, error):
        # A queued completion cannot cross a lease replacement, even if the
        # new lease is already valid by the time the GUI consumes this result.
        if not _kad_allowed(db) or not _kad_same_permit(db, permit):
            callback(None, "Разрешение изменилось. Повторите запрос.")
        else:
            callback(result, error)

    dialog = _KadRead(parent, deliver)
    cancel = dialog.cancel
    relay = _KadResult(parent)
    parent._kad_read_inflight = relay
    relay.ready.connect(dialog._deliver, Qt.QueuedConnection)
    relay.ready.connect(relay._release_owner, Qt.QueuedConnection)

    def emit(result=None, error="Поиск в КАД сейчас недоступен."):
        relay.ready.emit(result, error)

    def work():
        if cancel.is_set():
            emit()
            return
        boundary_db = None
        try:
            if LIC.COMMERCIAL_BUILD:
                # The outer UI job owns a paid operation for drain tracking, but
                # each new outbound request must re-admit on a worker-local DB.
                from .db import Database
                from .paths import db_path
                boundary_db = Database(db_path())

            def admitted(call):
                if cancel.is_set():
                    raise kad.KadError(KN.search_message("cancelled"))
                if boundary_db is None:
                    return call()
                with LIC.paid_operation(boundary_db):
                    if cancel.is_set():
                        raise kad.KadError(KN.search_message("cancelled"))
                    if not _kad_same_permit(boundary_db, permit):
                        raise LIC.LicenseDenied("Разрешение изменилось. Повторите запрос.")
                    return call()

            # A shortened numeric query may resolve to an exact four-digit
            # year. KN.read_case still validates the controller's unique match
            # before invoking fetch; retain that complete number for strict fetch.
            expected = KN.KS.parse_query(snapshot["number"])

            def search(ticket):
                nonlocal expected
                result = admitted(lambda: KN.run_owned_search(replace(ticket, cancel=cancel)))
                if cancel.is_set():
                    return KN.KS.CaseSearchResult("cancelled")
                if isinstance(result, KN.KS.CaseSearchResult) and len(result.matches) == 1:
                    expected = KN.KS.parse_query(result.matches[0].number)
                return result

            def fetch(session, url, port):
                if expected is None or not expected.full_year:
                    raise kad.KadError(KN.search_message("unconfirmed"))
                return admitted(lambda: kad.fetch_card(session, url, port,
                                                        expected_number=expected.number, strict_identity=True))

            session = sudrf.Session()
            session.browser_port = port
            try:
                result = KN.read_case(session, snapshot, port, search=search, fetch=fetch)
                # If an in-flight read finished after expiry, never revive its
                # result by a later renewal before queued GUI delivery.
                result = admitted(lambda: result)
            finally:
                session.s.close()
        except kad.KadError as ex:
            emit(None, str(ex))
        except Exception:
            emit(None, "Не удалось прочитать карточку КАД.")
        else:
            emit(result, "")
        finally:
            if boundary_db is not None:
                boundary_db.conn.close()

    try:
        dialog.open()
        ui_jobs.start(work, paid=True, denied=emit, name="КАД: чтение карточки")
    except Exception:
        emit(None, "Не удалось запустить чтение КАД.")
    return dialog


def _find_kad_card(parent, db, case_id, case, on_bound):
    permit = _kad_permit_identity(db)
    def done(result, error):
        if not _kad_allowed(db):
            return
        if result is None:
            QMessageBox.warning(parent, "КАД", error)
        elif _bind_kad_card(parent, db, case_id, case, result[0], permit) and on_bound:
            on_bound()
    _start_kad_read(parent, db, case, done)
    return False  # only a synchronous binding returns True


def _bind_kad_card(parent, db, case_id, case, match, permit=None):
    def unchanged():
        current = db.case(case_id)
        return current is not None and all(current[k] == case[k] for k in ("number", "url", "court_id", "category"))

    if not _kad_allowed(db) or not _kad_same_permit(db, permit):
        return False
    if not unchanged():
        QMessageBox.information(parent, "КАД", "Реквизиты дела изменились. Повторите поиск.")
        return False
    if QMessageBox.question(parent, "Карточка найдена в КАД",
                            f"Номер: {match.number}\n{match.url}\n\nПривязать эту карточку к делу?",
                            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
        return False
    if not unchanged():
        QMessageBox.information(parent, "КАД", "Реквизиты дела изменились. Повторите поиск.")
        return False
    try:
        with LIC.paid_operation(db):
            if not _kad_allowed(db) or not _kad_same_permit(db, permit):
                return False
            db.update_case_fields(case_id, number=match.number, url=match.url)
    except LIC.LicenseDenied:
        return False
    return True


def find_card_interactive(parent, db, case_id, *, on_bound=None):
    """Разовый поиск карточки дела по номеру или УИД через форму поиска (с капчей)."""
    c = db.case(case_id)
    court = db.court(c["court_id"]) if c["court_id"] else None
    from . import kad_navigation as KN
    if KN.is_kad_case(c, court):
        return _find_kad_card(parent, db, case_id, c, on_bound)
    if not court or not court["url"]:
        QMessageBox.information(parent, "Нет адреса сайта",
                                f"Для суда «{c['court_name']}» не указан адрес сайта. Укажите его на вкладке «Суды» "
                                "либо вставьте в карточку дела ссылку на страницу дела.")
        return False
    if court["platform"] in ("vsrf", "ksrf"):
        from .ui_highcourt import HighCourtDialog
        from . import highcourt_search as HS
        # Заявитель — поисковый критерий; выбор всегда подтверждает пользователь.
        platform = court["platform"]
        number = (c["number"] or "").strip()
        dialog = HighCourtDialog(parent, platform=platform, fio="" if HS.number_matches(platform, number) else (c["client"] or ""),
                                 number=number if HS.number_matches(platform, number) else "")
        if not dialog.exec() or dialog.selected_card is None:
            return False
        try:
            HS.bind_existing(db, c, dialog.selected_card)
        except sudrf.SudrfError as e:
            QMessageBox.warning(parent, "Не удалось связать карточку", str(e))
            return False
        return True
    if court["platform"] == "mos-gorsud":
        from .gas import port_of
        if not (c["uid"] or c["number"]):
            QMessageBox.information(parent, "Нужен номер или УИД", "Укажите в карточке дела номер дела или УИД.")
            return False
        session = sudrf.Session()
        session.browser_port = port_of(db)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            url = monitor.find_mos_card(session, db, c)
        except monitor.NeedsCaptcha:
            url = None
        except sudrf.SudrfError as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(parent, "Ошибка", str(e)); return False
        QApplication.restoreOverrideCursor()
        if not url:
            QMessageBox.information(parent, "Не найдено", "Портал mos-gorsud.ru не нашёл дело с такими реквизитами. "
                                    "Откройте карточку дела на портале и вставьте её адрес в карточку дела в программе.")
            return False
        db.update_case_fields(case_id, url=url)
        return True
    if court["platform"] != "sudrf":
        QMessageBox.information(parent, "Пока недоступно", "Поиск на сайте этого суда пока не поддерживается.")
        return False
    kart = K.for_case(db, c["category"], court["level"])
    if not kart:
        QMessageBox.information(parent, "Картотека ещё не известна",
                                "Код картотеки для этого вида дел в этой инстанции программе пока не известен. "
                                "Вставьте в карточку дела ссылку на страницу дела: после первой проверки программа "
                                "запомнит картотеку и сможет искать в ней.")
        return False
    session = sudrf.Session()
    number = (c["number"] or "").split("~")[0].strip()
    try:
        rows = run_search(parent, session, court, kart, number="" if c["uid"] else number, uid=c["uid"] or "")
    except sudrf.SudrfError as e:
        QMessageBox.warning(parent, "Ошибка", str(e)); return False
    if rows is None:
        return False
    if not rows:
        QMessageBox.information(parent, "Не найдено", "Сайт суда не нашёл дело с такими реквизитами.")
        return False
    with_cursor = QApplication.instance() is not None
    if with_cursor:
        QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        row = monitor.pick_row(rows, number=number, uid=c["uid"], session=session, court_url=court["url"])
    finally:
        if with_cursor:
            QApplication.restoreOverrideCursor()
    if not monitor.bind_sudrf_search_row(db, c, row):
        QMessageBox.information(parent, "Уточните дело",
                                "Не подтверждено однозначное соответствие карточки делу. "
                                "Данные не изменены. Проверьте ссылку на сайте суда.")
        return False
    return True


def show_kad_instances(parent, db, case):
    def done(result, error):
        if not _kad_allowed(db):
            return
        current = db.case(case["id"])
        if current is None or any(current[k] != case[k] for k in ("number", "url", "court_id", "category")):
            return
        if result is None:
            QMessageBox.warning(parent, "Поиск в других инстанциях КАД", error)
            return
        _display_kad_instances(parent, *result)
    _start_kad_read(parent, db, case, done)


def _display_kad_instances(parent, match, card):
    from . import kad_navigation as KN
    rows = KN.published_proceedings(card)
    box = QMessageBox(parent)
    box.setTextFormat(Qt.PlainText)
    box.setWindowTitle("Производства по делу КАД")
    complete = not card.partial and len(rows) == len(card.instances)
    box.setIcon(QMessageBox.Information if rows and complete else QMessageBox.Warning)
    box.setText(f"{match.number}: подтверждённых производств — {len(rows)}.")
    lines = [f"• {p['court']} — {p['instance']}" +
             (f"; дата итога: {p['date']}" if p["date"] else "") +
             (f"; следующее заседание: {p['next']}" if p["next"] else "")
             for p in rows]
    if not complete or not rows:
        lines.append("Сведения получены не полностью; отсутствие других инстанций не подтверждено.")
    lines.append("Все показанные производства относятся к одной карточке КАД. "
                 "Повторно добавлять то же дело в реестр не требуется.")
    box.setDetailedText("\n".join(lines))
    box.setInformativeText("\n".join(lines[:6]))
    box.setStandardButtons(QMessageBox.Ok)
    box.exec()


# ---------- движение дела ----------
class EventsDialog(QDialog):
    def __init__(self, db, case_id, parent=None):
        super().__init__(parent)
        c = db.case(case_id)
        self.setWindowTitle(f"Движение дела {c['number'] or c['uid'] or ''}")

        t = QTableWidget(0, 4)
        t.setHorizontalHeaderLabels(["Дата", "Время", "Событие", "Место, результат, основание"])
        t.verticalHeader().setVisible(False)
        t.horizontalHeader().setStretchLastSection(True)
        t.setColumnWidth(0, 90); t.setColumnWidth(1, 60); t.setColumnWidth(2, 380)
        t.setWordWrap(True)
        rows = db.events(case_id)
        t.setRowCount(len(rows))
        for r, e in enumerate(rows):
            for col, v in enumerate([e["event_date"], e["event_time"], e["name"], e["result"]]):
                it = QTableWidgetItem(v or ""); it.setFlags(it.flags() & ~Qt.ItemIsEditable); t.setItem(r, col, it)
        t.resizeRowsToContents()
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Суд: {c['court_name'] or ''}\nСтороны: {c['parties'] or ''}\nПоследняя проверка: {c['last_checked'] or 'не проводилась'}"))
        lay.addWidget(t)
        b = QDialogButtonBox(QDialogButtonBox.Close); b.button(QDialogButtonBox.Close).setText("Закрыть")
        b.rejected.connect(self.reject); lay.addWidget(b)
        from .ui_common import fit_to_screen
        fit_to_screen(self, 1000, 600)


# ---------- поиск по фамилии / наименованию ----------
class SearchDialog(QDialog):
    add_requested = Signal(dict)

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Поиск дел по фамилии или наименованию")

        self.query = QLineEdit(); self.query.setPlaceholderText("Значение для поиска (например: Иванов, Ромашка, 7700000000)")
        self.crit = QComboBox()
        for k, t in [("name", "Фамилия / наименование"), ("inn", "ИНН"), ("ogrn", "ОГРН"), ("ogrnip", "ОГРНИП"),
                     ("number", "Номер дела"), ("uid", "УИД"), ("number_i", "Номер дела в 1-й инстанции (апелляция)")]:
            self.crit.addItem(t, k)
        self.date_from = QLineEdit(); self.date_from.setPlaceholderText("поступило с (ДД.ММ.ГГГГ)")
        self.date_to = QLineEdit(); self.date_to.setPlaceholderText("по (ДД.ММ.ГГГГ)")
        self.date_from.setProperty("compactChars", 12)
        self.date_to.setProperty("compactChars", 12)
        self.kind = QComboBox()
        for k, t in K.KINDS.items():
            if k != "offense":
                self.kind.addItem(t, t)
        self.kind.addItem(ARB_CATEGORY, ARB_CATEGORY)
        for combo in (self.kind, self.crit):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
        go = QPushButton("Искать"); go.clicked.connect(self.search)
        high = QPushButton("ВС РФ и КС РФ…"); high.clicked.connect(self.search_highcourts)
        high.setToolTip("Поиск по ФИО заявителя или номеру высшего суда с ручным выбором карточки")
        from PySide6.QtWidgets import QFormLayout, QSizePolicy
        top = QVBoxLayout()
        # A form keeps the value fields expandable at ordinary widths, while
        # WrapLongRows (prepare_window_content) stacks labels on narrow screens.
        filters = QFormLayout()
        filters.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        for combo in (self.kind, self.crit):
            combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            combo.setToolTip(combo.currentText())
            combo.currentTextChanged.connect(combo.setToolTip)
        filters.addRow("Вид дел:", self.kind)
        filters.addRow("Искать по:", self.crit)
        filters.addRow("Значение:", self.query)
        r2 = QHBoxLayout(); r2.addWidget(QLabel("Поступило:"))
        r2.addWidget(self.date_from, 1); r2.addWidget(self.date_to, 1); r2.addWidget(go)
        high_row = QHBoxLayout(); high_row.addWidget(high); high_row.addStretch()
        self.date_from.setPlaceholderText("с ДД.ММ.ГГГГ"); self.date_to.setPlaceholderText("по ДД.ММ.ГГГГ")
        top.addLayout(filters); top.addLayout(r2); top.addLayout(high_row)

        from .ui_common import CourtTree
        self.courts = CourtTree(db, mode="select",
                                available=lambda c: search_court_available(c, kad_search_available=callable(getattr(self, "_search_kad", None))))
        self.courts.setMinimumHeight(60)
        cb = QHBoxLayout()
        for text, slot in [("Отметить все", lambda: self.courts.set_all(True)), ("Снять все", lambda: self.courts.set_all(False)),
                           ("Развернуть", self.courts.expandAll), ("Свернуть", self.courts.collapseAll)]:
            bt = QPushButton(text); bt.clicked.connect(slot); cb.addWidget(bt)
        cb.addStretch()

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Суд", "№ дела", "Поступило", "Категория / стороны", "Судья", "Решение", "Дата решения"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        for i, w in enumerate([200, 150, 80, 380, 150, 180]):
            self.table.setColumnWidth(i, w)
        self.table.setWordWrap(True)
        add = QPushButton("Добавить выбранное дело в мониторинг"); add.clicked.connect(self.add_selected)
        self.status = QLabel("")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setProperty("boundedInfo", True)

        from PySide6.QtWidgets import QScrollArea, QFrame
        outer = QVBoxLayout(self)
        body = QWidget()
        lay = QVBoxLayout(body); lay.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(); scroll.setObjectName("searchContentScroll"); scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True); scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        lay.addLayout(top)
        intro = QLabel("Суды для поиска (перечень и галочки по умолчанию задаются на вкладке «Суды»). "
                             "Если сайт требует проверочный код, программа покажет его (у кассационных судов кода нет). "
                             "Картотека выбирается по виду дела и уровню суда: первая инстанция, апелляция, кассация. Для КАД используйте номер дела.")
        intro.setWordWrap(True)
        intro.setProperty("_courtInfoBounded", True)
        intro.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        lay.addWidget(intro)
        from PySide6.QtWidgets import QSplitter
        split = QSplitter(Qt.Vertical)
        top_w = QWidget(); tl = QVBoxLayout(top_w); tl.setContentsMargins(0, 0, 0, 0); tl.addLayout(cb); tl.addWidget(self.courts)
        split.addWidget(top_w); split.addWidget(self.table); split.setSizes([220, 400])
        lay.addWidget(split)
        outer.addWidget(self.status)
        outer.addWidget(add)
        from .ui_common import wrap_rows, fit_to_screen
        wrap_rows(self, min_width=300)
        # Keep the status readable via its own vertical viewport, without
        # reserving 112px for an empty message at startup.
        status_viewport = self.status.parentWidget()
        status_scroll = status_viewport.parentWidget() if status_viewport else None
        if isinstance(status_scroll, QScrollArea):
            status_scroll.setMaximumHeight(48)
        fit_to_screen(self, 1150, 720)
        self.rows = []

    def search(self):
        if _kad_read_pending(self):
            self.status.setText("Предыдущее чтение КАД ещё завершается.")
            return
        q = self.query.text().strip()
        if len(q) < 3:
            QMessageBox.information(self, "Поиск", "Введите не менее трёх символов."); return
        key = self.crit.currentData()
        criteria = {key: q.upper() if key == "uid" else q,
                    "entry_from": self.date_from.text().strip(), "entry_to": self.date_to.text().strip()}
        self.rows = []; self.table.setRowCount(0)
        self._kad_prefills = {}
        errors = []
        ids = self.courts.checked_ids()
        from . import kad_navigation as KN
        chosen = [self.db.court(i) for i in ids]
        kad_courts = [c for c in chosen if c is not None and c["platform"] == "kad"]
        numeric_kad = key in ("number", "number_i") and KN.KS.parse_query(q) is not None
        kad_only = numeric_kad or self.kind.currentData() == KN.CATEGORY

        def finish(errors):
            self._finish_search(key, q, criteria, chosen, kad_only, errors)

        if kad_courts:
            self._search_kad(key, q, kad_courts, finish)
            return
        if kad_only:
            errors.append("КАД: отметьте арбитражные суды для поиска.")
        finish(errors)

    def _finish_search(self, key, q, criteria, chosen, kad_only, errors):
        if kad_only:
            self.status.setText(f"Найдено дел: {len(self.rows)}." + (" Ошибки: " + "; ".join(errors) if errors else ""))
            return
        session = sudrf.Session()
        ids = [c["id"] for c in chosen if c is not None and c["platform"] in ("sudrf", "mos-gorsud")]
        mos = [i for i in ids if (self.db.court(i)["platform"] or "") == "mos-gorsud"]
        if mos:
            errors += self._search_mos(session, key, q, set(mos))
        for court_id in [i for i in ids if i not in mos]:
            court = self.db.court(court_id)
            self.status.setText(f"Поиск: {court['name']}…"); QApplication.processEvents()
            try:
                if key == "number_i" and court["level"] == "district":
                    continue
                kart = K.for_case(self.db, self.kind.currentData(), court["level"])
                if not kart:
                    errors.append(f"{court['name']}: картотека «{self.kind.currentText()}» для этой инстанции ещё не известна")
                    continue
                found = run_search(self, session, court, kart, **criteria)
            except sudrf.SudrfError as e:
                errors.append(f"{court['name']}: {e}"); continue
            for r in found or []:
                self.rows.append((court, r))
                n = self.table.rowCount(); self.table.insertRow(n)
                for col, v in enumerate([court["name"], r.number, r.entry_date, r.parties, r.judge, r.decision, r.decision_date]):
                    cell = QTableWidgetItem(v); cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                    self.table.setItem(n, col, cell)
            self.table.resizeRowsToContents()
        self.status.setText(f"Найдено дел: {len(self.rows)}." + (" Ошибки: " + "; ".join(errors) if errors else ""))

    def search_highcourts(self):
        from .ui_highcourt import HighCourtDialog
        from . import highcourt_search as HS
        query = self.query.text().strip()
        platform = "vsrf" if HS.number_matches("vsrf", query) else "ksrf" if HS.number_matches("ksrf", query) else None
        # Для нового поиска выбор суда не закреплён: пользователь сам указывает нужный.
        d = HighCourtDialog(self, fio=query if self.crit.currentData() == "name" and platform is None else "",
                            number=query if platform else "")
        if platform:
            d.platform.setCurrentIndex(d.platform.findData(platform))
        if not d.exec() or d.selected_card is None:
            return
        try:
            pre = HS.prefill_for(self.db, d.selected_card, self.kind.currentData())
        except sudrf.SudrfError as e:
            QMessageBox.warning(self, "Карточка высшего суда", str(e))
            return
        self.add_requested.emit(pre)

    def _add_row(self, court, r):
        self.rows.append((court, r))
        n = self.table.rowCount(); self.table.insertRow(n)
        for col, v in enumerate([court["name"], r.number, r.entry_date, r.parties, r.judge, r.decision, r.decision_date]):
            cell = QTableWidgetItem(v); cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(n, col, cell)

    def _kad_form(self):
        return (self.query.text(), self.crit.currentData(), tuple(self.courts.checked_ids()),
                self.kind.currentData(), self.date_from.text(), self.date_to.text())

    def _search_kad(self, key, q, courts, finish):
        if key not in ("number", "number_i"):
            return finish(["КАД: адресный поиск поддерживает только номер дела, не фамилию/ИНН/УИД."])
        if self.date_from.text().strip() or self.date_to.text().strip():
            return finish(["КАД: адресный поиск по номеру не поддерживает фильтр даты. Очистите даты."])
        if not _kad_allowed(self.db):
            return finish(["КАД: поиск сейчас недоступен."])
        form = self._kad_form()
        self.status.setText("Поиск по номеру в КАД…")

        def done(result, error):
            if not _kad_allowed(self.db) or form != self._kad_form():
                self.status.setText("КАД: реквизиты поиска изменились или доступ отозван.")
                return
            finish(["КАД: " + error] if result is None else self._kad_rows(key, courts, *result))

        dialog = _start_kad_read(self, self.db, {"number": q, "url": ""}, done)
        if dialog is not None:
            dialog.rejected.connect(lambda: self.status.setText("Поиск в КАД отменён."))
        else:
            self.status.setText("КАД: поиск сейчас недоступен.")

    def _kad_rows(self, key, courts, match, card):
        from . import kad_navigation as KN
        matched = KN.selected_proceedings(card, courts, higher_only=key == "number_i")
        if not matched:
            return ["КАД: карточка найдена, но принадлежность к отмеченным инстанциям не подтверждена; это не доказывает отсутствие дела."]
        # One public card is one registry record even if several selected
        # courts occur in its proceedings. Preserve explicitly printed levels.
        context = dict(matched[0][0])
        context["name"] = " / ".join(dict.fromkeys(c["name"] for c, _ in matched))
        scope = "; ".join(dict.fromkeys(f"{p['court']}, {p['instance']}" for _, p in matched))
        parties = "; ".join(f"{r}: {n}" for r, n, _inn in card.parties)
        choices = {}
        for court, p in matched:
            label = KN.instance_display(p["instance"])
            if label:
                choices[(court["id"], label)] = (f"{court['name']} — {label}", {
                    "court_id": court["id"], "url": match.url, "number": match.number,
                    "category": KN.CATEGORY, "instance": label, "parties": parties,
                })
        if not choices:
            return ["КАД: карточка найдена, но вид опубликованного производства неизвестен. Уточните его на сайте."]
        row = sudrf.SearchRow(match.number, match.url, card.entry_date or "",
                              "\n".join(x for x in (scope, parties) if x), card.judge or "", "", "", [])
        # Every verified court/instance context remains available to choose.
        # The same public UUID occupies exactly one search result row.
        self._kad_prefills[len(self.rows)] = tuple(choices.values())
        self._add_row(context, row)
        self.table.resizeRowsToContents()
        return ["КАД: хронология получена не полностью; возможны другие производства."] if card.partial else []

    def _search_mos(self, session, key, q, ids):
        """Суды г. Москвы: один запрос к поиску портала mos-gorsud.ru (капчи нет), результаты — по отмеченным судам."""
        from . import mosgorsud as MG
        from .gas import port_of
        crit = {"name": "participant", "number": "number", "uid": "uid"}.get(key)
        if not crit:
            return ["суды г. Москвы (mos-gorsud.ru): поиск по ИНН, ОГРН и номеру дела в 1-й инстанции порталом не "
                    "поддерживается — используйте фамилию (наименование), номер дела или УИД"]
        self.status.setText("Поиск: суды г. Москвы (mos-gorsud.ru)…"); QApplication.processEvents()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            found = MG.search(session, port_of(self.db), **{crit: q.upper() if crit == "uid" else q})
        except sudrf.SudrfError as e:
            return [f"суды г. Москвы (mos-gorsud.ru): {e}"]
        finally:
            QApplication.restoreOverrideCursor()
        for r in found:
            court = self.db.mos_court(r["url"], r["court"] or "")
            if court is None or court["id"] not in ids:
                continue
            parties = "; ".join(f"{a.capitalize()}: {b}" for a, b in r["parties"])
            number = r["number"] + (f" ~ {r['alt']}" if r["alt"] else "")
            self._add_row(court, sudrf.SearchRow(number, r["url"], "", "\n".join(x for x in (r["category"], parties) if x),
                                                  r["judge"], "", r["state"], []))
        return []

    def add_selected(self):
        r = self.table.currentRow()
        if not 0 <= r < len(self.rows):
            return
        court, row = self.rows[r]
        if court["platform"] == "kad":
            if not _kad_allowed(self.db):
                return
            choices = getattr(self, "_kad_prefills", {}).get(r, ())
            if len(choices) == 1:
                self.add_requested.emit(dict(choices[0][1]))
            elif len(choices) > 1:
                from PySide6.QtWidgets import QInputDialog
                labels = [str(n) + ". " + label for n, (label, _) in enumerate(choices, 1)]
                value, ok = QInputDialog.getItem(self, "Производства КАД",
                                                "Выберите суд и опубликованную инстанцию одного дела", labels, 0, False)
                if (ok and value in labels and _kad_allowed(self.db) and self.table.currentRow() == r
                        and r < len(self.rows) and self.rows[r][1] is row
                        and getattr(self, "_kad_prefills", {}).get(r) is choices):
                    self.add_requested.emit(dict(choices[labels.index(value)][1]))
            return
        self.add_requested.emit({
            "court_id": court["id"], "url": row.url, "number": row.number,
            "category": self.kind.currentData(),
            "instance": {"regional": "Апелляция", "cassation": "Кассация"}.get(court["level"], "Первая инстанция"),
            "parties": row.parties.replace("\n", "; "),
        })
