"""CourtMonitor Admin: standalone, synthetic native preview.

This module deliberately has no courtmon/server imports, HTTP transport,
database access, signing code, payment-provider credentials, or local issuer login.
Run: python -m admin_client.app (requires PySide6 for the native window).
"""
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
import os
import re
from urllib.parse import urlsplit
import webbrowser

APP_NAME = "CourtMonitor Admin"
APP_ID = "Danchenko.CourtMonitor.Admin"
PROFILE_NAME = "CourtMonitor-admin"
# Default-disabled source prototype. Future separately signed admin packaging
# must set BOTH constants at build time after review. Not a runtime setting.
LIVE_STAFF_ENABLED = False
LIVE_STAFF_ORIGIN = ""
PREVIEW = "ДЕМО · ВЫМЫШЛЕННЫЕ ДАННЫЕ"
REFERENCE_DATE = date(2026, 12, 23)


def profile_root():
    """Reserved separate client profile; this preview does not create/write it."""
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / PROFILE_NAME


def _staff_url(origin):
    """Fixed HTTPS DNS origin, with no arbitrary paths, ports, credentials or local issuer."""
    if not isinstance(origin, str) or not re.fullmatch(r"https://[A-Za-z0-9.-]+/?", origin):
        return None
    try:
        p = urlsplit(origin)
        host = p.hostname
        if not host or p.username is not None or p.password is not None or p.query or p.fragment or p.path not in ("", "/"):
            return None
        # DNS name only, not localhost/private IP or redirect-by-query.
        if (len(host) > 253 or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", host)
                or host.endswith((".localhost", ".local", ".internal", ".invalid", ".example", ".test"))):
            return None
        return "https://" + host + "/staff"
    except ValueError:
        return None


def live_target():
    return _staff_url(LIVE_STAFF_ORIGIN) if LIVE_STAFF_ENABLED is True else None


def open_live_staff(approved=False, *, opener=None):
    """Only explicit operator action, fixed release origin, system browser.
    No token/cookie extraction, embedded scripts, custom HTTP or auth protocol.
    """
    target = live_target()
    if approved is not True or not target:
        return False
    return bool((opener or webbrowser.open)(target, new=2))


@dataclass(frozen=True)
class Account:
    id: str
    email: str
    paid_until: date
    state: str
    lease: str
    reports: int
    refund_hold: bool = False


@dataclass(frozen=True)
class Payment:
    id: str
    account_id: str
    date: str
    amount_kopecks: int
    state: str
    lease: str

    @property
    def amount(self):
        return f"{self.amount_kopecks // 100:,}".replace(",", " ") + f",{self.amount_kopecks % 100:02d} ₽"


@dataclass(frozen=True)
class Report:
    id: str
    account_id: str
    area: str
    state: str


@dataclass(frozen=True)
class AuditItem:
    actor: str
    action: str
    account_id: str
    before: str
    after: str
    reason: str


