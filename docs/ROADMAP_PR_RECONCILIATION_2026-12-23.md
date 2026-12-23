# Сверка прежних планов и PR CourtMonitor — 23.12.2026

Не выпуск. Аудит по фактическим объектам GitHub, а не по названиям PR. Зафиксированные ветки: `main` cc95eff4374c81568424e51276fd373484556cd5; `develop/personal` cdfb6ec1377620f088e73332022038b9fafe9cb4; `develop/commercial` 46e9f34e8eb676d3ad7ba7e835ee2112081faece; `review/personal-functional-convergence` 190ffe374011c1d731543af4f8f2a230d7d01dc1; `review/audit-commercial-integrated` 831cea83faaa21fb34ce21e3ee7376417387e29f; `experiment/android-local-domain-extensions` 470d84020a2baf985a32c949b59368c0f4c5de67. Другие агенты могут уже создать следующие ветки; таблица относится только к указанным объектам.

## PR: физическое наличие исходного кода

Сверены все страницы изменённых файлов PR #38–95, в том числе 182 файла #50, 313 файлов #95. В таблице каждая тройка — **точное совпадение blob SHA / существующий, но отличающийся blob / отсутствующий путь**. Запланированное удаление засчитывается как точное, когда путь отсутствует. Исключены `docs/**` и Markdown, остались исходники, тесты, конфигурации, ресурсы. Отличающийся blob не является доказательством ни реализации, ни потери функции: возможны переписывание/дальнейшее исправление/конфликт. Наличие теста не означает, что он запущен. Для #43 изменён только документ.

