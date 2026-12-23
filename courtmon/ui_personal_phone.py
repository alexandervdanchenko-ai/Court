"""Experimental native personal phone pairing. No legacy channels or payments."""
from datetime import datetime, timezone, timedelta
import uuid

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtGui import QImage, QPixmap, QColor
from PySide6.QtWidgets import QGroupBox, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QMessageBox, QDialog

from . import personal_mobile as P
from .pilot_integrations import active as pilot_active, notice as pilot_notice, inform as pilot_inform


class PersonalPhonePanel(QGroupBox):
    def __init__(self,db,service,parent=None):
        super().__init__("Личный телефон (iPhone / Android)",parent)
        self.db=db
        self.service=service
        self.pending=""
        self.pending_action=""
        layout=QVBoxLayout(self)
        self.label=QLabel()
        self.label.setWordWrap(True)
        layout.addWidget(self.label)
        row=QHBoxLayout()
        self.pair_button=QPushButton("Подключить телефон")
        self.publish_button=QPushButton("Обновить снимок")
        self.revoke_button=QPushButton("Отозвать доступ")
        for button,action in ((self.pair_button,"pair"),(self.publish_button,"publish"),(self.revoke_button,"revoke")):
            button.clicked.connect(lambda _checked=False,a=action:self._start(a))
            row.addWidget(button)
        layout.addLayout(row)
        if P.experiment_enabled():
            service.personal_mobile_result.connect(self._result)
        self.refresh()

    def refresh(self):
        if pilot_active():
            self.label.setText(pilot_notice("Личный телефон")+" Нажмите кнопку для просмотра сценария без QR и передачи сведений.")
            for button in (self.pair_button,self.publish_button,self.revoke_button):
                button.setVisible(True); button.setEnabled(True)
            return
        enabled=P.experiment_enabled()
        state=P.status(self.db) if enabled else {"configured":False}
        configured=bool(state.get("configured"))
        busy=bool(self.pending)
        for button in (self.pair_button,self.publish_button,self.revoke_button):
            button.setVisible(enabled)
        self.pair_button.setEnabled(enabled and not busy)
        self.publish_button.setEnabled(enabled and configured and not state.get("needs_repair") and not busy and not getattr(self.service,"_personal_mobile_suppressed",False))
        self.revoke_button.setEnabled(enabled and not busy)
        if not enabled:
            msg="Нативное личное подключение пока недоступно в этой сборке. Календарь на телефоне настраивается отдельно."
        elif busy:
            msg="Запрос выполняется. Не создавайте второй код."
        elif state.get("needs_repair"):
            msg="Локальное подключение требует повторной проверки или отзыва."
        elif configured:
            msg="Локальный код подключения сохранён. Это не подтверждение связи с телефоном."
            expires=state.get("expires_at",0)
            if isinstance(expires,int) and 0<expires<4_102_444_800:
                msg+=" Разрешение до "+datetime.fromtimestamp(expires,timezone(timedelta(hours=3))).strftime("%d.%m.%Y %H:%M МСК")+"."
        else:
            msg="Телефон не подключён. Только просмотр номера дела, суда, инстанции и ближайшего заседания."
        self.label.setText(msg)

    def _start(self,action):
        if pilot_active():
            pilot_inform(self, {"pair":"Подключение телефона (код не создан)","publish":"Обновление снимка","revoke":"Отзыв разрешения"}.get(action,"Личный телефон"))
            return
        if self.pending or not P.experiment_enabled():
            return
        if action=="pair":
            if QMessageBox.question(self,"Личный телефон",
                "Передать на сервер зашифрованный снимок: номера дел, суды, инстанции и ближайшие заседания? "
                "Документы, заметки и пароли не отправляются. Предыдущий телефон потеряет доступ. "
                "Покажите новый QR только своему устройству.")!=QMessageBox.Yes:
                return
        elif action=="revoke":
            if QMessageBox.question(self,"Отозвать доступ",
                "Остановить локальную отправку и отозвать разрешение телефона? Уже сохранённые вами копии не удаляются.")!=QMessageBox.Yes:
                return
        request=uuid.uuid4().hex
        self.pending=request
        self.pending_action=action
        if not self.service.personal_mobile_action(action,request,consent=action=="pair"):
            self.pending=""
            self.pending_action=""
            QMessageBox.information(self,"Личный телефон","Запрос не принят или другая операция ещё выполняется.")
        self.refresh()

    @Slot(str,object,str)
    def _result(self,request,result,error):
        if request!=self.pending:
            return
        action=self.pending_action
        self.pending=""
        self.pending_action=""
        self.refresh()
        if error:
            QMessageBox.warning(self,"Личный телефон",error)
        elif action=="pair" and isinstance(result,P.Pairing):
            now_state=P.status(self.db)
            if now_state.get("configured") and not now_state.get("needs_repair"):
                self._show_qr(result)
            else:
                QMessageBox.warning(self,"Личный телефон","Сеанс изменился; код не показан.")
        elif action=="revoke":
            QMessageBox.information(self,"Личный телефон","Сервер подтвердил отзыв доступа.")
        elif action=="publish":
            QMessageBox.information(self,"Личный телефон","Обновление снимка подтверждено.")

    def _show_qr(self,pairing):
        # The QR contains credentials. Never write it to the filesystem, clipboard,
        # settings, diagnostic reports or accessible label text.
        import qrcode
        q=qrcode.QRCode(border=4,error_correction=qrcode.constants.ERROR_CORRECT_M)
        q.add_data(pairing.code)
        q.make(fit=True)
        matrix=q.get_matrix()
        n=len(matrix)
        scale=max(4,360//n)
        image=QImage(n*scale,n*scale,QImage.Format_RGB32)
        image.fill(QColor("white"))
        black=QColor("black")
        for y,row in enumerate(matrix):
            for x,value in enumerate(row):
                if value:
                    for yy in range(scale):
                        for xx in range(scale):
                            image.setPixelColor(x*scale+xx,y*scale+yy,black)
        dialog=QDialog(self)
        dialog.setWindowTitle("Подключение личного телефона")
        layout=QVBoxLayout(dialog)
        hint=QLabel("Сканируйте код в коммерческом приложении. Не фотографируйте и не пересылайте его. "
                     "Разрешение действует до 30 дней, доступ можно отозвать на ПК. Окно закроется через две минуты.")
        hint.setWordWrap(True)
        pic=QLabel()
        pic.setPixmap(QPixmap.fromImage(image))
        pic.setAlignment(Qt.AlignCenter)
        pic.setAccessibleName("Код сопряжения личного телефона")
        layout.addWidget(hint)
        layout.addWidget(pic)
        close=QPushButton("Закрыть")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        timer=QTimer(dialog)
        timer.setSingleShot(True)
        timer.timeout.connect(dialog.reject)
        timer.start(120000)
        try:
            dialog.exec()
        finally:
            timer.stop()
            pic.clear()
            image.fill(QColor("white"))
            dialog.deleteLater()