class PreviewStore:
    """Entirely synthetic and memory-only, never used as a server authorization source."""
    def __init__(self):
        self.role = "owner"
        self._accounts = {
            "SYN-01": Account("SYN-01", "synthetic.one@example.invalid", date(2027,1,18), "active", "Срок разрешения до 25.12" , 1),
            "SYN-02": Account("SYN-02", "synthetic.two@example.invalid", date(2026,12,22), "expired", "Разрешение истекло", 0),
            "SYN-03": Account("SYN-03", "synthetic.three@example.invalid", date(2027,1,20), "blocked", "Ожидает освобождения ПК", 2, True),
            "SYN-04": Account("SYN-04", "synthetic.four@example.invalid", date(2026,12,30), "trial", "Разрешение не выдавалось", 0),
        }
        self._payments = (
            Payment("SYN-P-1", "SYN-01", "23.12.2026 10:00", 99900, "Зачислено", "Разрешение сформировано"),
            Payment("SYN-P-2", "SYN-02", "23.12.2026 09:00", 99900, "Ожидает", "Не выдано"),
            Payment("SYN-P-3", "SYN-03", "22.12.2026 15:10", 99900, "Проверка возврата", "Доступ заблокирован"),
        )
        self._reports = (
            Report("SYN-R-1", "SYN-01", "Мониторинг · тайм-аут", "new"),
            Report("SYN-R-2", "SYN-03", "Подключение · диагностический код", "reviewing"),
            Report("SYN-R-3", "SYN-03", "Синхронизация · тестовый сбой", "reviewing"),
        )
        self._audit = [AuditItem("Демо-владелец","Блокировка","SYN-03","active","blocked","Синтетический возврат")]

    def set_role(self, role):
        if role not in ("owner", "support"):
            raise ValueError("Недопустимая роль демо.")
        self.role = role

    def accounts(self, query=""):
        needle = query.strip().casefold()
        return [a for a in self._accounts.values() if not needle or needle in (a.id+" "+a.email).casefold()]

    def payments(self):
        return self._payments if self.role == "owner" else ()

    def reports(self):
        return self._reports

    def audit(self):
        return tuple(self._audit) if self.role == "owner" else ()

    def preview_change(self, account_id, action, reason, *, approved=False):
        if self.role != "owner" or approved is not True:
            raise PermissionError("Только подтверждённое действие демо-владельца.")
        if action not in ("extend", "block", "unblock") or reason not in ("pilot", "technical", "owner"):
            raise ValueError("Недопустимое демонстрационное действие.")
        old = self._accounts.get(account_id)
        if old is None:
            raise ValueError("Нет такого синтетического аккаунта.")
        if old.refund_hold and action in ("extend", "unblock"):
            raise PermissionError("Имитация: сначала требуется сверка возврата.")
        if action == "extend":
            new = replace(old, paid_until=max(old.paid_until,REFERENCE_DATE)+timedelta(days=30))
            before, after = old.paid_until.isoformat(), new.paid_until.isoformat()
        else:
            new = replace(old, state="blocked" if action=="block" else "active")
            before, after = old.state, new.state
        self._accounts[account_id] = new
        self._audit.append(AuditItem("Демо-владелец",action,account_id,before,after,reason))
        return new


STATE = {"active":"Активна", "expired":"Истекла", "blocked":"Заблокирована", "trial":"Пробная"}
REPORT_STATE = {"new":"Новый","reviewing":"На проверке","resolved":"Закрыт"}


