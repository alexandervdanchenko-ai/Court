"""Журнал действий и отчёты об ошибках."""
import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_report_contains_error_and_actions(tmp_path):
    from courtmon import actionlog
    actionlog.setup(tmp_path)
    actionlog.record("Кнопка: «Проверить все»")
    actionlog.record("Токен bot1234567890:AAFZxzmSkWmIzQHs5qVbSdmuljIz2nU2vAs")
    try:
        {}["нет"]
    except KeyError as ex:
        path = actionlog.write_report(type(ex), ex, ex.__traceback__)
    text = path.read_text(encoding="utf-8")
    assert "KeyError" in text and "Место: test_actionlog.py" in text
    assert "Кнопка: «Проверить все»" in text and "AAFZ" not in text          # токены скрываются
    assert (tmp_path / "Журнал действий.log").exists()
    actionlog.shutdown()
    assert not (tmp_path / "аварийное завершение.tmp").exists()


def test_background_error_report(tmp_path):
    from courtmon import actionlog
    actionlog.setup(tmp_path)

    def boom():
        raise RuntimeError("сбой в фоне")
    t = threading.Thread(target=boom, name="проверка"); t.start(); t.join()
    reports = list((tmp_path / "Отчёты об ошибках").glob("Ошибка *.txt"))
    assert reports and "сбой в фоне" in reports[0].read_text(encoding="utf-8")
    actionlog.shutdown()


def test_previous_crash_detected(tmp_path):
    from courtmon import actionlog
    (tmp_path / "Журнал действий.log").write_text("2026-09-26 19:00:00  Вкладка: Сроки\n", encoding="utf-8")
    (tmp_path / "аварийное завершение.tmp").write_text("Fatal Python error: Segmentation fault\n", encoding="utf-8")
    path = actionlog.setup(tmp_path)
    text = open(path, encoding="utf-8").read()
    assert "аварийно" in text.lower() and "Segmentation fault" in text and "Вкладка: Сроки" in text
    actionlog.shutdown()


def test_clicks_recorded(tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QVBoxLayout, QWidget
    from courtmon import actionlog
    app = QApplication.instance() or QApplication([])
    actionlog.setup(tmp_path)
    actionlog.install_qt(app)
    w = QWidget(); w.setWindowTitle("Проба"); lay = QVBoxLayout(w)
    b = QPushButton("Сохранить настройки"); e = QLineEdit(); lay.addWidget(b); lay.addWidget(e)
    w.show(); app.processEvents()
    QTest.mouseClick(b, Qt.LeftButton)
    QTest.keyClicks(e, "secret password")
    app.processEvents()
    acts = "\n".join(actionlog.recent())
    assert "Кнопка: «Сохранить настройки» [Проба]" in acts
    assert "secret" not in acts                                           # набираемый текст не записывается
    w.close()
    actionlog.shutdown()
