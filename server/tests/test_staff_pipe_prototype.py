"""Synthetic no-PTY fixture proof. No server, SSH process, DB or real MFA."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from dataclasses import replace
import pytest
from PySide6.QtWidgets import QApplication,QLineEdit
from PySide6.QtCore import Qt
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from staff_pipe_prototype import (SyntheticManager,SyntheticOuterAdmission,SyntheticOwnerSink,SyntheticFixedWrapper,
                                  Peer,Denied,public,SignedFixtureTicket,canon)
from staff_pipe_owner_qt_fixture import OwnerFixtureDialog

NOW=1800000000
EMAIL="fixture@example.invalid"
PW="synthetic-only-password"
OUTER=SyntheticOuterAdmission(True,True,True)

def pair():
    manager=SyntheticManager(synthetic=True)
    client,server=X25519PrivateKey.generate(),X25519PrivateKey.generate()
    ticket=manager.issue(public(client),public(server),NOW,outer=OUTER)
    sink=SyntheticOwnerSink()
    wrapper=SyntheticFixedWrapper(manager,ticket,public(client),server,NOW,sink,synthetic=True)
    local=Peer("client",client,public(server),ticket,manager.verify_key,NOW,synthetic=True)
    return manager,ticket,client,server,sink,wrapper,local

def test_manager_ticket_one_use_exact_keys_and_outer_gate():
    manager,ticket,client,server,sink,wrapper,local=pair()
    with pytest.raises(Denied):manager.consume(ticket,public(client),public(server),NOW)
    with pytest.raises(Denied):manager.issue(public(client),public(server),NOW,outer=replace(OUTER,private_owner_present=False))
    with pytest.raises(Denied):Peer("client",X25519PrivateKey.generate(),public(server),ticket,manager.verify_key,NOW,synthetic=True)
    with pytest.raises(Denied):Peer("client",client,public(server),SignedFixtureTicket(ticket.body,ticket.signature[:-1]+bytes([ticket.signature[-1]^1])),manager.verify_key,NOW,synthetic=True)
    with pytest.raises(Denied):Peer("client",client,public(server),ticket,manager.verify_key,NOW+300,synthetic=True)
    with pytest.raises(Denied):SyntheticManager(synthetic=False)

def test_signed_wrong_context_refused():
    import json
    manager,ticket,client,server,*_=pair()
    for change in ({"staff_off":False},{"release":"other"},{"database":"/other"},{"issuer_pin":"wrong"},{"mode":"production"}):
        body=canon({**json.loads(ticket.body),**change})
        forged=SignedFixtureTicket(body,manager._key.sign(body))
        with pytest.raises(Denied):Peer("client",client,public(server),forged,manager.verify_key,NOW,synthetic=True)

def test_independent_peer_frames_tamper_replay_and_unknown_operation():
    *_,sink,server,client=pair()
    frame=client.seal({"email":EMAIL,"password":PW},NOW)
    assert PW.encode() not in frame
    with pytest.raises(Denied):server.handle(frame[:-1]+bytes([frame[-1]^1]),NOW)
    assert not sink.ready
    *_,sink,server,client=pair()
    frame=client.seal({"email":EMAIL,"password":PW},NOW)
    server.handle(frame,NOW)
    with pytest.raises(Denied):server.handle(frame,NOW)
    assert not sink.ready
    *_,sink,server,client=pair()
    with pytest.raises(Denied):client.seal({"email":EMAIL,"password":PW,"command":"other"},NOW)

@pytest.fixture
def ui():
    app=QApplication.instance() or QApplication([])
    *_,sink,server,client=pair()
    frames=[]
    def exchange(f):
        frames.append(f);result=server.handle(f,NOW);frames.append(result);return result
    dialog=OwnerFixtureDialog(client,exchange,lambda:NOW,synthetic=True)
    yield app,dialog,sink,server,frames
    dialog.close()

def prepare(ui):
    app,d,sink,server,frames=ui
    d.private.setChecked(True);d.email.setText(EMAIL);d.password.setText(PW);d.repeat.setText(PW)
    d.send.click();app.processEvents()

def test_owner_gui_hidden_input_private_choice_and_qr_memory(ui):
    app,d,sink,server,frames=ui
    for field in (d.password,d.repeat,d.otp):
        assert field.echoMode()==QLineEdit.Password and field.contextMenuPolicy()==Qt.NoContextMenu
    d.email.setText(EMAIL);d.password.setText(PW);d.repeat.setText(PW);d.send.click()
    assert frames==[] and not sink.ready
    prepare(ui)
    assert d.stage=="otp" and not d.password.text() and not d.repeat.text()
    assert d.qr.pixmap() is not None and not d.qr.pixmap().isNull() and not d.qr.text()
    assert all(PW.encode() not in frame for frame in frames)
    d.otp.setText(server.fixture_code(NOW));d.confirm.click();app.processEvents()
    assert sink.ready and not d.otp.text() and d.qr.pixmap().isNull() and len(frames)==4

def test_wrong_code_and_revoked_private_choice_fail_closed(ui):
    app,d,sink,server,frames=ui
    prepare(ui)
    expected=server.fixture_code(NOW)
    d.otp.setText("000000" if expected!="000000" else "111111");d.confirm.click()
    assert not sink.ready and d.stage=="closed" and d.qr.pixmap().isNull()

def test_cancel_private_choice_clears_qr_and_secrets(ui):
    app,d,sink,server,frames=ui
    prepare(ui);d.private.setChecked(False)
    assert d.stage=="closed" and d.qr.pixmap().isNull() and not d.otp.text() and not sink.ready
