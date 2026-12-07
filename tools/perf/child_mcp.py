"""Подпроцесс замера: сервер MCP (импорт courtmon.mcp_server) с preload(include_ui=False) или без него.

Запускается из perfkit.run_child: печатает «INFO {...}» (загружен ли PySide6) и «CHECK ready», затем ждёт закрытия
stdin замеряющим процессом. Рабочая папка задаётся COURTMON_HOME (пустая временная папка).
С --s14 после подтверждения замера «ready» (строка в stdin) выполняет шесть вызовов сценария С14 и печатает
«CHECK s14» (W6-A, сводный замер)."""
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
    if "--s14" in sys.argv:
        sys.stdin.readline()                # подтверждение замера «ready»: вызовы - только после него
        _s14()
        print("CHECK s14", flush=True)
    sys.stdin.read()                        # ждать, пока замеряющий процесс снимет метрики


S14_CALLS = (("list_cases", {}), ("get_case", None), ("upcoming", {}),
             ("search_files", {"query": "решение", "time_budget": 5}), ("app_status", {"check_latest": False}),
             ("consultant_status", {}))


def _s14():
    """Сценарий С14 плана (8.5): шесть типовых вызовов инструментов на базе с одним делом (как
    tests/test_w4c_mcp_lazy.py), через тот же обработчик, что и в работающем сервере (mcp_server.handle).
    Ошибка отдельного инструмента не прерывает сценарий: она попадает в INFO."""
    import courtmon.mcp_server as M
    from courtmon.db import Database
    from courtmon.paths import db_path
    db = Database(db_path())
    row = db.conn.execute("SELECT id FROM courts WHERE name LIKE 'Люберецкий%' LIMIT 1").fetchone()
    case = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-13803/2026", "client": "Сидоров",
                         "court_id": row[0] if row else None, "next_hearing": "2099-01-10 11:00", "monitored": 0})
    db.conn.commit()
    errors = {}
    for name, args in S14_CALLS:
        args = {"case_id": case} if args is None else args
        try:
            out = M.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                            "params": {"name": name, "arguments": args}}, lambda: db)
            if (out or {}).get("result", {}).get("isError") or (out or {}).get("error"):
                errors[name] = str(out)[:200]
        except Exception as ex:  # noqa - замер продолжается, ошибка записывается
            errors[name] = repr(ex)[:200]
    heavy = sorted(h for h in ("requests", "bs4", "lxml", "PySide6", "openpyxl", "pypdf", "grpc")
                   if any(m == h or m.startswith(h + ".") for m in sys.modules))
    print("INFO " + json.dumps({"s14_errors": errors, "s14_heavy": heavy, "s14_modules": len(sys.modules)},
                               ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
