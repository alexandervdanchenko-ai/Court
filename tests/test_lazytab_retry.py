"""Вкладка с отложенным созданием: сбой фабрики не ломает вкладку навсегда, следующее открытие повторяет попытку."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtWidgets import QApplication, QWidget

from courtmon.ui_main import LazyTab


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_retry_after_failure(app):
    calls = {"n": 0}

    def factory():
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError(448, "untrusted mount point")
        return QWidget()

    t = LazyTab(factory)
    with pytest.raises(OSError):
        t.build()
    assert t.inner is None and t._err is not None and "448" in t._err.text()
    w = t.build()
    assert w is not None and t.inner is w and t._err is None and calls["n"] == 2
    assert t.build() is w and calls["n"] == 2
