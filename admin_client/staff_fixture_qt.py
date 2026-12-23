"""Explicit in-process synthetic staff fixture window (source-only Qt gate).

Only a trusted development test harness can supply an authenticated
ReadOnlyStaffReader. The normal preview has no entry point into this mode.
No server auth, endpoint, transport, mutation, role selector or background poll.
"""
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QMainWindow, QPushButton, QTabWidget,
    QTableWidget, QTableWidgetItem, QHeaderView, QVBoxLayout, QWidget,
)

from admin_client.staff_fixture_session import StaffFixtureSession


def create_fixture_window(reader):
    return StaffFixtureWindow(reader)


class StaffFixtureWindow(QMainWindow):
    def __init__(self, reader):
        # Defence in depth, including direct class construction by a harness.
        from admin_client.app import LIVE_STAFF_ENABLED, LIVE_STAFF_ORIGIN
        from admin_client.staff_readonly import ReadOnlyStaffReader
        if LIVE_STAFF_ENABLED is not False or LIVE_STAFF_ORIGIN != "":
            raise PermissionError("Тестовый просмотр несовместим с рабочей сборкой.")
        if type(reader) is not ReadOnlyStaffReader:
            raise TypeError("Требуется локальный проверочный адаптер.")
        super().__init__()
        self.setWindowTitle("CourtMonitor Admin · проверка локального API")
        self.resize(1060,690)
        self.setMinimumSize(720,460)
        self._closed = False
        self._busy = False
        self._view = None
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(20,18,20,18)
        layout.setSpacing(12)
        self.setCentralWidget(panel)
        title = QLabel("CourtMonitor  /  Управление")
        title.setObjectName("Title")
        layout.addWidget(title)
        banner = QLabel("ТЕСТОВЫЙ API · ВЫМЫШЛЕННЫЕ ДАННЫЕ | Только чтение, без сети")
        banner.setObjectName("Banner")
        banner.setWordWrap(True)
        layout.addWidget(banner)
        self.identity = QLabel("Роль не подтверждена.")
        self.identity.setWordWrap(True)
        layout.addWidget(self.identity)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs,1)
        self.accounts = QWidget()
        account_layout = QVBoxLayout(self.accounts)
        search_row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Точный тестовый email (.invalid)")
        self.search.setMaxLength(255)
        self.find = QPushButton("Найти")
        self.find.clicked.connect(self._search)
        self.search.returnPressed.connect(self._search)
        self.all_accounts = QPushButton("Обновить список")
        self.all_accounts.clicked.connect(lambda:self._request("accounts"))
        search_row.addWidget(self.search,1)
        search_row.addWidget(self.find)
        search_row.addWidget(self.all_accounts)
        account_layout.addLayout(search_row)
        self.account_table = self._table()
        account_layout.addWidget(self.account_table,1)
        self.tabs.addTab(self.accounts,"Аккаунты и лицензии")

        self.payments = QWidget()
        payment_layout = QVBoxLayout(self.payments)
        self.payment_refresh = QPushButton("Обновить ленту")
        self.payment_refresh.clicked.connect(lambda:self._request("payments"))
        payment_layout.addWidget(self.payment_refresh)
        self.payment_table = self._table()
        payment_layout.addWidget(self.payment_table,1)
        self.tabs.addTab(self.payments,"Оплаты")
        self.tabs.setTabVisible(1,False)
        self.tabs.currentChanged.connect(self._change_tab)

        controls = QHBoxLayout()
        self.next_page = QPushButton("Следующая страница")
        self.next_page.clicked.connect(lambda:self._request("next"))
        self.close_session = QPushButton("Закрыть локальный сеанс")
        self.close_session.clicked.connect(self._close_session)
        controls.addWidget(self.next_page)
        controls.addStretch(1)
        controls.addWidget(self.close_session)
        layout.addLayout(controls)
        self.status = QLabel("Явное чтение с локального проверочного API. Роль определяется ответом сервера.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.session = StaffFixtureSession(reader,clear_display=self._clear_display,display=self._display)
        self._clear_display()
        self.status.setText("Нажмите «Обновить список». Серверные операции не отправляются.")

    @staticmethod
    def _table():
        table = QTableWidget(0,0)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True)
        table.setAlternatingRowColors(True)
        return table

    @staticmethod
    def _fill(table, headings, rows):
        table.setColumnCount(len(headings))
        table.setHorizontalHeaderLabels(headings)
        table.setRowCount(len(rows))
        for i,row in enumerate(rows):
            for j,value in enumerate(row):
                table.setItem(i,j,QTableWidgetItem(value))

    def _clear_display(self):
        # Both views and all selection/filter details disappear BEFORE /me.
        for table in (self.account_table,self.payment_table):
            table.clearSelection()
            table.clearContents()
            table.setRowCount(0)
            table.setColumnCount(0)
        self.search.clear()
        self._view = None
        self.identity.setText("Роль не подтверждена.")
        self.next_page.setEnabled(False)
        with QSignalBlocker(self.tabs):
            self.tabs.setCurrentIndex(0)
            self.tabs.setTabVisible(1,False)
        self.status.setText("Проверяем права чтения…")

    def _display(self, view):
        self._view = view
        if view.identity is None:
            self.identity.setText("Роль не подтверждена.")
            self.status.setText(view.notice)
            return
        role = "Владелец" if view.identity.role=="owner" else "Поддержка"
        self.identity.setText(role+" · "+view.identity.email+" · проверено при чтении")
        with QSignalBlocker(self.tabs):
            self.tabs.setTabVisible(1,view.payments_visible)
            is_payments = view.section=="payments" and view.payments_visible
            self.tabs.setCurrentIndex(1 if is_payments else 0)
        target = self.payment_table if is_payments else self.account_table
        self._fill(target,view.headings,view.rows)
        self.next_page.setEnabled(view.next_available)
        self.status.setText(view.notice+" Строк в этой странице: "+str(len(view.rows))+".")

    def _search(self):
        needle = self.search.text().strip()
        # The existing reader decides whether the exact .invalid email is valid.
        self._request("accounts",email=needle or None)

    def _change_tab(self,index):
        if not self._busy and not self._closed:
            self._request("payments" if index==1 else "accounts")

    def _request(self,action,email=None):
        if self._closed or self._busy:
            return
        self._busy = True
        try:
            self.session.request(action,email=email)
        except Exception:
            self._clear_display()
            self.status.setText("Не удалось отобразить проверочные данные. Они скрыты.")
        finally:
            self._busy = False

    def _close_session(self):
        if self._closed:
            return
        self._closed = True
        self.session.close()
        for control in (self.search,self.find,self.all_accounts,self.payment_refresh,
                        self.next_page,self.close_session):
            control.setEnabled(False)

    def closeEvent(self,event):
        self._close_session()
        super().closeEvent(event)
