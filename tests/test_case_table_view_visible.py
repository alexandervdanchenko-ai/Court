"""Actual Qt6 helper-only empty table presentation replay.

No full ui_main, MainWindow, Service, DB, profile or case data. The two
functions below normalize the reviewed visible before/after hunk,
replacing only the shared EmptyState import with an injected fake QLabel.
The restore method is a call-point assertion, not actual profile restore.
"""
import importlib.util
import os
from pathlib import Path
import sys
import types
import unittest


def load_helper():
    path=Path(__file__).resolve().parents[1]/"courtmon"/"ui_case_table_view.py"
    spec=importlib.util.spec_from_file_location("synthetic_table_helper",path)
    assert spec is not None and spec.loader is not None
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def original(self, CASE_COLUMNS, COLUMNS, EmptyState, theme, Qt, QTableWidget,
             QHeaderView, QAbstractItemView):
    self.table = QTableWidget(0, len(CASE_COLUMNS))
    self.table.setHorizontalHeaderLabels(CASE_COLUMNS)
    self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
    self.table.setSelectionMode(QAbstractItemView.SingleSelection)
    self.table.setSortingEnabled(True)
    hdr = self.table.horizontalHeader()
    hdr.setSectionsMovable(True)
    hdr.setSectionResizeMode(QHeaderView.Interactive)
    hdr.setContextMenuPolicy(Qt.CustomContextMenu)
    hdr.customContextMenuRequested.connect(self.header_menu)
    hdr.setToolTip('Щелчок — сортировка; перетаскивание — порядок столбцов; правая кнопка — выбор столбцов')
    self.table.verticalHeader().setVisible(False)
    if theme.is_branded():
        self.table.verticalHeader().setDefaultSectionSize(32)
        hdr.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    self.empty = EmptyState(self.table)
    self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    self.table.horizontalHeader().setStretchLastSection(True)
    self.table.doubleClicked.connect(self.edit_case)
    self.table.cellClicked.connect(self._cell_clicked)
    self.table.setContextMenuPolicy(Qt.CustomContextMenu)
    self.table.customContextMenuRequested.connect(self.table_menu)
    for i, col in enumerate(COLUMNS):
        self.table.setColumnWidth(i, col[3])
        self.table.setColumnHidden(i, not col[2])
    self._restore_header()
    return hdr


def extracted(self, CASE_COLUMNS, COLUMNS, EmptyState, theme, Qt, QTableWidget,
              QHeaderView, QAbstractItemView, create_case_table, configure_case_header,
              configure_case_columns):
    self.table = create_case_table(CASE_COLUMNS)
    hdr = configure_case_header(self.table, CASE_COLUMNS, get_header_menu=lambda: self.header_menu, is_branded=lambda: theme.is_branded())
    self.empty = EmptyState(self.table)
    configure_case_columns(self.table, COLUMNS, get_edit_case=lambda: self.edit_case, get_cell_clicked=lambda: self._cell_clicked, get_table_menu=lambda: self.table_menu)
    self._restore_header()
    return hdr



CALLBACKS=("header_menu","edit_case","_cell_clicked","table_menu")


def replay(qt,core,body,helper,branded,visible,extracted_side):
    trace=[]

    def slot(name):
        def handle(*args):
            trace.append(("slot",name,len(args)))
        return handle

    callbacks={name:slot(name) for name in CALLBACKS}

    class Owner:
        def __setattr__(self,key,value):
            assert key in ("table","empty")
            trace.append(("assign",key))
            object.__setattr__(self,key,value)

        def __getattr__(self,key):
            assert key in callbacks
            trace.append(("resolve",key))
            return callbacks[key]

        def _restore_header(self):
            # This proves the restore call point only; no actual settings.
            assert self.empty.parent() is self.table
            assert self.table.isColumnHidden(1)==(not visible)
            assert self.table.columnWidth(0)==113
            trace.append(("restore",))

    owner=Owner()

    def empty(table):
        # QLabel is deliberately not the real EmptyState implementation.
        assert table is owner.table and table.rowCount()==0
        trace.append(("empty",))
        return qt.QLabel(table)

    def is_branded():
        trace.append(("theme",))
        return branded

    labels=["A","B","C"]
    columns=[("a","A",True,113),("b","B",visible,125),("c","C",True,147)]
    args=(owner,labels,columns,empty,types.SimpleNamespace(is_branded=is_branded),core.Qt,
          qt.QTableWidget,qt.QHeaderView,qt.QAbstractItemView)
    if extracted_side:
        hdr=body(*args,helper.create_case_table,helper.configure_case_header,helper.configure_case_columns)
    else:
        hdr=body(*args)
    table=owner.table
    assert hdr is table.horizontalHeader()
    assert trace==[("assign","table"),("resolve","header_menu"),("theme",),
                   ("empty",),("assign","empty"),("resolve","edit_case"),
                   ("resolve","_cell_clicked"),("resolve","table_menu"),("restore",)]
    assert table.columnCount()==3 and table.rowCount()==0
    assert [table.horizontalHeaderItem(i).text() for i in range(3)]==labels
    assert table.selectionBehavior()==qt.QAbstractItemView.SelectRows
    assert table.selectionMode()==qt.QAbstractItemView.SingleSelection
    assert table.isSortingEnabled() and hdr.sectionsMovable() and hdr.stretchLastSection()
    assert hdr.contextMenuPolicy()==table.contextMenuPolicy()==core.Qt.CustomContextMenu
    assert table.verticalHeader().isHidden()
    assert [table.isColumnHidden(i) for i in range(3)]==[False,not visible,False]
    assert table.columnWidth(0)==113
    if branded:
        assert table.verticalHeader().defaultSectionSize()==32
        assert hdr.defaultAlignment()==(core.Qt.AlignLeft|core.Qt.AlignVCenter)
    assert hdr.toolTip()=="Щелчок — сортировка; перетаскивание — порядок столбцов; правая кнопка — выбор столбцов"
    state=(hdr.defaultAlignment(),hdr.toolTip(),table.verticalHeader().defaultSectionSize(),
           tuple((table.columnWidth(i),table.isColumnHidden(i),hdr.sectionResizeMode(i))
                 for i in range(3)))
    # Explicit signal emissions on an empty table: no case row or navigation.
    hdr.customContextMenuRequested.emit(core.QPoint(1,1))
    table.doubleClicked.emit(core.QModelIndex())
    table.cellClicked.emit(0,1)
    table.customContextMenuRequested.emit(core.QPoint(2,2))
    assert trace[9:]==[("slot",name,count) for name,count in zip(CALLBACKS,(1,1,2,1))]
    table.close()
    table.deleteLater()
    return trace,state


class VisibleTableHelperTests(unittest.TestCase):
    def test_exact_visible_table_presentation_on_actual_qt6(self):
        self.assertEqual(os.environ.get("QT_QPA_PLATFORM"),"offscreen")
        self.assertTrue(__debug__)
        from PySide6 import QtWidgets,QtCore
        self.assertEqual(QtCore.qVersion(),"6.8.1")
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication(["SyntheticTableFixture"])
        self.assertEqual(app.platformName(),"offscreen")
        helper=load_helper()
        for branded in (False,True):
            for visible in (False,True):
                with self.subTest(branded=branded,visible=visible):
                    self.assertEqual(replay(QtWidgets,QtCore,original,helper,branded,visible,False),
                                     replay(QtWidgets,QtCore,extracted,helper,branded,visible,True))
        self.assertNotIn("courtmon.ui_main",sys.modules)
        self.assertNotIn("courtmon.service",sys.modules)


if __name__=="__main__":
    unittest.main()
