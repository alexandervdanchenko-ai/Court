"""Synthetic Qt regression: ABC ownership must not disable generic wrapping elsewhere."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPushButton, QVBoxLayout, QWidget
from courtmon.ui_common import FlowLayout, wrap_rows


class DesktopWrapPreservation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_explicit_preserve_keeps_box_layout_and_wraps_other_rows(self):
        root = QWidget()
        vertical = QVBoxLayout(root)
        rows = []
        for _ in range(2):
            child = QWidget(root)
            row = QHBoxLayout(child)
            row.addWidget(QPushButton("fixture"))
            vertical.addWidget(child)
            rows.append((child, row))
        kept, ordinary = rows
        wrap_rows(root, min_width=0, preserve=(kept[1],))
        self.assertIs(kept[0].layout(), kept[1])
        self.assertIsInstance(ordinary[0].layout(), FlowLayout)

    def test_default_preserve_is_empty(self):
        root = QWidget()
        layout = QHBoxLayout(root)
        layout.addWidget(QPushButton("fixture"))
        wrap_rows(root, min_width=0)
        self.assertIsInstance(root.layout(), FlowLayout)


if __name__ == "__main__":
    unittest.main()
