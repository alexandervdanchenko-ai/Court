# Независимая приёмка непрерывности Windows b65215 — 27.12.2026

**PRIVATE. Source-only. Не команда обновления, установки, публикации или отката.**

Кандидат `583b0b8f478058f699a803657d356a5c0b0867eb`, дерево `401ed620060baecc201c4978f554f3884ad552d6`. Прямое сравнение Git trees с нативно проверенным `58fa8fbb4edc125e009e6559b85a350eff146e15` (tree `8a195e558f531606e58c1a104136e5288ce63253`): 16 критических исходников и тестов ниже побайтно одинаковы (Git blob). Новый тест recovery_document_paths отдельно принят на Windows от `012aac1e` (4 pass, 1 symlink skip due to WinError 1314; не повторялся). Предыдущая нативная проверка 39 profile/install/rollback — не новый прогон собранного b65215, см. предшествующий отчёт. UI main/settings изменялись, поэтому их интеграция требует реального smoke.

| Файл | Git blob | Совпадает с 58fa |
|---|---|---|
| courtmon/backup.py | 13283cd51ecbc356791386d7decd626c460d4d58 | Да |
| courtmon/commercial_install.py | 4a74ca1d438f8c99e407c869b93292fd5d6a133d | Да |
| courtmon/commercial_profile_selection.py | e8a6ffac34a34ba2ad34cc27ca0afec95bb47b77 | Да |
| courtmon/db.py | 87b5837f383d3c865b9328a19d34a7aeac349439 | Да |
| courtmon/layout.py | ef4d1654866f24cbd88dce07620969c05a764647 | Да |
| courtmon/maintenance.py | 30d98980ab5830247caf0a675d7d13f4a172e82b | Да |
| courtmon/paths.py | 279c43347364f6210aa8913877dd26b1287c682a | Да |
| courtmon/secretstore.py | 94b349d94af240fa35f4f03a56ac9b2ce6f5f235 | Да |
| courtmon/ui_maintenance.py | 894e3688bcda24528a4abcbd3a0cb00a72a12786 | Да |
| courtmon/ui_update.py | f3361bca5d98e9c8d75e36745311815887fbc156 | Да |
| courtmon/updater.py | 4e3030a72e0abba28115b8cd849f81889d225cfc | Да |
| installer/CourtMonitor.iss | d0a15ef369dae2b5e0121ec1cca24aa28fd7f38f | Да |
| launcher/launcher.c | 6d5085b3bf2085588728849e0d7f89248ff35d71 | Да |
| main.py | 75745f449ced54c7bfed9ed08f80b708b338d6a6 | Да |
| tests/test_commercial_installer_reinstall_source.py | 546abe65f95bf9b0b3c420c67d5bffa207dfe655 | Да |
| tests/test_commercial_profile_continuity.py | 3f08b233d9cfc5accf62b6d162efa38b94d27e02 | Да |
| tests/test_recovery_document_paths.py | f53b98f66af94e937584ade6343199ac1877e926 | Добавлен после 58fa |

### Матрица
| Сценарий | Источник доказательства | Непроверенное |
|---|---|---|
| Обычное обновление | updater.py (296–320), commercial_install.activate: подписанный пакет, ранее активный build, проверка ZIP/истории, pre-switch DB schema/backup, current публикуется последним. | Реальный запуск/перезапуск b65215. |
| Первое использование прежней папки | main.py 286–331: GUI lock перед выбором папки; commercial_profile_selection.resolve_home: согласованный legacy home.txt и durable selection.json; read-only проверка owner marker старой SQLite без WAL/SHM/journal. Несовпадение блокирует доступ. | На настоящем переходе b65213→b65215 подтверждение точно прежней папки и DB. |
| База/документы/локальные интеграции | test_commercial_profile_continuity.py: SQLite snapshot всех таблиц, PDF fixture, личный sentinel, DPAPI tg_token, cal_feed_token, ESIA, session token, Gist destination, theme, settings, календарное хранилище; signed fixture update/rollback. | Реальные файлы, внешние пути, действующие учётки и интеграции; никаких сетевых действий без отдельного согласия. |
| Reinstall | Inno PrepareToInstall и seed_initial: existing shape/partial state запрещены до записи; [UninstallDelete] не удаляет home.txt или рабочую DB. | Uninstall+reinstall не использовать для обычного обновления владельца; отдельно только на disposable профиле. |
| One writer | exclusive GUI QLockFile, maintenance token, strict drain, package lock; UI controller 45-second admission timeout, no forced switch. | Windows реальные MCP-сессии/SQLite sidecars; не считать один GUI достаточным. |
| Failure rollback | test_commercial_profile_continuity: failed backup/atomic pointer failure сохраняют текущую и DB; подписанная previous history, schema compatibility и backup перед ручным rollback. | Не автоматическое восстановление запуска; commercial_update_health — dormant contract. Реальный crash намеренно не индуцировать. |
| Cold recovery | recovery_document_paths: backup DB не копирует документы, необходимо explicit root mappings & SHA; hardlink/alias rejection. | Полный проверенный архив с документами, календарём и выбранными настройками. |

