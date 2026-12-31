import importlib
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


class FilterBarTest(unittest.TestCase):
    def test_compact_existing_controls(self):
        self.assertEqual(os.environ.get("QT_QPA_PLATFORM"), "offscreen")
        from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit
        app = QApplication.instance() or QApplication([])
        self.assertEqual(app.platformName(), "offscreen")
        pkg = types.ModuleType("_filter_lab")
        pkg.__path__ = [str(Path(__file__).resolve().parents[1] / "courtmon")]
        with patch.dict(sys.modules, {pkg.__name__: pkg}):
            layout = importlib.import_module("_filter_lab.ui_case_filter_layout")
            bars = importlib.import_module("_filter_lab.ui_responsive_filters")
            ctor = bars.ResponsiveFilterBar
            edit = QLineEdit()
            boxes = [QComboBox() for _ in range(4)]
            sort = boxes[2]
            sort.addItems(["A", "Synthetic sort option"])
            sort.setCurrentIndex(1)
            changes = []
            edit.textChanged.connect(changes.append)
            for box in boxes:
                box.currentIndexChanged.connect(changes.append)
            width = max(sort.fontMetrics().horizontalAdvance(sort.itemText(i))
                        for i in range(sort.count())) + 36
            with patch.object(bars, "ResponsiveFilterBar", wraps=ctor) as spy:
                bar = layout.build_case_filter_bar(edit, *boxes)
            self.assertIsInstance(bar, ctor)
            spy.assert_called_once()
            pairs = spy.call_args.args[0]
            self.assertEqual([id(w) for _, w in pairs], [id(w) for w in [edit, *boxes]])
            self.assertEqual(sort.minimumWidth(), width)
            self.assertEqual(sort.currentIndex(), 1)
            self.assertEqual(changes, [])
            self.assertNotIn("_filter_lab.ui_main", sys.modules)
            bar.close()


if __name__ == "__main__":
    unittest.main()
