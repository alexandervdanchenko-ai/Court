"""Actual public registry GUI component smoke, synthetic field content only.

No main.py, service, DB, profile, credentials, network, startup gate or demo.
Run only within independently reviewed disposable macOS fixture environment.
"""
import unittest
from PySide6.QtWidgets import QApplication, QComboBox
from courtmon.constants import CATEGORIES, PLATFORMS
from courtmon.display import short_category, natural_key
from courtmon.ui_responsive_filters import ResponsiveFilterBar


class ActualRegistryComponentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication(["CourtMonitorRegistryComponentFixture"])

    def test_existing_display_rules(self):
        self.assertEqual(short_category(CATEGORIES[0]),"ГПК")
        self.assertEqual(sorted(["10","2"],key=natural_key),["2","10"])

    def test_actual_filter_keeps_controls_and_values(self):
        category=QComboBox()
        category.addItems(CATEGORIES)
        platform=QComboBox()
        platform.addItems(list(PLATFORMS.values()))
        bar=ResponsiveFilterBar((("Категория:",category),("Платформа:",platform)))
        self.addCleanup(bar.close)
        self.assertEqual(bar.objectName(),"responsiveCaseFilters")
        self.assertEqual(len(bar.groups),2)
        self.assertEqual(category.accessibleName(),"Категория")
        self.assertEqual(platform.accessibleName(),"Платформа")
        category.setCurrentIndex(1)
        self.assertIn(CATEGORIES[1],category.toolTip())
        original_ids=[id(g) for g in bar.groups]
        layout=bar.layout()
        wide=max(layout.sizeHint().width(),layout.minimumSize().width()*4)
        narrow=layout.minimumSize().width()
        margins=layout.contentsMargins()
        available=narrow-margins.left()-margins.right()
        intended=[min(available,max(layout.itemAt(i).minimumSize().width(),
                                    layout.itemAt(i).sizeHint().width())) for i in range(2)]
        self.assertGreater(available,0)
        self.assertGreater(sum(intended)+layout.spacing(),available)
        self.assertGreater(layout.heightForWidth(narrow),layout.heightForWidth(wide))

        def place(width):
            bar.resize(width,layout.heightForWidth(width))
            layout.invalidate()
            self.app.processEvents()
            layout.activate()
            self.app.processEvents()
            self.assertEqual(bar.width(),width)
            bounds=bar.rect().adjusted(margins.left(),margins.top(),
                                       -margins.right(),-margins.bottom())
            rects=[g.geometry() for g in bar.groups]
            for group,rect,control in zip(bar.groups,rects,(category,platform)):
                self.assertTrue(group.isVisible() and control.isVisible())
                self.assertGreater(rect.width(),0)
                self.assertGreater(rect.height(),0)
                self.assertTrue(bounds.contains(rect))
                self.assertTrue(group.rect().contains(control.geometry()))
                self.assertGreater(control.width(),0)
            self.assertFalse(rects[0].intersects(rects[1]))
            return rects

        bar.resize(wide,layout.heightForWidth(wide))
        bar.show()
        self.app.processEvents()
        wide_rects=place(wide)
        self.assertEqual(wide_rects[0].top(),wide_rects[1].top())
        self.assertLess(wide_rects[0].right(),wide_rects[1].left())
        narrow_rects=place(narrow)
        self.assertEqual(narrow_rects[0].left(),narrow_rects[1].left())
        self.assertLess(narrow_rects[0].bottom(),narrow_rects[1].top())
        self.assertEqual([id(g) for g in bar.groups],original_ids)
        self.assertEqual(category.currentIndex(),1)
        self.assertEqual(category.count(),len(CATEGORIES))
        self.assertEqual(platform.count(),len(PLATFORMS))


if __name__=="__main__":
    unittest.main()
