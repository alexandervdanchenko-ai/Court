"""Explicit personal-edition, session-local read-only phone connector.

Owner chooses source and scope each session. No account/relay, automatic
start, persistent trust, background service or live database default.
"""
from __future__ import annotations
from contextlib import contextmanager
from datetime import datetime
import secrets
import time
from pathlib import Path

from PySide6.QtCore import Qt,QTimer
from PySide6.QtGui import QImage,QPixmap,QColor
from PySide6.QtWidgets import (QApplication,QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,
    QFileDialog,QComboBox,QCheckBox,QTableWidget,QTableWidgetItem,QAbstractItemView,
    QMessageBox,QDialog)
from .stable_lan_snapshot import StableSnapshotSource,SnapshotError,private_ipv4_addresses
from .personal_lan import PersonalLanServer,LanError

class Sidecar(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CourtMonitor — локальная связь с телефоном")
        self.resize(760,470)
        self._closing=False
        self.source=None
        self.server=None
        self.allowed=False
        self.expires=0
        self.deadline=0
        self.binding=""
        lay=QVBoxLayout(self)
        hint=QLabel("Отдельное окно. Рабочая программа и её настройки не меняются. "
                    "Только выбранный реестр и ближайшие заседания по домашней/офисной Wi-Fi сети, "
                    "без облака, документов и паролей. Публичные ссылки и открытые сведения о сторонах — только по отдельному выбору. Закрытие окна прекращает доступ.")
        hint.setWordWrap(True);lay.addWidget(hint)
        row=QHBoxLayout()
        self.backup=QCheckBox("Завершённая резервная копия (не живая база)")
        self.pick=QPushButton("Выбрать локальную базу…")
        self.pick.clicked.connect(self.choose)
        self.backup.toggled.connect(lambda _:self.clear_source())
        row.addWidget(self.pick);row.addWidget(self.backup);lay.addLayout(row)
        self.source_label=QLabel("Источник не выбран.")
        self.source_label.setWordWrap(True);lay.addWidget(self.source_label)
        self.all_cases=QCheckBox("Все дела, включая добавленные позже")
        self.all_cases.setChecked(False)
        lay.addWidget(self.all_cases)
        self.public_links=QCheckBox("Передать публичные ссылки/УИД для автономной проверки на Android")
        self.public_links.setChecked(False)
        self.public_links.setToolTip("Выключено по умолчанию. Передаются только проверяемые адреса открытых карточек дел, без личных кабинетов и ФИО. На телефоне проверка включается отдельно вручную.")
        lay.addWidget(self.public_links)
        self.public_details=QCheckBox("Передать открытые сведения о заседаниях и сторонах на доверенный телефон")
        self.public_details.setChecked(False)
        self.public_details.setToolTip("Только подтверждённые сведения публичной карточки суда. Не передаются личные заметки, контакты, документы, учётные данные. Проверка телефоном включается отдельно.")
        lay.addWidget(self.public_details)
        self.table=QTableWidget(0,4)
        self.table.setHorizontalHeaderLabels(["Номер дела","Суд","Инстанция","Ближайшее заседание"])
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        lay.addWidget(self.table)
        self.all_cases.toggled.connect(lambda on:self.table.setEnabled(not on and self.server is None))
        r=QHBoxLayout();r.addWidget(QLabel("Частный IPv4 компьютера:"))
        self.address=QComboBox()
        self.address.addItems(private_ipv4_addresses())
        self.refresh_addr=QPushButton("Обновить адреса")
        self.refresh_addr.clicked.connect(self.reload_addresses)
        r.addWidget(self.address,1);r.addWidget(self.refresh_addr);lay.addLayout(r)
        r=QHBoxLayout()
        self.pair=QPushButton("Показать QR и подключить телефон")
        self.pair.clicked.connect(self.start_pair)
        self.revoke=QPushButton("Отключить и отозвать доступ")
        self.revoke.clicked.connect(self.stop)
        self.refresh=QPushButton("Проверить состояние")
        self.refresh.clicked.connect(self.update_status)
        for b in (self.pair,self.revoke,self.refresh):r.addWidget(b)
        lay.addLayout(r)
        self.status=QLabel("Локальная связь отключена.")
        self.status.setWordWrap(True);lay.addWidget(self.status)
        self.timer=QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.stop)
        self.update_status()

    def reload_addresses(self):
        if self.server is not None:return
        self.address.clear();self.address.addItems(private_ipv4_addresses());self.update_status()

    def clear_source(self):
        if self.server is not None:return
        self.source=None;self.table.setRowCount(0);self.source_label.setText("Источник не выбран.")
        self.all_cases.setChecked(False);self.public_links.setChecked(False);self.public_details.setChecked(False);self.update_status()

    def choose(self):
        if self.server is not None:return
        path,_=QFileDialog.getOpenFileName(self,"Выберите рабочую локальную SQLite базу или завершённую резервную копию",str(Path.home()),"SQLite (*.db *.sqlite *.sqlite3);;Все файлы (*)")
        if not path:return
        self.clear_source()
        if QMessageBox.question(self,"Чтение локального реестра",
                "Прочитать только номер дела, суд, инстанцию и ближайшее заседание из указанного файла? "
                "Рабочую базу не изменяем, в режиме WAL используется штатное чтение с общей памятью SQLite. "
                "При риске неполного журнала потребуется готовая резервная копия.")!=QMessageBox.Yes:return
        try:
            source=StableSnapshotSource(path,backup=self.backup.isChecked())
            choices=source.review()
        except Exception:
            QMessageBox.warning(self,"Источник недоступен","Не удалось безопасно прочитать выбранный реестр. "
                "Проверьте локальный файл, активную программу либо выберите завершённую резервную копию.")
            return
        self.source=source
        self.table.setRowCount(len(choices))
        for i,c in enumerate(choices):
            for j,value in enumerate((c.number,c.court_name,c.instance,c.next_hearing)):
                item=QTableWidgetItem(value)
                if j==0:item.setData(Qt.UserRole,c.id)
                self.table.setItem(i,j,item)
        self.table.clearSelection()
        self.source_label.setText(("Завершённая копия от "+datetime.fromtimestamp(source.backup_stamp[0]/1e9).strftime("%d.%m.%Y %H:%M")+" (изменения после её создания не видны). " if source.backup else "Рабочий реестр, только чтение. ")+f"Дел: {len(choices)}. Выберите строки или отметьте «Все дела».")
        self.update_status()

    @contextmanager
    def guard(self):
        # Ephemeral sidecar consent, NOT commercial subscription or issuer token.
        if not self.allowed or time.monotonic()>=self.deadline or time.time()>=self.expires:
            raise LanError("Локальное разрешение недействительно.")
        yield self.binding,self.expires,self.expires

    def start_pair(self):
        if self.source is None:return
        if self.server is None:
            all_cases=self.all_cases.isChecked()
            include_details=self.public_details.isChecked()
            include_public=self.public_links.isChecked() or include_details
            selected=tuple(sorted({int(self.table.item(i.row(),0).data(Qt.UserRole))
                       for i in self.table.selectionModel().selectedRows()}))
            if not all_cases and not selected:
                QMessageBox.information(self,"Выберите дела","Отметьте отдельные строки или явно включите все дела.")
                return
            host=self.address.currentText()
            if host not in private_ipv4_addresses():
                QMessageBox.warning(self,"Wi-Fi","Частный IPv4 не найден. Подключите ПК и телефон к своей частной сети.")
                return
            if QMessageBox.question(self,"Разрешить доступ своему телефону?",
                ("Все дела, включая будущие." if all_cases else f"Выбрано дел: {len(selected)}.")+
                (" Дополнительно передаются разрешённые публичные ссылки и УИД для автономного мониторинга; на телефоне он останется отключён, пока вы сами его не включите." if include_public else " Передаются только четыре поля реестра.")+
                (" Включены открытые сведения о типе, зале заседания и процессуальных сторонах; непроверенные поля не передаются." if include_details else "")+
                " Доступ до двух часов, только через локальную сеть; "
                "QR покажите своему телефону. Сторонние устройства, Интернет и автоматическое продление не используются.")!=QMessageBox.Yes:
                return
            try:
                self.source.authorize(all_cases=all_cases,ids=() if all_cases else selected,include_public=include_public,include_details=include_details)
                self.allowed=True
                self.deadline=time.monotonic()+7200
                self.expires=int(time.time())+7200
                self.binding=secrets.token_hex(16)
                self.server=PersonalLanServer(self.source.path,self.guard,host=host,port=0,
                                             snapshot_provider=self.source.snapshot,allow_public_details=include_details)
                self.server.start()
                self.timer.start(7200000)
            except Exception:
                self.stop()
                QMessageBox.warning(self,"Wi-Fi","Локальный защищённый сервер не запустился. "
                    "Проверьте частный IPv4 и настройки брандмауэра. Правила автоматически не изменяются.")
                return
        else:
            if QMessageBox.question(self,"Новый QR","Показать новый одноразовый QR для другого своего устройства?")!=QMessageBox.Yes:
                return
        try:
            pairing=self.server.issue_qr()
            self.show_qr(pairing)
        except Exception:
            QMessageBox.warning(self,"Wi-Fi","Не удалось выпустить одноразовый код.")
        self.update_status()

    def show_qr(self,pairing):
        import qrcode
        # Credentials never in text labels, clipboard, logs or files; user is warned not to capture the QR.
        q=qrcode.QRCode(border=4,error_correction=qrcode.constants.ERROR_CORRECT_M)
        q.add_data(pairing.code);q.make(fit=True)
        matrix=q.get_matrix();n=len(matrix);scale=max(4,360//n)
        image=QImage(n*scale,n*scale,QImage.Format_RGB32);image.fill(QColor("white"))
        black=QColor("black")
        for y,row in enumerate(matrix):
            for x,value in enumerate(row):
                if value:
                    for yy in range(scale):
                        for xx in range(scale):image.setPixelColor(x*scale+xx,y*scale+yy,black)
        dialog=QDialog(self);dialog.setWindowTitle("Локальный QR (одноразовый, до 2 минут)")
        lay=QVBoxLayout(dialog)
        hint=QLabel("Откройте QR-сканер CourtMonitor на своём телефоне. Не пересылайте код. "
                    "Телефон и компьютер должны быть в одной частной сети Wi-Fi.")
        hint.setWordWrap(True);lay.addWidget(hint)
        pic=QLabel();pic.setPixmap(QPixmap.fromImage(image));pic.setAlignment(Qt.AlignCenter)
        pic.setAccessibleName("Одноразовый защищённый QR");lay.addWidget(pic)
        button=QPushButton("Закрыть");button.clicked.connect(dialog.accept);lay.addWidget(button)
        expiry=QTimer(dialog);expiry.setSingleShot(True);expiry.timeout.connect(dialog.reject)
        expiry.start(max(1,min(120000,int((pairing.expires_at-time.time())*1000))))
        try:dialog.exec()
        finally:
            expiry.stop();pic.clear();image.fill(QColor("white"));dialog.deleteLater()

    def update_status(self):
        active=self.server is not None
        for widget in (self.backup,self.pick,self.all_cases,self.public_links,self.public_details,self.address,self.refresh_addr):
            widget.setEnabled(not active)
        self.table.setEnabled(not active and not self.all_cases.isChecked())
        self.pair.setEnabled(self.source is not None and (active or self.address.count()>0))
        self.revoke.setEnabled(active)
        if active:
            s=self.server.status()
            self.status.setText(f"Локальный доступ: {'работает' if s.get('running') else 'не подтверждён'}; "
                                f"подключено устройств: {s.get('devices',0)}. "
                                "Это разрешение Wi-Fi, не коммерческая подписка.")
        else:self.status.setText("Локальная связь отключена. Никаких внешних серверов.")

    def stop(self):
        self.allowed=False;self.binding="";self.expires=0;self.deadline=0
        self.timer.stop()
        server=self.server
        if server is not None:
            try:server.stop()
            except Exception:
                # Credentials already invalidated by guard. Do not start a second listener.
                QMessageBox.warning(self,"Wi-Fi","Доступ отозван, но завершение сервера не подтверждено. Закройте окно.")
                self.update_status();return
            self.server=None
        self.update_status()

    def closeEvent(self,event):
        self._closing=True
        self.stop()
        event.accept()

# One modeless window per process. Keeping a module reference lets the owner
# close Settings and continue work; Qt owns cleanup on window/app exit.
_window=None

def open_window():
    global _window
    app=QApplication.instance()
    if app is None:
        raise RuntimeError("Qt application unavailable")
    if _window is not None:
        if not _window._closing:
            _window.showNormal()
            _window.raise_()
            _window.activateWindow()
        return _window
    window=Sidecar()
    window.setAttribute(Qt.WA_DeleteOnClose)
    _window=window

    def cleared(*_):
        global _window
        if _window is window:
            _window=None

    window.destroyed.connect(cleared)
    app.aboutToQuit.connect(window.stop)
    try:
        window.show()
    except Exception:
        window.close()
        raise
    return window
