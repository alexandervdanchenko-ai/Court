"""Pure test of actual extracted helper, not a MainWindow or Qt runtime test."""
import importlib.util
import pathlib
import sys
import types
import unittest
from unittest.mock import patch


class Sort:
    def __init__(self):
        self.items=["A","Synthetic sort"]
        self.width=None
        self.selection=1

    def fontMetrics(self): return self
    def horizontalAdvance(self,text): return len(text)*7
    def itemText(self,index): return self.items[index]
    def count(self): return len(self.items)
    def setMinimumWidth(self,width): self.width=width


class CaseFilterLayoutPureTests(unittest.TestCase):
    def test_existing_controls_and_exact_width(self):
        path=pathlib.Path(__file__).resolve().parents[1]/"courtmon"
        pkg=types.ModuleType("_pure_filter_lab")
        pkg.__path__=[str(path)]
        dep=types.ModuleType("_pure_filter_lab.ui_responsive_filters")
        calls=[]
        result=object()
        def bar(pairs):
            calls.append(pairs)
            return result
        dep.ResponsiveFilterBar=bar
        with patch.dict(sys.modules,{pkg.__name__:pkg,dep.__name__:dep}):
            spec=importlib.util.spec_from_file_location(pkg.__name__+".ui_case_filter_layout",path/"ui_case_filter_layout.py")
            mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
            widgets=[object(),object(),object(),Sort(),object()]
            sort=widgets[3]
            self.assertIs(mod.build_case_filter_bar(*widgets),result)
            self.assertEqual(len(calls),1)
            self.assertEqual([x[1] for x in calls[0]],widgets)
            self.assertEqual([x[0] for x in calls[0]],["Найти:","Категория:","Показать:","Порядок:","Группировать:"])
            self.assertEqual(sort.width,max(len(s)*7 for s in sort.items)+36)
            self.assertEqual(sort.selection,1)
            self.assertNotIn(pkg.__name__+".ui_main",sys.modules)


if __name__=="__main__":
    unittest.main()
