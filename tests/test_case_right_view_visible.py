"""Actual Qt6 helper-only right-panel replay of two visible patch hunks.

No full ui_main, MainWindow, Service, DB, profile or case data. The gap
between visible hunks is NOT reconstructed: a synthetic QObject signal
and link emission exercise only local callback availability/order.
"""
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


def load_helper():
    path=Path(__file__).resolve().parents[1]/"courtmon"/"ui_case_right_view.py"
    spec=importlib.util.spec_from_file_location("synthetic_right_helper",path)
    assert spec is not None and spec.loader is not None
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def original_before(self, compact_filters, QWidget, QVBoxLayout, QLabel, Qt):
    right = QWidget()
    rl = QVBoxLayout(right)
    rl.setContentsMargins(0, 0, 0, 0)
    rl.setSpacing(0)
    self.money_bar = QLabel('')
    self.money_bar.setWordWrap(True)
    if compact_filters:
        self.money_bar.setProperty('_courtInfoBounded', True)
    self.money_bar.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
    self.money_bar.linkActivated.connect(lambda l: self.calculators())
    return right, rl


def extracted_before(self, compact_filters, QWidget, QVBoxLayout, QLabel, Qt,
                     create_right_panel, configure_money_bar):
    right, rl = create_right_panel()
    self.money_bar = QLabel('')
    configure_money_bar(self.money_bar, compact_filters)
    self.money_bar.linkActivated.connect(lambda l: self.calculators())
    return right, rl


def original_after(self, tb, tb2, fl, compact_filters, rl):
    self.secondary_toolbar = tb2
    rl.addWidget(tb)
    rl.addWidget(tb2)
    if compact_filters:
        rl.addWidget(fl)
    else:
        rl.addLayout(fl)
    rl.addWidget(self.money_bar)
    rl.addWidget(self.table, 1 if compact_filters else 0)


def extracted_after(self, tb, tb2, fl, compact_filters, rl, populate_right_panel):
    self.secondary_toolbar = tb2
    populate_right_panel(rl, tb, tb2, fl, compact_filters, get_money_bar=lambda: self.money_bar, get_table=lambda: self.table)



def replay(qt,core,helper,compact,extracted_side):
    events=[]

    class Source(core.QObject):
        greeting_status=core.Signal(str)

    source=Source()
    table=qt.QTableWidget(0,2)
    primary,secondary=qt.QToolBar(),qt.QToolBar()
    filters=qt.QWidget() if compact else qt.QHBoxLayout()

    class Owner:
        @property
        def table(self):
            events.append("table lookup")
            return table

        def __setattr__(self,name,value):
            assert name in ("money_bar","secondary_toolbar")
            events.append(name)
            object.__setattr__(self,name,value)

        def calculators(self):
            events.append("link")

    owner=Owner()

    class Layout(qt.QVBoxLayout):
        def addWidget(self,widget,*args):
            events.append(("widget",self.count()))
            return super().addWidget(widget,*args)

        def addLayout(self,layout,*args):
            events.append(("layout",self.count()))
            return super().addLayout(layout,*args)

    # Real Qt layout subclass only for tracing calls; no fake geometry.
    common=(owner,compact,qt.QWidget,Layout,qt.QLabel,core.Qt)
    with patch.object(helper,"QVBoxLayout",Layout):
        if extracted_side:
            right,layout=extracted_before(*common,helper.create_right_panel,helper.configure_money_bar)
        else:
            right,layout=original_before(*common)

        # The original Service/greeting subscription gap is unshown and is NOT
        # replayed. A synthetic marker and QObject signal test only that the
        # already-connected local link callback is active before population.
        events.append("synthetic-gap")
        owner.money_bar.linkActivated.emit("synthetic")
        source.greeting_status.connect(lambda message:events.append(("fixture-status",message)))
        source.greeting_status.emit("stub")

        if extracted_side:
            extracted_after(owner,primary,secondary,filters,compact,layout,helper.populate_right_panel)
        else:
            original_after(owner,primary,secondary,filters,compact,layout)

    bar=owner.money_bar
    assert layout is right.layout() and layout.count()==5
    assert owner.secondary_toolbar is secondary
    for index,item in enumerate((primary,secondary,filters,bar,table)):
        entry=layout.itemAt(index)
        if index==2 and not compact:
            assert entry.layout() is item
        else:
            assert entry.widget() is item and item.parentWidget() is right
    assert layout.stretch(4)==int(compact)
    assert layout.spacing()==0 and layout.contentsMargins().isNull()
    assert bar.wordWrap() and not bar.text() and table.rowCount()==0 and table.columnCount()==2
    assert bar.textInteractionFlags()==(core.Qt.TextSelectableByMouse|core.Qt.LinksAccessibleByMouse)
    props=[(bytes(p),bar.property(bytes(p).decode())) for p in bar.dynamicPropertyNames()
           if not bytes(p).startswith(b"_q_")]
    assert props==([(b"_courtInfoBounded",True)] if compact else [])
    expected=["money_bar","synthetic-gap","link",("fixture-status","stub"),
              "secondary_toolbar",("widget",0),("widget",1),
              ("widget" if compact else "layout",2),("widget",3),
              "table lookup",("widget",4)]
    assert events==expected
    bar.linkActivated.emit("second")
    source.greeting_status.emit("again")
    assert events==expected+["link",("fixture-status","again")]
    state=(layout.count(),layout.stretch(4),layout.spacing(),
           layout.contentsMargins().isNull(),bar.wordWrap(),bar.textInteractionFlags(),props)
    right.close()
    right.deleteLater()
    return events,state


class VisibleRightPanelHelperTests(unittest.TestCase):
    def test_exact_visible_right_panel_on_actual_qt6(self):
        self.assertEqual(os.environ.get("QT_QPA_PLATFORM"),"offscreen")
        self.assertTrue(__debug__)
        from PySide6 import QtWidgets,QtCore
        self.assertEqual(QtCore.qVersion(),"6.8.1")
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication(["SyntheticRightFixture"])
        self.assertEqual(app.platformName(),"offscreen")
        helper=load_helper()
        for compact in (False,True):
            with self.subTest(compact=compact):
                self.assertEqual(replay(QtWidgets,QtCore,helper,compact,False),
                                 replay(QtWidgets,QtCore,helper,compact,True))
        self.assertNotIn("courtmon.ui_main",sys.modules)
        self.assertNotIn("courtmon.service",sys.modules)


if __name__=="__main__":
    unittest.main()
