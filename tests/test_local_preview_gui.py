"""Fresh offscreen Windows process, real synthetic TLS/DPAPI lease, no user UI.

Run this file alone with QT_QPA_PLATFORM=offscreen. No installed app or actual
profile/credential import. Source preview only; not native egress acceptance.
"""
import os
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"server"))


@pytest.mark.skipif(os.name!="nt",reason="actual Windows DPAPI synthetic-session test")
def test_offscreen_preview_real_lease_and_readonly_main(tmp_path, monkeypatch):
    # All user-specific paths redirected BEFORE importing application UI.
    if os.environ.get("QT_QPA_PLATFORM")!="offscreen":
        pytest.fail("Run only in a fresh offscreen test process.")
    local=tmp_path/"local"
    profile=tmp_path/"synthetic-profile"
    for folder in (local,profile,tmp_path/"roaming",tmp_path/"documents",tmp_path/"temp",tmp_path/"user"):
        folder.mkdir()
    for key,value in {
        "LOCALAPPDATA":local,"APPDATA":tmp_path/"roaming","USERPROFILE":tmp_path/"user",
        "HOME":tmp_path/"user","TEMP":tmp_path/"temp","TMP":tmp_path/"temp",
        "COURTMON_LOCAL_PREVIEW_HOME":profile,
    }.items():
        monkeypatch.setenv(key,str(value))
    import tempfile
    monkeypatch.setattr(tempfile,"tempdir",str(tmp_path/"temp"))
    for key in ("COURTMON_HOME","COURTMON_COMMERCIAL_HOME","COURTMON_LOCAL_PREVIEW_INDEX_DATA",
                "COURTMON_LOCAL_PREVIEW_INDEX_INSTALL"):
        monkeypatch.delenv(key,raising=False)

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from werkzeug.serving import make_server
    from admincenter import keys
    from courtmon import build_config as cfg, license as lic, paths, secretstore
    from tools.packaging import local_preview_issuer as issuer, local_preview_ui as ui
    monkeypatch.setattr(paths,"documents_dir",lambda:tmp_path/"documents")
    key=Ed25519PrivateKey.generate()
    pub=key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo)
    monkeypatch.setattr(keys,"load_private",lambda:key)
    tls,ca=issuer.create_tls()
    password="synthetic-offscreen-preview-only"
    server_app=issuer.account_app(tmp_path/"synthetic-issuer.db",password)
    server=make_server(issuer.HOST,0,issuer.desktop_only(server_app),threaded=False,ssl_context=tls)
    port=server.server_port
    url=f"https://127.0.0.1:{port}"
    monkeypatch.setattr(issuer,"PORT",port)
    monkeypatch.setattr(ui,"PORT",port)
    for name,value in {
        "PREVIEW_SERVER":url,"LOCAL_PREVIEW_BUILD":True,"LOCAL_PREVIEW_CA_PEM":ca,
        "COMMERCIAL_BUILD":True,"DEFAULT_SERVER":url,"UPDATE_PUBLIC_KEY_PEM":b"",
        "UPDATE_MANIFEST_URL":"","PERSONAL_MOBILE_EXPERIMENT":False,
    }.items():
        monkeypatch.setattr(cfg,name,value)
    for name,value in {"COMMERCIAL_BUILD":True,"DEFAULT_SERVER":url,"SERVER_PUBLIC_KEY_PEM":pub}.items():
        monkeypatch.setattr(lic,name,value)
    worker=threading.Thread(target=server.serve_forever)
    worker.start()

    app=db=window=dlg=None
    problems=[]
    try:
        # Preserve the test runner's guard/launch functions for teardown. This
        # test is intentionally a separate pytest process, never an app launch.
        import socket,subprocess,webbrowser
        from PySide6.QtCore import QProcess,QTimer,Qt
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtWidgets import QApplication,QMessageBox,QAbstractItemView,QDialogButtonBox
        for obj,names in (
            (socket.socket,("connect","connect_ex","sendto","bind")),
            (socket,("getaddrinfo","gethostbyname","gethostbyname_ex")),
            (subprocess,("Popen",)),
            (webbrowser,("open","open_new","open_new_tab")),
            (os,("startfile",)),
            (QDesktopServices,("openUrl",)),
            (QProcess,("start","startDetached","execute")),
        ):
            for attr in names:
                if hasattr(obj,attr):
                    monkeypatch.setattr(obj,attr,getattr(obj,attr))
        ui.install_python_guard()
        from courtmon import browser,cdp,ego
        monkeypatch.setattr(browser,"find",lambda *_a,**_k:None)
        monkeypatch.setattr(cdp.ChromeWindow,"launch",ui._deny)
        monkeypatch.setattr(ego.Ego,"launch",ui._deny)
        monkeypatch.setattr(ego,"available",lambda:False)
        monkeypatch.setattr(ego,"exe_path",lambda:None)
        ui._service_preview()
        monkeypatch.setattr(sys,"excepthook",lambda typ,exc,tb:problems.append(typ.__name__))
        def message(*_a,**_k):
            problems.append("unexpected modal message")
            return QMessageBox.No
        real_question=QMessageBox.question
        for method in ("warning","critical","information","question"):
            monkeypatch.setattr(QMessageBox,method,staticmethod(message))

        from courtmon.db import Database
        from courtmon import theme
        from courtmon.ui_license import LockDialog
        from courtmon.ui_main import MainWindow
        from courtmon.personal_settings_import import DISABLED
        app=QApplication.instance() or QApplication([])
        assert app.platformName()=="offscreen"
        app.setApplicationName("CourtMonitor Synthetic Offscreen Test")
        app.setQuitOnLastWindowClosed(False)
        db=Database(profile/"court_monitor.db")
        for setting,value in DISABLED.items():
            db.set_setting(setting,value)
        db.set_setting("close_to_tray","0")
        db.set_setting("claude_desktop","0")
        db.set_setting("theme","burgundy")
        db.save_case({"category":"Гражданское дело (ГПК РФ)","number":"SYNTHETIC-ONLY-01",
                      "monitored":0,"client":"Synthetic test"})
        theme.apply(app,"burgundy")
        assert lic.hard_locked(db)
        dlg=LockDialog(db)
        dlg.show()
        app.processEvents()
        labels="\n".join(label.text() for label in dlg.findChildren(type(dlg.form.result)))
        assert "SYNTHETIC-ONLY-01" not in labels
        dlg.form.email.setText(issuer.EMAIL)
        dlg.form.key.setText(password)
        dlg.form.activate()  # actual TLS login, actual DPAPI, actual signed lease
        assert dlg.result()==dlg.DialogCode.Accepted and not lic.hard_locked(db)
        assert not dlg.form.key.text()
        raw=db.conn.execute("SELECT value FROM settings WHERE key=?", (lic.SETTING_ACCOUNT_TOKEN,)).fetchone()[0]
        installed_token=lic._secure_account_token(db)
        assert installed_token and raw.startswith(secretstore.PREFIX) and installed_token not in raw
        del installed_token
        dlg.close()
        monkeypatch.setattr(MainWindow,"_start_unpack_watch",lambda *_a:None)
        window=MainWindow(db)
        window.setWindowTitle("CourtMonitor — synthetic offscreen")
        window.show_normal()
        app.processEvents()
        readonly=ui._readonly_ui(app,window)
        names={window.tabs.tabText(i) for i in range(window.tabs.count())}
        assert {"Дела","Сроки","Календарь","Настройки"} <= names
        for i in range(window.tabs.count()):
            window.tabs.setCurrentIndex(i)
            app.processEvents()
            app.processEvents()
        assert lic.ui_allowed(db) and window.isVisible()
        views=window.findChildren(QAbstractItemView)
        assert views and all(v.editTriggers()==QAbstractItemView.NoEditTriggers for v in views if v.isVisible())
        # Local calendar allowlist: exercise actual controls, modal editor,
        # owner-scoped SQLite persistence and delete confirmation.
        from PySide6.QtTest import QTest
        from courtmon.ui_internal_calendar import PersonalEventDialog, ROLE
        import sqlite3
        cal_index=next(i for i in range(window.tabs.count()) if window.tabs.tabText(i)=="Календарь")
        window.tabs.setCurrentIndex(cal_index)
        app.processEvents();app.processEvents()
        controller=window._lazy_built("calendar")
        view=controller.view
        assert view is not None
        readonly.refresh()
        assert all(w.isEnabled() for w in (view.new,view.mode,view.filter,view.jump,view.prev,view.next,view.now))
        assert not any(w.isEnabled() for w in (controller._backup,controller._restore,controller._update,view.case))
        QTest.mouseClick(view.next,Qt.MouseButton.LeftButton)
        QTest.mouseClick(view.now,Qt.MouseButton.LeftButton)
        view.mode.setCurrentIndex(view.mode.findData("day"))
        view.filter.setCurrentIndex(view.filter.findData("task"))
        app.processEvents()
        assert view.mode.currentData()=="day" and view.grid.columnCount()==1
        assert view.filter.currentData()=="task"

        errors=[]
        def modal_edit(button,title,kind="task"):
            def fill():
                dialog=app.activeModalWidget()
                try:
                    assert isinstance(dialog,PersonalEventDialog)
                    readonly.refresh()
                    assert dialog.title_edit.isEnabled() and not dialog.title_edit.isReadOnly()
                    assert dialog.kind.isEnabled() and dialog.mode.isEnabled()
                    dialog.kind.setCurrentIndex(dialog.kind.findData(kind))
                    dialog.mode.setCurrentIndex(dialog.mode.findData("day"))
                    dialog.title_edit.setText(title)
                    dialog.notes.setPlainText("Synthetic local note")
                    save=dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save)
                    assert save.isEnabled()
                    QTest.mouseClick(save,Qt.MouseButton.LeftButton)
                except BaseException as ex:
                    errors.append(type(ex).__name__)
                    if dialog is not None:dialog.reject()
            QTimer.singleShot(0,fill)
            QTest.mouseClick(button,Qt.MouseButton.LeftButton)
            assert not errors,errors
            app.processEvents()
        modal_edit(view.new,"Synthetic-calendar-task")
        rows=list(view.store.for_projection(view.today,view.today,view.today))
        record=next(r for r in rows if r.draft.title=="Synthetic-calendar-task")
        rid=record.id
        assert record.version==1
        def select_record(record_id):
            view.agenda.setCurrentIndex(0)
            items=view.lists["day"]
            row=next(i for i in range(items.count()) if items.item(i).data(ROLE)=="personal:"+record_id)
            items.setCurrentRow(row)
            app.processEvents()
            readonly.refresh()
        select_record(rid)
        assert view.edit.isEnabled() and view.done.isEnabled() and view.remove.isEnabled()
        assert not view.case.isEnabled()
        modal_edit(view.edit,"Synthetic-calendar-edited")
        assert view.store.get(rid).draft.title=="Synthetic-calendar-edited"
        select_record(rid)
        QTest.mouseClick(view.done,Qt.MouseButton.LeftButton)
        assert view.store.get(rid).draft.status=="completed"
        select_record(rid)
        # Exercise the actual local deletion QMessageBox, not a bypass.
        monkeypatch.setattr(QMessageBox,"question",real_question)
        def confirm_delete():
            dialog=app.activeModalWidget()
            try:
                assert isinstance(dialog,QMessageBox)
                readonly.refresh()
                yes=dialog.button(QMessageBox.StandardButton.Yes)
                assert yes.isEnabled()
                QTest.mouseClick(yes,Qt.MouseButton.LeftButton)
            except BaseException as ex:
                errors.append(type(ex).__name__)
                if dialog is not None:dialog.reject()
        QTimer.singleShot(0,confirm_delete)
        QTest.mouseClick(view.remove,Qt.MouseButton.LeftButton)
        assert not errors,errors
        assert view.store.get(rid) is None
        view.filter.setCurrentIndex(0)
        modal_edit(view.new,"Synthetic-calendar-meeting","meeting")
        rows=list(view.store.for_projection(view.today,view.today,view.today))
        meeting=next(r for r in rows if r.draft.title=="Synthetic-calendar-meeting")
        assert meeting.draft.kind=="meeting"
        # Separate SQLite connection verifies committed records/tombstone.
        conn=sqlite3.connect(view.store.path.as_uri()+"?mode=ro",uri=True)
        try:
            assert conn.execute("SELECT version,deleted,body FROM personal_calendar_v1 WHERE id=?",(rid,)).fetchone()==(4,1,"")
            assert conn.execute("SELECT deleted,kind FROM personal_calendar_v1 WHERE id=?",(meeting.id,)).fetchone()==(0,"meeting")
        finally:conn.close()
        assert not any(w.isEnabled() for w in (controller._backup,controller._restore,controller._update,view.case))
        print("PASS local preview calendar controls, real editor, local CRUD persistence")
        # Test actual graceful quit path, with an explicit bounded fallback.
        window.svc.timer.stop()
        timed_out=[]
        def fallback():
            timed_out.append(True)
            app.quit()
        QTimer.singleShot(7000,fallback)
        QTimer.singleShot(0,window.quit_app)
        assert app.exec()==0
        assert not timed_out and window._quit
        assert not problems, problems
        print("PASS offscreen actual LockDialog -> signed TLS/DPAPI login -> MainWindow tabs -> bounded graceful quit")
    finally:
        if window is not None:
            window.svc.timer.stop()
            window.tray.hide()
            window.hide()
        if dlg is not None:
            dlg.hide()
        if db is not None:
            db.conn.close()
        server.shutdown()
        worker.join(timeout=5)
        server.server_close()
