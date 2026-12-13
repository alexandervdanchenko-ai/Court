# Подключение Kimi Work / Kimi Code к CourtMonitor (локально, 2026-12-14)

## Задача

Kimi Work (десктопное приложение) и Kimi Code читают файл настроек MCP `mcp.json`
(пользовательский уровень: `$KIMI_CODE_HOME/mcp.json` или `~/.kimi-code/mcp.json`).
Через него Kimi получает оба коннектора программы - court-monitor и ego-browser -
без публикации наружу и без OAuth: всё работает на 127.0.0.1 этого компьютера.

Транспорт - HTTP, а не stdio: у Kimi на Windows были сбои stdio-подключений MCP,
локальный HTTP надёжнее, а порт закрыт для внешних подключений (127.0.0.1).

## Как это устроено

- `--mcp-http-all` (courtmon/mcp_http.py, main_http_both): один процесс поднимает
  оба коннектора на фиксированных портах 127.0.0.1 - court-monitor 8765,
  ego-browser 8766 (порта меняются переменными COURTMON_MCP_PORT /
  COURTMON_MCP_EGO_PORT). Адрес и ключ записываются в файл состояния
  `mcp-http.json` рабочей папки: {"token": ..., "servers": {...}}.
- `--kimi-mcp` (courtmon/kimi_mcp.py): пишет в `mcp.json` Kimi две записи -
  url `http://127.0.0.1:<порт>/mcp` и заголовок `Authorization: Bearer <токен>`
  из `mcp-http.json`. Функции `install`/`uninstall`/`status`/`check(repair=)`
  повторяют интерфейс courtmon/claude_desktop.py; чужие записи файла не трогают,
  перед перезаписью делается `.bak`.
- Инструменты исполняются тем же движком, что stdio-коннекторы
  (courtmon/mcp_http._http_once поверх courtmon/mcp_server.handle).

## Установка (пользователь)

1. Код из PR слить в main, обновить локальную копию, собрать программу
   (новые ключи появятся в CourtMonitor.exe).
2. Записать настройки Kimi:

   ```
   CourtMonitor.exe --kimi-mcp
   ```

3. Запустить коннекторы (один фоновый процесс):

   ```
   CourtMonitor.exe --mcp-http-all
   ```

   (можно поставить в планировщик Windows или ярлык в автозагрузку;
   журнал - mcp-http.log рабочей папки).
4. Перезапустить Kimi Work (или начать новый сеанс Kimi Code). В Kimi Code
   статус подключения - команда `/mcp`.
5. Проверка:

   ```
   curl http://127.0.0.1:8765/mcp -H "Authorization: Bearer <токен из mcp-http.json>"
   ```

   GET возвращает подсказку с именем сервера.

## Снятие

Отдельного ключа удаления нет: вызовите `courtmon.kimi_mcp.uninstall()` из Python
или удалите записи court-monitor и ego-browser из `mcp.json` вручную. Сторонние
записи файла не затрагиваются.

## Для облачного Kimi (веб-чат)

Локальный путь не подходит: веб-принимает только удалённые MCP с OAuth.
Для него предназначена пара «ретранслятор + туннель» -
tools/kimi-relay/server.py + ключ `--mcp-tunnel`
(см. docs/proposals/2026-12-13_kimi_mcp_relay.md).

## Совместимость

- Новые ключи не пересекаются с существующими; без них поведение не меняется.
- Формат `mcp-http.json` расширен ключом `servers`; прежнее поведение
  (только `token`) сохраняется.
- Без запущенного `--mcp-http-all` Kimi покажет серверы недоступными;
  записи в `mcp.json` остаются корректными - достаточно запустить процесс.
