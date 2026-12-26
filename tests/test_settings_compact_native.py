"""Native Windows regression for compact settings at the current light theme."""
import os
from pathlib import Path
from unittest.mock import Mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint,Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QPushButton,QCheckBox,QComboBox,QLineEdit,QToolButton,QLabel,QWidget
from courtmon.settings_layout import help_label


def test_compact_help_keeps_full_context():
    app=QApplication.instance() or QApplication([])
    detail="Full synthetic privacy and usage explanation."
    label=help_label("Short help",detail)
    assert label.text()=="Short help"
    assert label.toolTip()==detail and label.accessibleDescription()==detail


@pytest.mark.skipif(os.name!="nt",reason="Native Windows Qt geometry")
def test_settings_controls_and_save_footer_at_small_windows(tmp_path,monkeypatch):
    from courtmon import theme,license as LIC,ui_settings as us,paths,folders,product_scope,backup
    app=QApplication.instance() or QApplication([])
    previous=theme.current()
    theme.apply(app,"courtmonitor_light")
    db=Mock();db.path=Path(":memory:")
    db.get_setting.side_effect=lambda key,default="": {"install_id":"fixture-install-id",LIC.SETTING_ACCOUNT_EMAIL:"lawyer@example.invalid"}.get(key,default)
    db.tg_users.return_value=[];db.tg_groups.return_value=[]
    db.conn.execute.return_value.fetchone.return_value=None
    svc=Mock();svc.web.status.return_value={};svc.task_status.return_value={}
    for attr,value in {
        "COMMERCIAL_BUILD":True,"server_url":lambda _:"https://example.invalid",
        "_evaluate":lambda _:(True,"expired",{}),"_secure_account_token":lambda _:"",
        "hard_locked":lambda _:True,"_account_post":Mock(side_effect=RuntimeError("network denied")),
    }.items():
        monkeypatch.setattr(LIC,attr,value)
    for attr,value in {"autostart_enabled":lambda:False,"cases_root":lambda:tmp_path/"cases",
                       "app_dir":lambda:tmp_path/"app"}.items():
        monkeypatch.setattr(us,attr,value)
    for attr,value in {"cases_root":lambda:tmp_path/"cases","app_dir":lambda:tmp_path/"app",
                       "db_path":lambda:tmp_path/"app"/"court_monitor.db"}.items():
        monkeypatch.setattr(paths,attr,value)
    for attr in ("_backup_info","_ai_load","_browser_info","_engine_info","_sync_state","_web_status"):
        monkeypatch.setattr(us.SettingsTab,attr,lambda self,*a:None)
    monkeypatch.setattr(backup,"backup_dir",lambda _:tmp_path/"backup")
    monkeypatch.setattr(folders,"roots",lambda _:[])
    monkeypatch.setattr(product_scope,"commercial",lambda:True)
    window=None
    try:
        window=us.SettingsTab(db,svc)
        for width,height in ((864,688),(1120,640),(1206,688)):
            window.resize(width,height);window.show();app.processEvents()
            bar=window.subtabs.tabBar()
            assert bar.elideMode()==Qt.ElideNone
            nav=window.findChild(QComboBox,"settingsSectionSelector")
            assert nav is not None and nav.count()==window.subtabs.count()
            assert [nav.itemText(i) for i in range(nav.count())]==[bar.tabText(i) for i in range(bar.count())]
            assert nav.isVisibleTo(window)!=bar.isVisibleTo(window)
            if bar.isVisibleTo(window):
                assert all(bar.tabRect(i).width()>=bar.fontMetrics().horizontalAdvance(bar.tabText(i)) for i in range(bar.count()))
            for index,(key,_) in enumerate(us.SETTINGS_PAGES):
                window.subtabs.setCurrentIndex(index)
                for _ in range(3):app.processEvents()
                assert nav.currentIndex()==index
                if nav.isVisibleTo(window):
                    assert nav.width()>=nav.fontMetrics().horizontalAdvance(nav.currentText())+26
                scroll=window._page_widgets[key]
                page=scroll.widget()
                assert scroll.horizontalScrollBar().maximum()==0,key
                footer=window.findChild(QPushButton,"settingsSaveButton")
                assert footer is not None and footer.isVisibleTo(window)
                pos=footer.mapTo(window,QPoint())
                assert pos.y()>=0 and pos.y()+footer.height()<=window.height()+1,key
                for widget in page.findChildren(QWidget):
                    if not isinstance(widget,(QPushButton,QCheckBox,QComboBox,QLineEdit,QToolButton)):
                        continue
                    if not widget.isVisibleTo(page) or (isinstance(widget,QLineEdit) and isinstance(widget.parentWidget(),QComboBox)):
                        continue
                    point=widget.mapTo(page,QPoint())
                    assert point.x()>=0 and point.x()+widget.width()<=page.width()+1,key
                    assert point.y()>=0 and point.y()+widget.height()<=page.height()+1,key
                    assert widget.height()>=widget.minimumSizeHint().height(),key
        window.resize(522,432);window.show();app.processEvents()
        nav=window.findChild(QComboBox,"settingsSectionSelector")
        assert nav.isVisibleTo(window) and not window.subtabs.tabBar().isVisibleTo(window)
        window.subtabs.setCurrentIndex(0)
        nav.setFocus();QTest.keyClick(nav,Qt.Key_Down)
        assert window.subtabs.currentIndex()==nav.currentIndex()==1
        nav.showPopup();app.processEvents()
        view=nav.view();target=nav.model().index(5,0)
        view.scrollTo(target);app.processEvents()
        QTest.mouseClick(view.viewport(),Qt.LeftButton,pos=view.visualRect(target).center())
        app.processEvents()
        assert window.subtabs.currentIndex()==nav.currentIndex()==5
        window.subtabs.setCurrentIndex(7)
        assert nav.currentIndex()==7
        window.resize(1920,1080);app.processEvents()
        assert window.subtabs.tabBar().isVisibleTo(window) and not nav.isVisibleTo(window)
        assert window.subtabs.currentIndex()==7
        assert all(cb.toolTip()==cb.accessibleDescription() for cb in window.block_checks.values())
        assert any("Любой, у кого есть ссылка" in lbl.text() for lbl in window._page_widgets["sync"].widget().findChildren(QLabel))
        LIC._account_post.assert_not_called()
        db.set_setting.assert_not_called()
    finally:
        if window is not None:window.close()
        app.processEvents()
        theme.apply(app,previous)