| PR | Фактическое состояние / база | HEAD | Кодовых путей | main | personal | commercial | Android |
|---|---|---|---:|---|---|---|---|
| [#38](https://github.com/alexandervdanchenko-ai/Court/pull/38) | open, main | fd80b59 | 10 | 0/2/8 | 0/2/8 | 0/2/8 | 0/2/8 |
| [#40](https://github.com/alexandervdanchenko-ai/Court/pull/40) | open, main | 86e02b7 | 9 | 0/4/5 | 0/4/5 | 0/5/4 | 0/5/4 |
| [#42](https://github.com/alexandervdanchenko-ai/Court/pull/42) | open, main | ddd5cca | 11 | 0/5/6 | 0/5/6 | 0/6/5 | 0/6/5 |
| [#43](https://github.com/alexandervdanchenko-ai/Court/pull/43) | open, main | e6ee31a | 0 | 0/0/0 | 0/0/0 | 0/0/0 | 0/0/0 |
| [#44](https://github.com/alexandervdanchenko-ai/Court/pull/44) | merged → main | fab3d3e | 24 | 24/0/0 | 21/3/0 | 3/21/0 | 3/21/0 |
| [#45](https://github.com/alexandervdanchenko-ai/Court/pull/45) | merged → main | de112b1 | 2 | 2/0/0 | 2/0/0 | 2/0/0 | 2/0/0 |
| [#46](https://github.com/alexandervdanchenko-ai/Court/pull/46) | open, main | a3a27d6 | 9 | 0/6/3 | 0/6/3 | 1/8/0 | 1/8/0 |
| [#48](https://github.com/alexandervdanchenko-ai/Court/pull/48) | open, main | 06e061c | 16 | 0/7/9 | 0/7/9 | 2/14/0 | 2/14/0 |
| [#49](https://github.com/alexandervdanchenko-ai/Court/pull/49) | open, main | ad8a6b9 | 26 | 2/11/13 | 2/11/13 | 8/18/0 | 8/18/0 |
| [#50](https://github.com/alexandervdanchenko-ai/Court/pull/50) | open, main | 46e9f34 | 174 | 2/35/137 | 2/35/137 | 136/38/0 | 132/42/0 |
| [#51](https://github.com/alexandervdanchenko-ai/Court/pull/51) | merged → develop/commercial | bb964af | 30 | 0/13/17 | 0/13/17 | 8/22/0 | 8/22/0 |
| [#52](https://github.com/alexandervdanchenko-ai/Court/pull/52) | merged → develop/commercial | fe0c25d | 3 | 0/1/2 | 0/1/2 | 0/3/0 | 0/3/0 |
| [#53](https://github.com/alexandervdanchenko-ai/Court/pull/53) | open, develop/commercial | 40a2792 | 4 | 0/1/3 | 0/1/3 | 0/3/1 | 0/3/1 |
| [#54](https://github.com/alexandervdanchenko-ai/Court/pull/54) | open, feature/kad-monitoring | b79d06b | 4 | 0/3/1 | 0/3/1 | 0/4/0 | 0/4/0 |
| [#55](https://github.com/alexandervdanchenko-ai/Court/pull/55) | open, fix/audit-kad-local-analysis-hearing-date | 48d9d4b | 5 | 0/5/0 | 0/5/0 | 2/3/0 | 2/3/0 |
| [#56](https://github.com/alexandervdanchenko-ai/Court/pull/56) | open, main | bdbea4b | 3 | 0/3/0 | 0/3/0 | 0/3/0 | 0/3/0 |
| [#57](https://github.com/alexandervdanchenko-ai/Court/pull/57) | open, main | e7c4396 | 2 | 0/2/0 | 0/2/0 | 0/2/0 | 0/2/0 |
| [#58](https://github.com/alexandervdanchenko-ai/Court/pull/58) | open, fix/audit-dpapi-fail-closed | 7f2768f | 13 | 0/12/1 | 1/12/0 | 5/8/0 | 5/8/0 |
| [#59](https://github.com/alexandervdanchenko-ai/Court/pull/59) | open, develop/commercial | eb22362 | 6 | 0/3/3 | 0/3/3 | 0/6/0 | 0/6/0 |
| [#60](https://github.com/alexandervdanchenko-ai/Court/pull/60) | open, develop/commercial | c29eb56 | 5 | 0/4/1 | 0/4/1 | 1/4/0 | 1/4/0 |
| [#61](https://github.com/alexandervdanchenko-ai/Court/pull/61) | open, develop/commercial | 4ea77a9 | 3 | 0/3/0 | 0/3/0 | 0/3/0 | 0/3/0 |
| [#62](https://github.com/alexandervdanchenko-ai/Court/pull/62) | open, fix/audit-payment-atomic-credit | 93d8abc | 7 | 0/3/4 | 0/3/4 | 2/5/0 | 2/5/0 |
| [#63](https://github.com/alexandervdanchenko-ai/Court/pull/63) | open, develop/commercial | bb86c8b | 4 | 0/3/1 | 0/3/1 | 2/2/0 | 2/2/0 |
| [#64](https://github.com/alexandervdanchenko-ai/Court/pull/64) | open, develop/commercial | b7842e1 | 9 | 0/5/4 | 0/5/4 | 0/9/0 | 0/9/0 |
| [#65](https://github.com/alexandervdanchenko-ai/Court/pull/65) | open, develop/commercial | 5de602e | 21 | 0/11/10 | 0/11/10 | 6/15/0 | 6/15/0 |
| [#66](https://github.com/alexandervdanchenko-ai/Court/pull/66) | open, test/audit-commercial-security-integration | b48e4a4 | 15 | 0/14/1 | 1/14/0 | 5/10/0 | 5/10/0 |
| [#67](https://github.com/alexandervdanchenko-ai/Court/pull/67) | open, test/audit-commercial-security-integration-v2 | 584fd7c | 6 | 0/6/0 | 0/6/0 | 2/4/0 | 2/4/0 |
| [#68](https://github.com/alexandervdanchenko-ai/Court/pull/68) | open, fix/audit-mcp-web-license-gate | aa661ae | 3 | 0/3/0 | 0/3/0 | 1/2/0 | 1/2/0 |
| [#69](https://github.com/alexandervdanchenko-ai/Court/pull/69) | open, fix/audit-commercial-update-fail-closed | 5f2448c | 7 | 0/1/6 | 0/1/6 | 1/6/0 | 1/6/0 |
| [#70](https://github.com/alexandervdanchenko-ai/Court/pull/70) | open, fix/audit-signed-commercial-updates | 044f33e | 4 | 0/2/2 | 0/2/2 | 1/3/0 | 1/3/0 |
| [#71](https://github.com/alexandervdanchenko-ai/Court/pull/71) | open, feature/audit-personal-accounts | 5361ef8 | 4 | 0/2/2 | 0/2/2 | 0/4/0 | 0/4/0 |
| [#72](https://github.com/alexandervdanchenko-ai/Court/pull/72) | open, feature/audit-personal-desktop-lease | b7c39fa | 15 | 0/9/6 | 0/9/6 | 3/12/0 | 3/12/0 |
| [#73](https://github.com/alexandervdanchenko-ai/Court/pull/73) | open, feature/audit-personal-desktop-client | d94257a | 12 | 0/10/2 | 0/10/2 | 3/9/0 | 3/9/0 |
| [#74](https://github.com/alexandervdanchenko-ai/Court/pull/74) | open, fix/audit-desktop-safe-release | a3f5287 | 3 | 0/1/2 | 0/1/2 | 0/3/0 | 0/3/0 |
| [#75](https://github.com/alexandervdanchenko-ai/Court/pull/75) | open, feature/audit-personal-checkout | 4246c69 | 6 | 0/3/3 | 0/3/3 | 0/6/0 | 0/6/0 |
| [#76](https://github.com/alexandervdanchenko-ai/Court/pull/76) | open, fix/audit-checkout-rate-transport | 25c9721 | 9 | 0/4/5 | 0/4/5 | 1/8/0 | 1/8/0 |
| [#77](https://github.com/alexandervdanchenko-ai/Court/pull/77) | open, feature/audit-payment-reconciliation | fa13365 | 5 | 0/2/3 | 0/2/3 | 0/5/0 | 0/5/0 |
| [#78](https://github.com/alexandervdanchenko-ai/Court/pull/78) | open, feature/audit-personal-autorenew | 5a1b5c7 | 4 | 0/2/2 | 0/2/2 | 0/4/0 | 0/4/0 |
| [#79](https://github.com/alexandervdanchenko-ai/Court/pull/79) | open, fix/audit-server-concurrency | 0690107 | 8 | 0/2/6 | 0/2/6 | 5/3/0 | 5/3/0 |
| [#80](https://github.com/alexandervdanchenko-ai/Court/pull/80) | open, feature/audit-account-mailer | 6178f74 | 8 | 0/1/7 | 0/1/7 | 2/6/0 | 2/6/0 |
| [#81](https://github.com/alexandervdanchenko-ai/Court/pull/81) | open, feature/audit-browser-cabinet | 11d327e | 6 | 0/2/4 | 0/2/4 | 2/4/0 | 2/4/0 |
| [#82](https://github.com/alexandervdanchenko-ai/Court/pull/82) | open, feature/audit-support-reports | cc9844e | 7 | 0/2/5 | 0/2/5 | 0/7/0 | 0/7/0 |
| [#83](https://github.com/alexandervdanchenko-ai/Court/pull/83) | open, feature/audit-staff-dashboard | 562f388 | 6 | 0/1/5 | 0/1/5 | 2/4/0 | 2/4/0 |
| [#84](https://github.com/alexandervdanchenko-ai/Court/pull/84) | open, feature/audit-staff-mfa | 351b63b | 2 | 0/0/2 | 0/0/2 | 2/0/0 | 2/0/0 |
| [#85](https://github.com/alexandervdanchenko-ai/Court/pull/85) | open, feature/audit-client-report-transport | 3963124 | 3 | 0/1/2 | 0/1/2 | 1/2/0 | 1/2/0 |
| [#86](https://github.com/alexandervdanchenko-ai/Court/pull/86) | open, feature/audit-client-report-ui | 2bdf65f | 14 | 0/11/3 | 0/11/3 | 5/9/0 | 5/9/0 |
| [#87](https://github.com/alexandervdanchenko-ai/Court/pull/87) | open, feature/audit-commercial-install-scope | abfb244 | 2 | 0/0/2 | 0/0/2 | 2/0/0 | 2/0/0 |
| [#88](https://github.com/alexandervdanchenko-ai/Court/pull/88) | open, feature/audit-commercial-package-verification | d73fb43 | 5 | 0/3/2 | 0/3/2 | 0/5/0 | 0/5/0 |
| [#89](https://github.com/alexandervdanchenko-ai/Court/pull/89) | open, feature/audit-commercial-install-transaction | e0a87be | 4 | 0/2/2 | 0/2/2 | 0/4/0 | 0/4/0 |
| [#90](https://github.com/alexandervdanchenko-ai/Court/pull/90) | open, feature/audit-commercial-first-install | f30f2d0 | 5 | 0/0/5 | 0/0/5 | 1/4/0 | 1/4/0 |
| [#91](https://github.com/alexandervdanchenko-ai/Court/pull/91) | open, feature/audit-staff-report-import | 5b5301e | 4 | 0/1/3 | 0/1/3 | 0/4/0 | 0/4/0 |
| [#92](https://github.com/alexandervdanchenko-ai/Court/pull/92) | open, feature/audit-personal-relay-tokens | f543556 | 4 | 0/2/2 | 0/2/2 | 1/3/0 | 1/3/0 |
| [#93](https://github.com/alexandervdanchenko-ai/Court/pull/93) | open, feature/audit-commercial-mcp-permissions | 40e6be1 | 10 | 0/7/3 | 0/7/3 | 5/5/0 | 5/5/0 |
| [#94](https://github.com/alexandervdanchenko-ai/Court/pull/94) | open, feature/audit-commercial-ai-consent | 5eb39a2 | 10 | 0/6/4 | 0/6/4 | 3/7/0 | 3/7/0 |
| [#95](https://github.com/alexandervdanchenko-ai/Court/pull/95) | open, develop/commercial | 831cea8 | 276 | 0/108/168 | 6/112/158 | 276/0/0 | 264/12/0 |

Выводы:

- #44 и #45 реально merged в main. #51 и #52 merged **только** в develop/commercial. Присутствуют в коммерческом кандидате, но часть исходников изменена; не переносить старую фирменную модель в личную версию.
- #50 открыт и не слит в main; в коммерческом кандидате присутствуют все 174 кодовых пути, 136 точных, 38 отличаются. #53 содержит технический .noop, не отдельную функциональность.
- Все кодовые пути #54–94 присутствуют в 831cea8, но многие изменены. Это интеграционная ревью-ветка, а не доказанный объединённый выпуск. PR #95 открыт. Не сливать PR повторно вслепую: сравнить конкретный сценарий, тесты и поведение текущей ветки.
- #38: отсутствуют `kimi_mcp.py`, `mcp_ego.py`, `mcp_http.py`, `mcp_tunnel.py`, тесты Kimi/relay/EGO, сервер внешнего relay. Без отдельной модели разрешений нельзя восстанавливать произвольный DevTools/JS/внешний транспорт. 
- #40: отсутствуют `captcha_browser.py` и прежние три теста captcha/fetch intercept; актуальная ветка содержит иные обработчики. Снять прежние тестовые сценарии и перенести выборочно, без автоматического обхода проверки или отправки материалов наружу.
- #42: отсутствуют `captcha_browser.py` и 4 старых теста в коммерческом кандидате; #45 и #46 представляют более новый центр и его интеграцию. Текущие ошибки/уведомления/ручной сценарий следует сравнивать по поведению, не возвращать старый модуль без анализа.

### Ранние PR оптимизации

- [#13](https://github.com/alexandervdanchenko-ai/Court/pull/13): merged → main (merge df95252); 0.69.0: оптимизация ресурсов (план 2.3) и новая схема установки
- [#14](https://github.com/alexandervdanchenko-ai/Court/pull/14): merged → optimization/v2-wave-2 (merge 2c5f6bc); W2-F: Packaging - проверка собранной программы перед публикацией выпуска
- [#15](https://github.com/alexandervdanchenko-ai/Court/pull/15): merged → optimization/v2-wave-2 (merge 3d7ac36); W2-B: жизненный цикл kensaku-cli (OPT-W2B-01)
- [#16](https://github.com/alexandervdanchenko-ai/Court/pull/16): merged → optimization/v2-wave-2 (merge 5ee7abf); OPT-W2C-01: потоковое скачивание судебных актов (Н12)
- [#17](https://github.com/alexandervdanchenko-ai/Court/pull/17): merged → optimization/v2-wave-2 (merge ab84157); OPT-W2D-01: ограничение кеша значков (Н10)
- [#18](https://github.com/alexandervdanchenko-ai/Court/pull/18): merged → optimization/v2-wave-2 (merge 8a98c2d); W2-A: сервер MCP без QtGui; отдельный журнал на сервер с ротацией (OPT-W2A-01)
- [#19](https://github.com/alexandervdanchenko-ai/Court/pull/19): merged → optimization/v2-wave-2 (merge 5822ac3); W2-E: порционное применение журналов синхронизации, отложенные записи без удаления по сроку (OPT-W2E-01)
- [#20](https://github.com/alexandervdanchenko-ai/Court/pull/20): merged → optimization/v2-wave-1 (merge 05916df); W1-A: инструменты замера - учёт процессов (Н16), tools/perf, бюджеты памяти, perf.yml
- [#21](https://github.com/alexandervdanchenko-ai/Court/pull/21): open; W3-A1: эксперимент со схемой сборки - варианты А, Б, Г, запускатель, замеры (OPT-W3A1-01)
- [#22](https://github.com/alexandervdanchenko-ai/Court/pull/22): merged → optimization/v2 (merge 623639a); W3-A2: сборка папка на версию, постоянный запускатель, установщик новой раскладки (OPT-W3A2-01)
- [#23](https://github.com/alexandervdanchenko-ai/Court/pull/23): merged → optimization/v2 (merge 51807ec); fix(w2a): атомарная дозапись mcp.log двумя процессами (OPT-W2A-02)
- [#24](https://github.com/alexandervdanchenko-ai/Court/pull/24): merged → optimization/v2 (merge c849c59); OPT-W4B-01: интеграции - ленивые импорты (Н15), компилятор .proto по требованию (Н4)
- [#25](https://github.com/alexandervdanchenko-ai/Court/pull/25): merged → optimization/v2 (merge d50e8ac); OPT-W5A-01: фоновая служба - два ограниченных исполнителя, сторож, сводка
- [#26](https://github.com/alexandervdanchenko-ai/Court/pull/26): merged → optimization/v2 (merge 81458b4); OPT-W4C-01: серверы MCP без preload, лёгкие get_case и app_status (W4-C)
- [#27](https://github.com/alexandervdanchenko-ai/Court/pull/27): merged → optimization/v2 (merge 5a0acc4); OPT-W5B-01: браузер - закрытие по простою, сначала HTTP, потоковое скачивание актов КАД
- [#28](https://github.com/alexandervdanchenko-ai/Court/pull/28): merged → optimization/v2 (merge d00e4b5); OPT-W3A3-01: перевод установок на новую раскладку, версия схемы базы, откат, задание Update (K2)
- [#29](https://github.com/alexandervdanchenko-ai/Court/pull/29): merged → optimization/v2 (merge fd09735); OPT-W5D-01: индекс файлов без квадратичного удаления, лёгкий monitor, атомарная запись актов (W5-D)
- [#30](https://github.com/alexandervdanchenko-ai/Court/pull/30): merged → optimization/v2 (merge e2b15ae); OPT-W4A-01: окно без принудительной загрузки кода (W4-A)
- [#31](https://github.com/alexandervdanchenko-ai/Court/pull/31): merged → optimization/v2 (merge 2dedc01); OPT-W5A-02: стабильность тестов исполнителей и одновременной работы с базой
- [#32](https://github.com/alexandervdanchenko-ai/Court/pull/32): merged → optimization/v2 (merge 35590a0); OPT-W5A-03: триггеры синхронизации одной транзакцией; запись проверки дела при занятой базе
- [#33](https://github.com/alexandervdanchenko-ai/Court/pull/33): merged → optimization/v2 (merge 520b365); OPT-W5C-01: раздел «Производительность», предупреждения синхронизации и OneDrive, справочник на вкладке «Суды»
- [#34](https://github.com/alexandervdanchenko-ai/Court/pull/34): merged → optimization/v2 (merge 2b159cf); OPT-W6A-01: блоки глубины П, переходящие задачи 6/8/11/13/15/16/17, рекомендации рецензии волн 1-2, сводный замер Linux
- [#35](https://github.com/alexandervdanchenko-ai/Court/pull/35): merged → optimization/v2 (merge 8d93490); OPT-W5C-02: тесты W5-C на Windows без pytest-qt, вывод дочернего процесса

Это сведения о статусе GitHub, а не доказательство достижения целевых CPU/RAM. На рабочем Windows необходимо сравнить одинаковые сборки и синтетическую нагрузку, 24/72 ч, соблюсти запрет завершения пользовательского EGO. #21 остался экспериментом, не копировать целиком.

## Kimi / Android

Ветка `feature/k4-android-sync-runtime`:
- 4688ca7d113f7cf3e9ca4a5eb7b683009abd4e74, 23.12 04:28 МСК — 5 файлов Markdown, только документирование проверки.
- Родитель 638d7e7be96028a8388665452339e5e0155e9074 — 9 файлов, ручной relay runtime. Реальный код `AndroidSyncRuntimeFactory` использует `state.firmKey()`, namespace `nodeId`, outbox/progress/pending, `RelayClient` и `WifiChannel`; `SyncRuntime` проверяет совпадение pairing и не переключает канал неявно. Полезные свойства: разделение namespaces, проверка отзыва pairing, отсутствие скрытого перехода на иной канал. В текущих 831cea8 и 470d840 3 файла отсутствуют (AndroidSyncRuntime.kt, SyncRuntime.kt, SyncRuntimeTest.kt), 6 отличаются. Перенос всего коммита недопустим: личный read-only connector и коммерческая личная подписка имеют отдельную модель доступа. Переносить тесты явного выбора канала и отзыва pairing после адаптации к выбранному продукту; не восстанавливать общий firmKey в личном клиенте.
- Kimi ранее документировал JVM/emulator CI; физический телефон, фоновый мониторинг всего реестра, работа без связи с ПК и безопасная мобильная запись не доказаны данным коммитом. Не считать APK полноценной заменой Windows.

## Карта планов и ближайшие шаги

| Блок | Что подтверждено кодом/ранними тестами | Что ещё не доказано/не реализовано |
|---|---|---|
| P0 Мониторинг и надёжность | `highcourt_search.py`, тесты точного выбора ВС/КС, исправления KAD; существующий журнал и source-ветки | Нативная реальная многосудебная регрессия, все нижестоящие инстанции, без искусственных лимитов, достоверность связей и отсутствие пропущенных событий под нагрузкой |
| P0 КАД/капча/браузер | `captcha_center.py`, `kad_captcha.py`, тесты; в 831cea8 есть более новые сценарии | Проверить живой безопасный ручной маршрут, актуальные селекторы из очищенного HTML, принадлежность вкладок; не обходить CAPTCHA |
| P0 Сохранность/изоляция | DPAPI, сохранение PDF, подписанные пакеты и тесты; независимые тестовые ветки | Нативные DLL/ACL, изоляция тестового установщика от рабочей базы, обновление/откат/восстановление с синтетическими данными |
| P0 Производительность и UI | PR #13–35 merged, отдельные тестовые результаты календаря/адаптивности | Полная нативная измеренная регрессия CPU/RAM/24h; фактическая сборка компонента смыслового поиска, штатный выход; не запускать тяжёлый индексатор в фоне |
| P1 Кабинет/подписка/оплата | `account_registration.py`, `license.py`, `server/admincenter/accounts.py`, `personal_checkout.py`, `reconciliation.py`, `fiscal_ledger.py` и тесты | Реальный продавец, Robokassa/СБП, фискальные чеки и ключи/VPS; никакой реальной оплаты в тестах. Коммерческий Windows release после нативной приёмки |
| P1 Администратор | `staff.py`, `staff_mfa.py`, `staff_pages.py`, тесты, отдельные кандидаты UI | Реальный защищённый админ-клиент, проверка ключей, аккаунтов и аудит операций отдельно от документов дел |
| P2 Календарь | Локальные `internal_calendar.py`, `calendar_local.py`, виджет/UI; тесты синтетических событий | Полный пользовательский цикл через установщик, native mobile, единый планировщик, личные события сохраняются отдельно от судебного обновления |
| P2 Android/iOS | Исходники общего и личного Android, защищённые pairing stores, календарь и локальные расширения в отдельных ветках; iOS исходники | Полный функциональный реестр, локальная автономная работа и фоновые ограничения Android, физический телефон, iOS Xcode/реальная синхронизация, сборка без скрытого доступа |
| P2 MCP | Текущие scoped handlers, отдельные тесты и контракты; старый #38 отсутствует | Полнота прикладного реестра, интеграция внешних моделей с точным read/write/prepare-only, тесты отказа; не возвращать универсальный JS/submit |
| P3 Судебные кабинеты/формы | `form_registry.py`, `form_snapshot_cli.py`, `procedural_templates.py`, `case_parties.py` + tests; 9 локальных неподписанных шаблонов в интеграционной истории | Новая карта проверенных полей «Мой арбитр»/ГАС/МГС, подтверждённая регистрация/квитанция/предварительная карточка, заполнение на реальных актуальных формах без отправки, ручное ознакомление с материалами |
| P3 Исполнительные листы | Участники дела и документированный `ENFORCEMENT_WORKFLOW.md` | Нет отдельных реализаций workflow исполнительных листов/статусов ФССП/разрешений; начать с локального симулятора и проверяемой модели состояний, без отправки |
| P3 macOS | `MACOS_AND_MOBILE_ROADMAP.md`: план | Нативная сборка, подписанный .pkg, Keychain, обновление на месте, notarization; не готовая программа |
| Функциональный план Д (CMDI) | Существующие `casefiles.py`, `inbox.py`, `fileindex.py`, `docsearch.py`; до данного этапа `_pdf` объединял страницы в один текст без номеров | Полный локальный корпус, реестр, инкрементальная обработка OneDrive, OCR только требующих страниц, версионность SHA/движка, качество и цитирование; испытания под релизной лицензией и без нового фонового процесса |

## Первый отдельный шаг CMDI

В этой ветке добавлен явный API `casefiles.extract_pdf_pages` и `render_pdf_pages_markdown`. Страницы сохраняют исходные номера и буквальный извлечённый текст; пустая/нечитаемая страница помечается, а не исчезает; пароль и пределы размера/числа страниц приводят к явному отказу, не к мнимому полному корпусу. Результат Markdown помещает извлечённый текст в ограждение, которое исходный текст не может случайно закрыть. Старые `extract` / `_pdf` не изменены; новый API не запускается в фоне, не меняет PDF, не сохраняет материалы, не вызывает OCR/модель/сеть. Не утверждать, что готов документный корпус или UI.

Фактические проверки на Windows в новой изолированной папке, Python 3.12.10 / pypdf 7.4.2: 5 тестов прошли (порядок страниц и пустая, ошибка одной страницы с сохранением других, лимиты, пароль/ошибка без пути, буквальная ограда Markdown). Синтетический PDF; не использованы рабочая база, реальные материалы, учётные записи и сеть. Не проверены тяжёлые повреждённые или специально вредоносные PDF, OCR, запись корпуса, интерфейс, нагрузка и полноценная сборка. Следующий безопасный шаг — проверяемый атомарный кэш по SHA оригинала/версии обработчика в локальном режиме, только после проверок готовности файла и политики папки.
