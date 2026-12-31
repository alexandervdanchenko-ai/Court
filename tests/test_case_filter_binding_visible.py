"""Actual Qt6 helper-only trace of the complete visible five-field block.

No full ui_main, MainWindow, Service, DB, profile or case data. The two
functions below are directly normalized from the reviewed visible patch
before/after sides. Only a synthetic settings reader and callback owner
operate against empty real widgets.
"""
import importlib.util
import os
from pathlib import Path
import sys
import types
import unittest


def load_helper():
    path=Path(__file__).resolve().parents[1]/"courtmon"/"ui_case_filter_fields.py"
    spec=importlib.util.spec_from_file_location("synthetic_binding_helper",path)
    assert spec is not None and spec.loader is not None
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def original(self, QLineEdit, QComboBox, CATEGORIES, STATE_FILTERS, SORTS, GROUP_MODES,
             init_search, init_category, init_state, init_sort, init_group):
    self.filter = QLineEdit()
    init_search(self.filter)
    self.filter.textChanged.connect(self.refresh)
    self.cat = QComboBox()
    init_category(self.cat, CATEGORIES)
    self.cat.currentIndexChanged.connect(self.refresh)
    self.state_f = QComboBox()
    init_state(self.state_f, STATE_FILTERS)
    i = self.state_f.findData(self.db.get_setting('cases_state_filter') or 'active')
    self.state_f.setCurrentIndex(max(0, i))
    self.state_f.currentIndexChanged.connect(self._state_changed)
    self.sort_f = QComboBox()
    init_sort(self.sort_f, SORTS)
    self.sort_f.currentIndexChanged.connect(self._apply_sort)
    self.group_f = QComboBox()
    init_group(self.group_f, GROUP_MODES)
    self.group_f.setCurrentIndex(max(0, self.group_f.findData(self.db.get_setting('cases_group_mode') or 'none')))
    self.group_f.currentIndexChanged.connect(self._group_mode_changed)


def extracted(self, QLineEdit, QComboBox, CATEGORIES, STATE_FILTERS, SORTS, GROUP_MODES,
              bind_search, bind_category, bind_state, bind_sort, bind_group):
    self.filter = QLineEdit()
    bind_search(self.filter, lambda: self.refresh)
    self.cat = QComboBox()
    bind_category(self.cat, CATEGORIES, lambda: self.refresh)
    self.state_f = QComboBox()
    bind_state(self.state_f, STATE_FILTERS, lambda key: self.db.get_setting(key), lambda: self._state_changed)
    self.sort_f = QComboBox()
    bind_sort(self.sort_f, SORTS, lambda: self._apply_sort)
    self.group_f = QComboBox()
    bind_group(self.group_f, GROUP_MODES, lambda key: self.db.get_setting(key), lambda: self._group_mode_changed)



NAMES=("filter","cat","state_f","sort_f","group_f")
TAGS=("refresh","refresh","_state_changed","_apply_sort","_group_mode_changed")
SETTINGS=("one","missing","",None)


def replay(qt, body, helper, state, group, extracted_side):
    events=[]
    settings=iter((state,group))
    slots={tag:(lambda *args, key=tag: events.append(("slot",key,args))) for tag in TAGS}

    def read(key):
        value=next(settings)
        events.append(("read",key,value))
        return value

    class Owner:
        db=types.SimpleNamespace(get_setting=read)

        def __setattr__(self,key,value):
            assert key in NAMES
            events.append(("assign",key))
            value.name=key
            object.__setattr__(self,key,value)

        def __getattr__(self,key):
            assert key in slots
            events.append(("resolve",key))
            return slots[key]

    class Control:
        def __init__(self,cls):
            events.append(("create",cls.__name__))
            self.widget=cls()

        def __getattr__(self,name):
            native=getattr(self.widget,name)
            if name in ("textChanged","currentIndexChanged"):
                events.append(("signal",self.name,name))

                def connect(slot):
                    tag=TAGS[NAMES.index(self.name)]
                    assert slot is slots[tag]
                    events.append(("connect",self.name,name,tag))
                    return native.connect(slot)

                return types.SimpleNamespace(connect=connect)

            def invoke(*args):
                result=native(*args)
                events.append((name,self.name,args,result))
                return result

            return invoke

    owner=Owner()
    rows=[("zero","Zero"),("one","One")]
    common=(owner,lambda:Control(qt.QLineEdit),lambda:Control(qt.QComboBox),
            ["X"],rows,[(k,v,None,None) for k,v in rows],rows)
    prefix="bind_" if extracted_side else "init_"
    funcs=tuple(getattr(helper,prefix+n) for n in ("search","category","state","sort","group"))
    body(*common,*funcs)
    assert [e[1] for e in events if e[0]=="assign"]==list(NAMES)
    assert [e[1] for e in events if e[0]=="connect"]==list(NAMES)
    assert [e[1:] for e in events if e[0]=="read"]==[
        ("cases_state_filter",state),("cases_group_mode",group)]
    assert not any(e[0]=="slot" for e in events)
    assert next(settings,"exhausted")=="exhausted"
    # Exact visible lookup order: signal attribute, callback resolution,
    # then connect. Both settings reads precede their own callback resolution.
    for name,tag in zip(NAMES,TAGS):
        signal="textChanged" if name=="filter" else "currentIndexChanged"
        index=events.index(("signal",name,signal))
        assert events[index+1:index+3]==[("resolve",tag),("connect",name,signal,tag)]
    for name,key in (("state_f","cases_state_filter"),("group_f","cases_group_mode")):
        read_index=next(i for i,e in enumerate(events) if e[0]=="read" and e[1]==key)
        select_index=next(i for i,e in enumerate(events) if e[0]=="setCurrentIndex" and e[1]==name)
        signal_index=events.index(("signal",name,"currentIndexChanged"))
        assert read_index<select_index<signal_index
    for name,setting in (("state_f",state),("group_f",group)):
        assert getattr(owner,name).widget.currentIndex()==int(setting=="one")
    # Real widget values, data and tooltips in all five fields are compared.
    snapshot=(owner.filter.widget.placeholderText(),
              tuple((w.currentIndex(),w.toolTip(),tuple((w.itemText(i),w.itemData(i))
                        for i in range(w.count())))
                    for w in (getattr(owner,n).widget for n in NAMES[1:])))
    owner.filter.widget.setText("synthetic")
    for name in NAMES[1:]:
        w=getattr(owner,name).widget
        w.setCurrentIndex(1-w.currentIndex())
    assert [e[1] for e in events if e[0]=="slot"]==list(TAGS)
    return snapshot,events


class BindingTraceTests(unittest.TestCase):
    def test_exact_visible_binding_trace_on_actual_qt6(self):
        self.assertEqual(os.environ.get("QT_QPA_PLATFORM"),"offscreen")
        from PySide6 import QtWidgets
        from PySide6.QtCore import qVersion
        self.assertEqual(qVersion(),"6.8.1")
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication(["SyntheticBindingFixture"])
        self.assertEqual(app.platformName(),"offscreen")
        helper=load_helper()
        for state in SETTINGS:
            for group in SETTINGS:
                with self.subTest(state=state,group=group):
                    self.assertEqual(replay(QtWidgets,original,helper,state,group,False),
                                     replay(QtWidgets,extracted,helper,state,group,True))
        self.assertNotIn("courtmon.ui_main",sys.modules)
        self.assertNotIn("courtmon.service",sys.modules)


if __name__=="__main__":
    unittest.main()
