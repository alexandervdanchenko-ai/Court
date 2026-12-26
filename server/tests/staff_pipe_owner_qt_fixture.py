"""Synthetic-only local owner dialog for the fixed four-record fixture.

No SSH subprocess, logging, clipboard, browser, file or production admission.
The actual owner must use a reviewed private unrecorded console/GUI later.
"""
from urllib.parse import quote
import qrcode
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage,QPixmap,QPainter,QColor
from PySide6.QtWidgets import QDialog,QVBoxLayout,QLabel,QLineEdit,QPushButton,QCheckBox
from staff_pipe_prototype import Peer,Denied

def qr_image(seed,email):
    # The synthetic QR stays only in memory. Never print/save the URI.
    uri="otpauth://totp/"+quote("CourtMonitor:"+email,safe="")+"?secret="+seed+"&issuer=CourtMonitor"
    code=qrcode.QRCode(border=4,error_correction=qrcode.constants.ERROR_CORRECT_M)
    code.add_data(uri);code.make(fit=True);matrix=code.get_matrix()
    scale=5;n=len(matrix);img=QImage(n*scale,n*scale,QImage.Format_RGB32);img.fill(Qt.white)
    painter=QPainter(img)
    try:
        for y,row in enumerate(matrix):
            for x,black in enumerate(row):
                if black:painter.fillRect(x*scale,y*scale,scale,scale,QColor("black"))
    finally:painter.end()
    return QPixmap.fromImage(img)

class OwnerFixtureDialog(QDialog):
    def __init__(self,peer,exchange,clock,*,synthetic):
        if synthetic is not True or type(peer) is not Peer or peer.role!="client":raise Denied("fixture")
        super().__init__();self.peer=peer;self.exchange=exchange;self.clock=clock;self.stage="credentials"
        lay=QVBoxLayout(self)
        self.private=QCheckBox("Private, unrecorded owner session")
        self.email=QLineEdit();self.password=self.secret();self.repeat=self.secret();self.otp=self.secret()
        self.qr=QLabel();self.status=QLabel("Synthetic prototype")
        self.send=QPushButton("Prepare authenticator");self.confirm=QPushButton("Confirm code")
        self.otp.setEnabled(False);self.confirm.setEnabled(False)
        for w in (self.private,self.email,self.password,self.repeat,self.send,self.qr,self.otp,self.confirm,self.status):lay.addWidget(w)
        self.send.clicked.connect(self.submit);self.confirm.clicked.connect(self.finish)
        self.private.toggled.connect(lambda checked:self.abort() if not checked and self.stage=="otp" else None)
    @staticmethod
    def secret():
        w=QLineEdit();w.setEchoMode(QLineEdit.Password);w.setContextMenuPolicy(Qt.NoContextMenu)
        w.setInputMethodHints(Qt.ImhSensitiveData|Qt.ImhHiddenText|Qt.ImhNoPredictiveText)
        return w
    def clear(self):
        for w in (self.password,self.repeat,self.otp):w.clear()
        self.qr.clear()
    def abort(self):
        self.clear();self.stage="closed";self.peer.closed=True
        self.send.setEnabled(False);self.confirm.setEnabled(False);self.otp.setEnabled(False)
        self.status.setText("Stopped; no automatic retry")
    def submit(self):
        if self.stage!="credentials" or not self.private.isChecked():return
        pw=self.password.text();repeat=self.repeat.text();self.password.clear();self.repeat.clear()
        if pw!=repeat:self.abort();return
        try:
            frame=self.peer.seal({"email":self.email.text(),"password":pw},self.clock())
            del pw,repeat
            result=self.peer.receive(self.exchange(frame),self.clock())
            self.qr.setPixmap(qr_image(result["seed"],self.email.text()))
            self.stage="otp";self.send.setEnabled(False);self.email.setEnabled(False)
            self.otp.setEnabled(True);self.confirm.setEnabled(True)
            self.status.setText("Scan the private QR with your authenticator")
        except Exception:self.abort()
    def finish(self):
        if self.stage!="otp" or not self.private.isChecked():self.abort();return
        text=self.otp.text();self.otp.clear();self.qr.clear()
        try:
            frame=self.peer.seal({"otp":text},self.clock());del text
            result=self.peer.receive(self.exchange(frame),self.clock())
            self.stage="closed";self.confirm.setEnabled(False);self.otp.setEnabled(False)
            self.status.setText("Fixture ready" if result["state"]=="ready" else "Stopped; no automatic retry")
        except Exception:self.abort()
    def reject(self):
        self.abort();super().reject()
    def closeEvent(self,event):
        self.abort();super().closeEvent(event)
