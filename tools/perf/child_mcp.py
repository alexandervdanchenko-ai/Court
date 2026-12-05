"""Подпроцесс замера: сервер MCP (импорт courtmon.mcp_server) с preload(include_ui=False) или без него.

Запускается из perfkit.run_child: печатает «INFO {...}» (загружен ли PySide6) и «CHECK ready», затем ждёт закрытия
stdin замеряющим процессом. Рабочая папка задаётся COURTMON_HOME (пустая временная папка)."""
import json
import sys


def main():
    preload = "--preload" in sys.argv
    import courtmon.mcp_server  # noqa: F401
    if preload:
        from courtmon.preload import preload as _preload
        _preload(include_ui=False)          # как в mcp_server.main()
    mods = sorted(m for m in sys.modules if m == "PySide6" or m.startswith("PySide6."))
    print("INFO " + json.dumps({"preload": preload, "pyside6": bool(mods), "pyside6_modules": mods[:20],
                                "modules": len(sys.modules)}), flush=True)
    print("CHECK ready", flush=True)
    sys.stdin.read()                        # ждать, пока замеряющий процесс снимет метрики


if __name__ == "__main__":
    main()
