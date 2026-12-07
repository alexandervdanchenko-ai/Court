"""Выгрузка реестра дел и журнала изменений в Excel."""
from pathlib import Path

# openpyxl загружается при первой выгрузке (план 2.3, Н15, W4-B)

FONT = "Times New Roman"


def _sheet(wb, title, headers, rows, widths):
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    thin = Side(style="thin", color="999999")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    ws = wb.create_sheet(title)
    ws.append(headers)
    for r in rows:
        ws.append(list(r))
    for c in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=c)
        cell.font = Font(name=FONT, bold=True, size=11)
        cell.fill = PatternFill("solid", fgColor="D9E1F2")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(c)].width = widths[c - 1]
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row, max_col=len(headers)):
        for cell in row:
            cell.border = border
            if cell.row > 1:
                cell.font = Font(name=FONT, size=11)
                cell.alignment = Alignment(vertical="top", wrap_text=True)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    return ws


def export(db, path: Path):
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    cases = db.cases()
    from .display import defendant, short_org
    status = {"ok": "в порядке", "partial": "не полностью", "error": "сбой"}
    _sheet(
        wb, "Реестр дел",
        ["№", "Доверитель", "Ответчик", "Суд", "Номер дела", "УИД", "Категория", "Инстанция",
         "Процессуальный статус", "Состояние", "Поступило", "Рассмотрено", "Результат", "Стороны",
         "Ближайшее заседание", "Примечания", "Ссылка", "Последняя проверка", "Итог проверки"],
        [(i + 1, c["client"], short_org(c["opponent"] or defendant(c["parties"])), c["court_name"], c["number"], c["uid"],
          c["category"], c["instance"], c["status"], c["state"], c["entry_date"], c["decision_date"], c["result"],
          c["parties"], c["next_hearing"], c["notes"], c["url"], c["last_checked"],
          status.get(c["check_status"] or "", "") + (f": {c['check_error']}" if c["check_error"] else ""))
         for i, c in enumerate(cases)],
        [5, 24, 24, 30, 16, 26, 22, 16, 20, 16, 12, 12, 36, 36, 18, 36, 30, 18, 30],
    )
    upcoming = [c for c in cases if c["next_hearing"]]
    _sheet(
        wb, "Ближайшие заседания",
        ["Дата и время", "Суд", "Номер дела", "Доверитель", "Статус"],
        [(c["next_hearing"], c["court_name"], c["number"], c["client"], c["status"]) for c in upcoming],
        [18, 34, 18, 26, 20],
    )
    _sheet(
        wb, "Журнал изменений",
        ["Дата выявления", "Суд", "Номер дела", "Доверитель", "Вид изменения", "Что изменилось"],
        [(ch["detected_at"], ch["court_name"], ch["number"], ch["client"], ch["kind"] if "kind" in ch.keys() else "",
          ch["description"]) for ch in db.changes()],
        [18, 34, 18, 26, 22, 60],
    )
    from .author import COMPANY, COPYRIGHT, CREDIT
    wb.properties.creator = "Мониторинг судебных дел (CourtMonitor)"
    wb.properties.description = f"{CREDIT}. {COPYRIGHT}"
    try:
        wb.properties.company = COMPANY      # есть не во всех версиях openpyxl
    except Exception:  # noqa
        pass
    wb.save(str(path))
