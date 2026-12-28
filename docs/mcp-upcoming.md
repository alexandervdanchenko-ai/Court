# CourtMonitor MCP · upcoming

Коммерческая версия. Требуется разрешение на чтение сведений о делах. Сводка по всем доступным делам включает ближайшее заседание каждого дела в выбранном периоде и открытые сроки, включая просроченные. Параметр days по умолчанию равен 14. Целые значения ограничиваются диапазоном 1–365.

Сервер возвращает до 200 заседаний и до 200 сроков отдельно. Если в любом списке 200 записей, возможны пропуски. Поле `may_be_truncated` появляется только при достижении лимита и перечисляет такие списки (`hearings`, `deadlines`). Оно не подтверждает пропуск. Следующей страницы нет. Сверьте полный перечень в программе.

## English

Commercial edition. Requires case metadata access. The summary covers each available case’s next hearing within the period and open deadlines, including overdue ones. The default is 14 days. Integer values are clamped to 1–365.

The server returns up to 200 hearings and 200 deadlines separately. A list of 200 may omit additional entries. The optional `may_be_truncated` field lists only those arrays at the cap (`hearings`, `deadlines`) and is absent below the cap. It does not confirm omissions. There is no next page. Check the full list in CourtMonitor.
