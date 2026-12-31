"""Actual Qt6 helper-only toolbar loop-body replay.

Production entry-list middles are not present in the visible patch. Use
only finite neutral synthetic entries, real QAction/QToolBar and inert
callbacks; never trigger any action. No actual rights, menus, styling
factory, Service, DB, profile, MainWindow or case records.
"""
import importlib.util
import os
from pathlib import Path
import sys
import types
import unittest


def load_helper():
    path=Path(__file__).resolve().parents[1]/"courtmon"/"ui_case_toolbars.py"
    spec=importlib.util.spec_from_file_location("synthetic_toolbar_helper",path)
    assert spec is not None and spec.loader is not None
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def original_primary(tb, entries, QAction, theme, icons, self):
    for text, slot, icon in entries:
        if text is None:
            tb.addSeparator()
            continue
        brand_primary = theme.is_branded() and icon == 'add'
        a = QAction(icons.icon(icon, theme.color('onAccent', '#FFFFFF')) if brand_primary else icons.icon(icon), text, self)
        a.setToolTip(text)
        a.triggered.connect(slot)
        tb.addAction(a)
        if brand_primary:
            tb.widgetForAction(a).setObjectName('primaryAction')
        elif icon == 'delete':
            tb.widgetForAction(a).setObjectName('dangerAction')


def extracted_primary(tb, entries, QAction, theme, icons, self, populate_case_toolbar):
    def make_primary_action(text, icon):
        brand_primary = theme.is_branded() and icon == 'add'
        a = QAction(icons.icon(icon, theme.color('onAccent', '#FFFFFF')) if brand_primary else icons.icon(icon), text, self)
        return (a, brand_primary)

    def finish_primary_action(tb, a, icon, brand_primary):
        if brand_primary:
            tb.widgetForAction(a).setObjectName('primaryAction')
        elif icon == 'delete':
            tb.widgetForAction(a).setObjectName('dangerAction')
    populate_case_toolbar(tb, entries, make_action=make_primary_action, finish_action=finish_primary_action)


def original_secondary(tb2, entries, QAction, theme, icons, self):
    for text, slot, icon in entries:
        if text is None:
            tb2.addSeparator()
            continue
        a = QAction(icons.icon(icon), text, self)
        a.setToolTip(text)
        a.triggered.connect(slot)
        tb2.addAction(a)


def extracted_secondary(tb2, entries, QAction, theme, icons, self, populate_case_toolbar):
    def make_secondary_action(text, icon):
        a = QAction(icons.icon(icon), text, self)
        return (a, None)
    populate_case_toolbar(tb2, entries, make_action=make_secondary_action)



def replay(qt,gui,helper,branded,extracted):
    events,created,signals=[],[],[]
    owner=qt.QWidget()

    def inert(tag):
        def slot(*args):
            signals.append(tag)
        return slot

    # Synthetic list only; never reconstruct omitted production entries.
    primary=(("Synthetic P1",inert("p1"),"add"),(None,None,None),
             ("Synthetic P2",inert("p2"),"delete"),("Synthetic P3",inert("p3"),"neutral"))
    secondary=(("Synthetic S1",inert("s1"),"neutral"),(None,None,None),
               ("Synthetic S2",inert("s2"),"neutral2"))

    class Toolbar(qt.QToolBar):
        def addAction(self,action):
            assert action is created[-1] and action.parent() is owner
            assert action.toolTip()==action.text()
            events.append(("add",len(created)))
            return super().addAction(action)

        def addSeparator(self):
            events.append(("separator",len(created)))
            return super().addSeparator()

    def make(icon,text,parent):
        assert parent is owner
        action=gui.QAction(icon,text,parent)
        created.append(action)
        events.append(("create",text))
        return action

    def icon(*args):
        events.append(("icon",args))
        return gui.QIcon()

    def brand():
        events.append(("brand",branded))
        return branded

    def color(*args):
        events.append(("color",args))
        return "sample"

    bars=(Toolbar(),Toolbar())
    theme=types.SimpleNamespace(is_branded=brand,color=color)
    icons=types.SimpleNamespace(icon=icon)
    if extracted:
        extracted_primary(bars[0],primary,make,theme,icons,owner,helper.populate_case_toolbar)
        extracted_secondary(bars[1],secondary,make,theme,icons,owner,helper.populate_case_toolbar)
    else:
        original_primary(bars[0],primary,make,theme,icons,owner)
        original_secondary(bars[1],secondary,make,theme,icons,owner)

    assert not signals and len(created)==5
    snapshots=[]
    cursor=0
    for bar,entries in zip(bars,(primary,secondary)):
        actions=bar.actions()
        assert len(actions)==len(entries)
        for action,(text,slot,icon_key) in zip(actions,entries):
            if text is None:
                assert action.isSeparator()
                snapshots.append(None)
                continue
            assert not action.isSeparator() and action is created[cursor]
            assert action.parent() is owner and action.text()==text and action.toolTip()==text
            widget=bar.widgetForAction(action)
            assert widget is not None
            name=widget.objectName()
            if icon_key=="add" and branded:
                assert name=="primaryAction"
            elif icon_key=="delete":
                assert name=="dangerAction"
            else:
                assert name not in ("primaryAction","dangerAction")
            snapshots.append((action.text(),action.toolTip(),name))
            cursor+=1
    assert cursor==5 and snapshots.count(None)==2
    assert not signals  # No action.trigger(), no callback invocation.
    for obj in (*bars,owner):
        obj.deleteLater()
    return events,snapshots


class VisibleToolbarHelperTests(unittest.TestCase):
    def test_exact_visible_toolbar_loop_body_on_actual_qt6(self):
        self.assertEqual(os.environ.get("QT_QPA_PLATFORM"),"offscreen")
        self.assertTrue(__debug__)
        from PySide6 import QtWidgets,QtGui,QtCore
        self.assertEqual(QtCore.qVersion(),"6.8.1")
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication(["SyntheticToolbarFixture"])
        self.assertEqual(app.platformName(),"offscreen")
        helper=load_helper()
        for branded in (False,True):
            with self.subTest(branded=branded):
                self.assertEqual(replay(QtWidgets,QtGui,helper,branded,False),
                                 replay(QtWidgets,QtGui,helper,branded,True))
        self.assertNotIn("courtmon.ui_main",sys.modules)
        self.assertNotIn("courtmon.service",sys.modules)


if __name__=="__main__":
    unittest.main()
