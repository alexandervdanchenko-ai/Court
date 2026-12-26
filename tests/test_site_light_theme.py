"""Native synthetic approved concept 02 palette and scoped cabinet checks."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFontDatabase, QFontInfo, QTextLayout
from PySide6.QtWidgets import QApplication, QFrame, QLineEdit, QPushButton, QVBoxLayout, QWidget
from courtmon import theme
from courtmon.ui_cabinet_layout import apply_cabinet_style
from courtmon.ui_control_style import FLUENT_LIGHT, SITE_LIGHT, SITE_TOKENS, site_font_family


def luminance(value):
    rgb = QColor(value).getRgbF()[:3]
    values = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in rgb]
    return sum(a * b for a, b in zip(values, (.2126, .7152, .0722)))


def contrast(a, b):
    low, high = sorted((luminance(a), luminance(b)))
    return (high + .05) / (low + .05)


class SiteThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_palette_contrast_and_legacy(self):
        palette = theme._palette(SITE_LIGHT["pal"])
        self.assertEqual(theme.THEMES["courtmonitor_light"], SITE_LIGHT)
        self.assertEqual(theme.THEMES["fluent_light"], FLUENT_LIGHT)
        self.assertEqual(FLUENT_LIGHT["pal"]["accent"], "#5B3980")
        self.assertEqual(palette["accent"], "#5B3980")
        self.assertEqual(palette["canvas"], "#F5F5F7")
        self.assertEqual(palette["pane"], "#EDEDF0")
        self.assertEqual(palette["accentTint"], "#EEE9F4")
        self.assertEqual(palette["okTint"], "#E9F5ED")
        self.assertEqual(palette["field"], "#F4F4F6")
        for a,b in (("text","canvas"),("text2","surface"),("muted","surface"),
                    ("onAccent","accent"),("onAccent","accentHover"),
                    ("accentText","accentTint"),("warningText","warningTint"),
                    ("dangerText","dangerTint"),("okText","okTint")):
            with self.subTest(a=a,b=b):
                self.assertGreaterEqual(contrast(palette[a],palette[b]),4.5)
        for a,b in (("inputBorder","surface"),("focus","surface")):
            self.assertGreaterEqual(contrast(palette[a],palette[b]),3.0)

    def test_native_theme_and_scoped_cabinet(self):
        with patch.object(theme, "_brand_images", side_effect=RuntimeError("fixture: no disk icons")):
            theme.apply(self.app, "courtmonitor_light")
        self.assertEqual(theme.current(), "courtmonitor_light")
        chosen = site_font_family()
        self.assertEqual(QFontInfo(self.app.font()).family(), chosen)
        self.assertIn(QFontDatabase.WritingSystem.Cyrillic,QFontDatabase.writingSystems(chosen))
        text = QTextLayout("Судебное дело Ёё", self.app.font())
        text.beginLayout()
        text.createLine().setLineWidth(1000)
        text.endLayout()
        runs = text.glyphRuns()
        self.assertTrue(runs)
        for run in runs:
            self.assertEqual(run.rawFont().familyName(), chosen)
            self.assertTrue(all(index > 0 for index in run.glyphIndexes()))
        root=QWidget(); layout=QVBoxLayout(root)
        primary=QPushButton("Продлить"); primary.setProperty("class","primary")
        field=QLineEdit("Судебное дело"); layout.addWidget(primary);layout.addWidget(field)
        root.resize(360,150);root.show(); self.app.processEvents()
        image=primary.grab().toImage()
        self.assertEqual(image.pixelColor(10,image.height()//2).name().upper(), SITE_TOKENS["accent"])
        self.assertGreaterEqual(primary.height(),30)
        self.assertGreaterEqual(field.height(),30)
        self.assertLess(primary.minimumSizeHint().width(), root.width())
        style=self.app.styleSheet()
        pane=QWidget(); lay=QVBoxLayout(pane)
        button=QPushButton("Оплатить"); button.setProperty("cabinetPrimary",True)
        edit=QLineEdit("Судебное дело");lay.addWidget(button);lay.addWidget(edit)
        apply_cabinet_style(pane,"fixtureCabinet");pane.resize(360,150);pane.show();self.app.processEvents()
        pane_image=button.grab().toImage()
        self.assertEqual(pane_image.pixelColor(10,pane_image.height()//2).name().upper(),SITE_TOKENS["accent"])
        self.assertEqual(self.app.styleSheet(),style)
        self.assertEqual(QFontInfo(edit.font()).family(),chosen)
        self.assertLess(button.minimumSizeHint().width(),pane.width())
        pane.close();root.close()


if __name__=="__main__":
    unittest.main()