Исходный установленный b65213 (0a05f2c14ad0139caa5e10c4caa334930746e8ad) запускает update до b65215: Git scan показал те же bytes updater.py, commercial_install.py, maintenance.py, ui_maintenance.py, ui_update.py, layout/launcher; новый профиль selection отсутствовал в старой версии, paths/db отличаются. По нему нельзя считать первый запуск нового профиля проверенным.

### Владелец: непрерывность и пределы проверки
1. Дождаться подписи точно готового b65215 и проверки manifest+ZIP+пинов независимым readback. Не устанавливать первый Inno поверх b65213. Не публиковать пока приемка не завершена.
2. Перед обновлением убедиться, что активна коммерческая b65213, личная версия не изменяется. Согласовать время остановки работы и всех локальных клиентов/задач; нормально завершить GUI и MCP-подключения, не стирать SQLite sidecars или маркеры. Для legacy→durable migration `_confirmed_existing_db` требует отсутствие остающихся WAL/SHM/journal; при наличии — остановиться, нормальной процедурой выяснить владельца/состояние. Не выбирать новую пустую папку.
3. Подтвердить прежнюю canonical home и cases_dir, наличие обычных файлов, доступность всех внутренних и внешних документных корней, отсутствие writer/alias; собрать только согласованные aggregate counts/byte hashes без раскрытия содержимого. Проверить место для staging и двух версий. Существующую рабочую папку не переносить. 
4. Убедиться в полной отдельной восстанавливаемой копии DB (consistent SQLite и proof quick_check), документов с внешними корнями/manifest hashes, local calendar и допустимых файлов настроек в изолированном recovery расположении. Не копировать открытые ключи другого рода, не переносить credential tokens в незащищённые места; сохранить штатное DPAPI same-user окружение. Проверка копии должна использовать копию, не оригинальные PDF. При ошибке — остановиться. 
5. Только отдельное согласие на штатный owner update через прежнюю GUI, одна операция, подписанный пакет, maintenance/drain/backup. Проверить текущую версию, прежний home, DB counts/quick_check через корректную read-only процедуру, прежние document paths/hashes, owner active, локальные preferences/календарь/настройки интеграций без отправки/скрейпинга/платежей. Не требовать повторной привязки бота без реального основания. 
6. При ошибке старта/несовпадении немедленно остановить дополнительные запуски/записи, сохранять версии и proof; не удалять рабочие файлы, не запускать автоматический rollback (не реализован), не править current вручную. Ручной штатный signed rollback только после подтверждения previous/history, install identity, DB schema compatibility, quiescence, новой копии и отдельного согласования. Никакого намеренного fault-injection в рабочем профиле. Если старшая schema более несовместима, coordinated recovery из verified archive отдельно, не overwrite настоящую DB.
 
### Выявленные ограничения/решение
* Первый переход legacy marker при оставшихся sidecars может остановиться безопасно. Не новый P0 defect; обязательный gate перед запуском. Нет доказательства реального сбоя у владельца.
* `paths._cases_root()` (последние строки) при ошибке создания настроенного cases root возвращает default «Дела»; при SQLite exception также defaults. Это существующее, неизменённое относительно 58fa поведение: риск записи новых материалов не туда, не доказанная потеря данных. Для закрытого b65215 owner update — строгая проверка pre/post действующего cases root, доступность его во время сеанса; при несоответствии прекратить операции. Для публичного релиза рекомендовано отдельное hardening/test: у commercial профиля configured but unavailable/unknown root — explicit path error, не default, preserve settings/old files; проверить всех вызывающих и handling ошибки, легитимный новый default и личный канал не ломать. Не изменять уже собранный b65215 до отдельной сборки; не утверждать без нативного integration test. 
* Автоматический rollback startup failure отсутствует; документировать manual recovery boundary, не обещать авто. 
* Нового P0/P1 регресса против проверенного exact core не выявлено. Gates выше остаются обязательными для actual upgrade и продажи.

**Метод:** только Git tree/hash и целевые исходники, ранее проверенные отчёты. Никаких новых тестов/публикаций/CI/подписей/реальной БД, документов, приватных ключей или запуска EXE в этой проверке.
