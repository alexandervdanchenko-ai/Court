"""Pure Mac Standard theme regression with fake Qt/app; no profile or GUI."""
import sys
import types
import unittest
from unittest.mock import patch

from courtmon import theme


class FakeStyle:
    def __init__(self,name):
        self.name=name

    def objectName(self):
        return self.name


class FakeApp:
    def __init__(self, *, platform="cocoa", style="fusion", font=("old",10)):
        self._platform=platform
        self._style=FakeStyle(style)
        self._font=font
        self.calls=[]

    def platformName(self):
        return self._platform

    def style(self):
        return self._style

    def font(self):
        return self._font

    def setStyleSheet(self,value):
        self.calls.append(("stylesheet",value))

    def setStyle(self,value):
        self.calls.append(("style",value))
        self._style=FakeStyle(value)
        return self._style

    def setFont(self,value):
        self.calls.append(("font",value))
        self._font=value


class StandardThemeTests(unittest.TestCase):
    def setUp(self):
        self.old_current=theme._current
        self.addCleanup(setattr,theme,"_current",self.old_current)
        self.system_font=("system",13)
        self.calls=[]

    def run_standard(self,app,platform,keys):
        root=types.ModuleType("PySide6")
        gui=types.ModuleType("PySide6.QtGui")
        widgets=types.ModuleType("PySide6.QtWidgets")
        calls=self.calls
        font=self.system_font

        class FontDatabase:
            class SystemFont:
                GeneralFont="general"

            @staticmethod
            def systemFont(kind):
                calls.append(("systemFont",kind))
                return font

        class StyleFactory:
            @staticmethod
            def keys():
                calls.append(("keys",))
                return keys

        gui.QFont=lambda family,size: (family,size)
        gui.QFontDatabase=FontDatabase
        widgets.QStyleFactory=StyleFactory
        with patch.dict(sys.modules,{"PySide6":root,"PySide6.QtGui":gui,
                                     "PySide6.QtWidgets":widgets}), \
             patch.object(sys,"platform",platform):
            theme.apply(app,"standard")
        self.assertEqual(theme.current(),"standard")

    def test_mac_cocoa_restores_native_style_and_system_font(self):
        app=FakeApp()
        self.run_standard(app,"darwin",["Fusion","macOS"])
        self.assertEqual(app.calls,[("stylesheet",""),("style","macos"),("font",self.system_font)])
        self.assertEqual(self.calls,[("keys",),("systemFont","general")])

    def test_mac_native_style_and_system_font_not_reinstalled(self):
        app=FakeApp(style="macos",font=self.system_font)
        self.run_standard(app,"darwin",["macos"])
        self.assertEqual(app.calls,[("stylesheet","")])
        self.assertEqual(self.calls,[("systemFont","general")])

    def test_mac_missing_plugin_preserves_style_with_system_font(self):
        app=FakeApp()
        self.run_standard(app,"darwin",["Fusion","Windows"])
        self.assertEqual(app.calls,[("stylesheet",""),("font",self.system_font)])
        self.assertEqual(self.calls,[("keys",),("systemFont","general")])

    def test_mac_offscreen_does_not_force_cocoa_style(self):
        app=FakeApp(platform="offscreen")
        self.run_standard(app,"darwin",["macOS","Fusion"])
        self.assertEqual(app.calls,[("stylesheet",""),("font",self.system_font)])
        self.assertEqual(self.calls,[("systemFont","general")])

    def test_other_platforms_keep_exact_previous_standard_behavior(self):
        for platform in ("win32","linux"):
            with self.subTest(platform=platform):
                app=FakeApp()
                self.calls.clear()
                self.run_standard(app,platform,["macOS"])
                self.assertEqual(app.calls,[("stylesheet",""),("font",("Segoe UI",10))])
                self.assertEqual(self.calls,[])


if __name__=="__main__":
    unittest.main()
