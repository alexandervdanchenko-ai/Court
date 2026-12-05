"""Подпроцесс замера: окно программы на пустой базе (COURTMON_HOME во временной папке), с preload() или без него.

Повторяет порядок запуска main.main() без проверки «программа уже запущена», переноса рабочей папки, обновления и
канала команд: QApplication, значок, журнал действий, [preload()], база, оформление, MainWindow, показ окна.
Через заданные секунды после показа окна печатает «CHECK <секунды>» (по умолчанию 8 - как в разделе 2.1 плана),
после последней точки ждёт закрытия stdin и завершается без ожидания фоновых потоков.

С --cycles N (тест повторяемой нагрузки, раздел 9.2): через 3 секунды после показа окна выполняет N циклов
«обновить реестр дел, пройти по всем вкладкам»; после каждого цикла печатает «CHECK c<номер>» и ждёт строку
подтверждения в stdin (замеряющий процесс снимает USS между циклами)."""
import json
import os
import sys


def main():
    args = sys.argv[1:]
    preload = "--preload" in args
    marks = [8.0]
    cycles = int(args[args.index("--cycles") + 1]) if "--cycles" in args else 0
    if "--at" in args:
        marks = [float(x) for x in args[args.index("--at") + 1].split(",") if x.strip()]
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication
    app = QApplication([sys.argv[0]])
    app.setApplicationName("Мониторинг судебных дел")
    app.setFont(QFont("Segoe UI", 10))
    from courtmon import icons
    app.setWindowIcon(icons.app_icon())
    from courtmon.paths import app_dir, db_path
    from courtmon import actionlog
    actionlog.setup(app_dir())
    actionlog.install_qt(app)
    if preload:
        from courtmon.preload import preload as _preload
        _preload()
    from courtmon.db import Database
    from courtmon.ui_main import MainWindow
    from courtmon import theme
    from courtmon.service import setting
    db = Database(db_path())
    # как в main.main(): на новой базе основное оформление - «Бордо с графитом»
    if not db.get_setting("theme_burgundy_switched", "") and db.get_setting("theme", "") in ("", "brand", "navy"):
        db.set_setting("theme", "burgundy")
    db.set_setting("theme_burgundy_switched", "1")
    theme.apply(app, setting(db, "theme"))
    app.setQuitOnLastWindowClosed(False)
    w = MainWindow(db)
    w.show_normal()
    print("INFO " + json.dumps({"preload": preload, "modules": len(sys.modules), "theme": setting(db, "theme"),
                                "theme_applied": True, "cycles": cycles}), flush=True)

    def check(sec, last):
        print(f"CHECK {sec:g}", flush=True)
        if last:
            QTimer.singleShot(0, finish)

    def finish():
        try:
            sys.stdin.read()                # ждать, пока замеряющий процесс снимет метрики
        finally:
            os._exit(0)                     # фоновые потоки программы не ждём
    def run_cycles():
        from PySide6.QtWidgets import QApplication as _A
        for i in range(cycles):
            w.cases_tab.refresh()
            for t in range(w.tabs.count()):
                w.tabs.setCurrentIndex(t)
                _A.processEvents()
            w.tabs.setCurrentIndex(0)
            _A.processEvents()
            print(f"CHECK c{i}", flush=True)
            if not sys.stdin.readline():    # подтверждение замера
                break
        finish()
    if cycles:
        QTimer.singleShot(3000, run_cycles)
        marks = []
    for i, sec in enumerate(sorted(marks)):
        QTimer.singleShot(int(sec * 1000), lambda s=sec, last=(i == len(marks) - 1): check(s, last))
    app.exec()


if __name__ == "__main__":
    main()