def main(*, fixture_reader=None):
    # Code-only development seam. CLI/default preview never enters it; no URL,
    # credentials or command-line/runtime-env override is accepted.
    if fixture_reader is not None:
        if LIVE_STAFF_ENABLED is not False or LIVE_STAFF_ORIGIN != "":
            raise PermissionError("Тестовый просмотр несовместим с рабочей сборкой.")
        from admin_client.staff_readonly import ReadOnlyStaffReader
        if type(fixture_reader) is not ReadOnlyStaffReader:
            raise TypeError("Требуется локальный проверочный адаптер.")
    # GUI isolated from the model; tests import this module without PySide6.
    import sys
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (QApplication,QComboBox,QHBoxLayout,QHeaderView,QLabel,QLineEdit,
        QMainWindow,QMessageBox,QPushButton,QTabWidget,QTableWidget,QTableWidgetItem,QVBoxLayout,QWidget)

    class Window(QMainWindow):
        def __init__(self):
            super().__init__()
            self.store = PreviewStore()
            self.selected_id = None
            self.setWindowTitle(APP_NAME + " · автономный предварительный просмотр")
            self.resize(1060,690)
            self.setMinimumSize(720,460)
            panel = QWidget()
            layout = QVBoxLayout(panel)
            layout.setContentsMargins(20,18,20,18)
            layout.setSpacing(12)
            self.setCentralWidget(panel)
            header = QHBoxLayout()
            title = QLabel("CourtMonitor  /  Управление")
            title.setObjectName("Title")
            header.addWidget(title,1)
            role_label = QLabel("Демонстрационная роль:")
            self.role = QComboBox()
            self.role.addItem("Владелец","owner")
            self.role.addItem("Поддержка","support")
            self.role.currentIndexChanged.connect(self.change_role)
            header.addWidget(role_label)
            header.addWidget(self.role)
            layout.addLayout(header)
            banner = QLabel(PREVIEW + "   |   Сервер не подключён · операции не отправляются")
            banner.setWordWrap(True)
            banner.setObjectName("Banner")
            layout.addWidget(banner)
            self.summary = QLabel()
            self.summary.setWordWrap(True)
            layout.addWidget(self.summary)
            self.tabs = QTabWidget()
            layout.addWidget(self.tabs,1)
            accounts = QWidget()
            al = QVBoxLayout(accounts)
            self.search = QLineEdit()
            self.search.setPlaceholderText("Поиск по демонстрационному ID или email")
            self.search.textChanged.connect(self.refresh_accounts)
            al.addWidget(self.search)
            self.account_table = self.table(("ID","Аккаунт","Подписка","До","Разрешение ПК","Ошибки"))
            self.account_table.itemSelectionChanged.connect(self.choose_account)
            al.addWidget(self.account_table,1)
            self.detail = QLabel("Выберите синтетический аккаунт.")
            self.detail.setWordWrap(True)
            al.addWidget(self.detail)
            controls = QHBoxLayout()
            self.reason = QComboBox()
            for code,label in (("pilot","Пилот"),("technical","Технический сбой"),("owner","Решение владельца")):
                self.reason.addItem(label,code)
            controls.addWidget(QLabel("Основание демо:"))
            controls.addWidget(self.reason)
            self.actions=[]
            for code,label in (("extend","Демо: +30 дней"),("block","Демо: блокировать"),("unblock","Демо: разблокировать")):
                btn=QPushButton(label)
                btn.clicked.connect(lambda _checked=False,action=code:self.preview_action(action))
                controls.addWidget(btn)
                self.actions.append(btn)
            al.addLayout(controls)
            self.tabs.addTab(accounts,"Аккаунты и лицензии")
            self.payment_table=self.table(("ID","Аккаунт","Дата","Сумма","Состояние СБП","Разрешение ПК"))
            self.tabs.addTab(self.payment_table,"Оплаты · демо")
            self.report_table=self.table(("ID","Аккаунт","Область","Состояние"))
            self.tabs.addTab(self.report_table,"Поддержка · демо")
            self.audit_table=self.table(("Оператор","Действие","Аккаунт","До","После","Основание"))
            self.tabs.addTab(self.audit_table,"Аудит · демо")
            bottom=QHBoxLayout()
            self.status=QLabel("Просмотр выполняется локально. Нет реальных аккаунтов, ключей и оплат.")
            self.status.setWordWrap(True)
            bottom.addWidget(self.status,1)
            live=QPushButton("Открыть закрытую серверную панель")
            live.setEnabled(bool(live_target()))
            live.setToolTip("Только фиксированный адрес отдельно утверждённой административной сборки; в этом прототипе выключен.")
            live.clicked.connect(self.open_staff)
            bottom.addWidget(live)
            layout.addLayout(bottom)
            self.refresh_all()

        def table(self, headers):
            t=QTableWidget(0,len(headers))
            t.setHorizontalHeaderLabels(headers)
            t.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
            t.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
            t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            t.verticalHeader().hide()
            t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            t.horizontalHeader().setStretchLastSection(True)
            t.setAlternatingRowColors(True)
            return t

        def fill(self, table, rows):
            table.setRowCount(len(rows))
            for i,row in enumerate(rows):
                for j,value in enumerate(row):
                    table.setItem(i,j,QTableWidgetItem(str(value)))

        def refresh_accounts(self):
            if not hasattr(self,"account_table"):
                return
            rows=self.store.accounts(self.search.text())
            self.selected_id=None
            self.account_table.clearSelection()
            self.fill(self.account_table,[(a.id,a.email,STATE[a.state],a.paid_until.strftime("%d.%m.%Y"),
                                           a.lease,a.reports) for a in rows])
            self.choose_account()

        def refresh_all(self):
            accounts=self.store.accounts()
            self.summary.setText("Демо: "+str(len(accounts))+" аккаунта  •  "+
                                 str(sum(a.state=="active" for a in accounts))+" активных  •  "+
                                 str(len(self.store.reports()))+" отчёта")
            self.tabs.setTabVisible(1,self.store.role=="owner")
            self.tabs.setTabVisible(3,self.store.role=="owner")
            self.refresh_accounts()
            self.fill(self.payment_table,[(p.id,p.account_id,p.date,p.amount,p.state,p.lease) for p in self.store.payments()])
            self.fill(self.report_table,[(r.id,r.account_id,r.area,REPORT_STATE[r.state]) for r in self.store.reports()])
            self.fill(self.audit_table,[(a.actor,a.action,a.account_id,a.before,a.after,a.reason) for a in self.store.audit()])

        def choose_account(self):
            if not hasattr(self,"actions"):
                return
            selection=self.account_table.selectedItems()
            row=selection[0].row() if selection else -1
            id_item=self.account_table.item(row,0) if row>=0 else None
            self.selected_id=id_item.text() if id_item else None
            selected=next((a for a in self.store.accounts() if a.id==self.selected_id),None)
            if selected:
                self.detail.setText(selected.id+" · "+selected.email+"\n"+
                    "Статус подписки: "+STATE[selected.state]+
                    (" · Требуется сверка возврата" if selected.refund_hold else "")+
                    "\nСведения об аренде синтетические и не подтверждают доставку разрешения.")
            else:
                self.detail.setText("Выберите синтетический аккаунт.")
            enabled=bool(selected and self.store.role=="owner")
            self.reason.setEnabled(enabled)
            for btn in self.actions:
                btn.setEnabled(enabled)

        def change_role(self):
            if hasattr(self,"tabs"):
                self.store.set_role(self.role.currentData())
                self.refresh_all()

        def preview_action(self, action):
            if not self.selected_id:
                return
            target=self.selected_id
            choice=QMessageBox.question(self,"Только демонстрация",
                "Изменить вымышленную запись "+target+" в памяти?\nНикакие реальные аккаунты или платежи не изменятся.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if choice!=QMessageBox.Yes:
                return
            try:
                self.store.preview_change(target,action,self.reason.currentData(),approved=True)
            except (ValueError,PermissionError) as ex:
                self.status.setText(str(ex))
            else:
                self.refresh_all()
                self.status.setText("ДЕМО: изменена только синтетическая запись в памяти.")

        def open_staff(self):
            target=live_target()
            if not target:
                return
            ok=QMessageBox.question(self,"Отдельный вход владельца/поддержки",
                "Открыть в системном браузере закреплённый адрес "+target+"?\n"
                "Вход и права проверяет сервер, не это приложение.",
                QMessageBox.Yes | QMessageBox.No,QMessageBox.No)==QMessageBox.Yes
            if ok and not open_live_staff(True):
                self.status.setText("Не удалось открыть серверную панель.")

    if sys.platform=="win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except (AttributeError,OSError):
            pass
    app=QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("Danchenko")
    app.setStyleSheet("""
        QWidget {background:#EAF1F4;color:#29303A;font-size:13px;}
        QLabel#Title {background:transparent;color:#39404B;font-size:21px;font-weight:700;}
        QLabel#Banner {background:#39404B;color:#FFFFFF;padding:11px;border-left:5px solid #910029;font-weight:700;}
        QLineEdit,QComboBox {background:white;border:1px solid #CBD6DC;border-radius:4px;padding:7px;}
        QPushButton {background:#910029;color:white;border:0;border-radius:4px;padding:8px 13px;}
        QPushButton:disabled {background:#C7CFD4;color:#59616B;}
        QTabWidget::pane {border:1px solid #CBD6DC;background:white;}
        QTabBar::tab {background:#DCE5E9;padding:10px 15px;color:#39404B;}
        QTabBar::tab:selected {background:white;border-bottom:3px solid #910029;color:#910029;}
        QTableWidget {background:white;alternate-background-color:#F5F9FB;border:1px solid #CBD6DC;gridline-color:#E4EAED;selection-background-color:#F0D8DD;selection-color:#29303A;}
        QHeaderView::section {background:#39404B;color:white;padding:7px;border:0;border-right:1px solid #53606C;}
    """)
    if fixture_reader is None:
        window=Window()
    else:
        from admin_client.staff_fixture_qt import create_fixture_window
        window=create_fixture_window(fixture_reader)
    window.show()
    return app.exec()


if __name__=="__main__":
    raise SystemExit(main())
