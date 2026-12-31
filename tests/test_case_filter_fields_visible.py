"""Actual Qt6 helper-only replay of visible constructor expressions.

No MainWindow, full CasesTab source, Service, DB, profile or case data.
Only visible caller signal/settings order is exercised; omitted state
selection/connection and group-connection lines are not reconstructed.
"""
import importlib.util
import os
from pathlib import Path
import sys
import unittest


def load_helper():
    path=Path(__file__).resolve().parents[1]/"courtmon"/"ui_case_filter_fields.py"
    spec=importlib.util.spec_from_file_location("synthetic_field_helper",path)
    assert spec is not None and spec.loader is not None
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class VisibleOriginal:
    """Five exact visible original population/tooltip expressions."""
    @staticmethod
    def init_search(widget):
        widget.setPlaceholderText("доверитель, номер, УИД, суд, стороны…")

    @staticmethod
    def init_category(widget, choices):
        widget.addItem("Все категории")
        widget.addItems(choices)

    @staticmethod
    def init_state(widget, choices):
        for key,label in choices:
            widget.addItem(label,key)
        widget.setToolTip("Какие дела показывать: рассмотренные и завершённые дела можно скрыть, "
                          "а неактуальные — перенести в архив (кнопка «В архив»)")

    @staticmethod
    def init_sort(widget, choices):
        for key,label,_c,_o in choices:
            widget.addItem(label,key)
        widget.setToolTip("Порядок строк; также можно щёлкнуть по заголовку любого столбца")

    @staticmethod
    def init_group(widget, choices):
        for key,label in choices:
            widget.addItem(label,key)
        widget.setToolTip("Группировка строк: по доверителям или по группам дел, созданным вами "
                          "(правая кнопка мыши на деле — «Добавить в группу»). Щелчок по заголовку группы "
                          "сворачивает и разворачивает её.")


def replay(qt, fields, setting):
    """Only shown calls in their shown order; no DB object or hidden lines."""
    events=[]
    categories=["A","B"]
    rows=[("zero","Zero"),("one","One")]
    sorts=[(key,label,None,None) for key,label in rows]

    def read_setting(key):
        events.append(("read",key))
        return setting

    def observe(tag):
        return lambda *args: events.append((tag,args))

    search=qt.QLineEdit()
    fields.init_search(search)
    search.textChanged.connect(observe("refresh"))
    category=qt.QComboBox()
    fields.init_category(category,categories)
    category.currentIndexChanged.connect(observe("refresh"))
    state=qt.QComboBox()
    fields.init_state(state,rows)
    state_index=state.findData(read_setting("cases_state_filter") or "active")
    # Omitted state-selection/connection statements are not inferred.
    sort=qt.QComboBox()
    fields.init_sort(sort,sorts)
    sort.currentIndexChanged.connect(observe("_apply_sort"))
    group=qt.QComboBox()
    fields.init_group(group,rows)
    group.setCurrentIndex(max(0,group.findData(read_setting("cases_group_mode") or "none")))
    # Later group callback connection was not in the visible patch.

    assert events==[("read","cases_state_filter"),("read","cases_group_mode")]
    assert state_index==(1 if setting=="one" else -1)
    assert group.currentIndex()==int(setting=="one")
    assert search.placeholderText()=="доверитель, номер, УИД, суд, стороны…"
    boxes=(category,state,sort,group)
    snapshot=tuple((w.currentIndex(),w.toolTip(),
                    tuple((w.itemText(i),w.itemData(i)) for i in range(w.count())))
                   for w in boxes)
    assert [w.count() for w in boxes]==[3,2,2,2]
    assert len({id(w) for w in (search,*boxes)})==5
    # Only the three visible, already-wired callbacks are exercised.
    search.setText("synthetic")
    category.setCurrentIndex(1)
    sort.setCurrentIndex(1)
    assert [e[0] for e in events]==["read","read","refresh","refresh","_apply_sort"]
    return search.placeholderText(),state_index,snapshot,events


class VisibleFieldHelperTests(unittest.TestCase):
    def test_exact_visible_expressions_on_actual_qt6_widgets(self):
        self.assertEqual(os.environ.get("QT_QPA_PLATFORM"),"offscreen")
        from PySide6 import QtWidgets
        from PySide6.QtCore import qVersion
        self.assertEqual(qVersion(),"6.8.1")
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication(["SyntheticFieldsFixture"])
        self.assertEqual(app.platformName(),"offscreen")
        helper=load_helper()
        for setting in ("one","missing",None,""):
            with self.subTest(setting=setting):
                self.assertEqual(replay(QtWidgets,VisibleOriginal,setting),
                                 replay(QtWidgets,helper,setting))
        self.assertNotIn("courtmon.ui_main",sys.modules)
        self.assertNotIn("courtmon.service",sys.modules)


if __name__=="__main__":
    unittest.main()
