# Сведение мобильного исходника с коммерческой веткой — контрольный план

Дата: 25.12.2026. **Статическая сверка; не объединение, не релиз, не сборка.**

## Точные точки

- Коммерческий базис: `43c61c75e9ee63e5b240f018c443e01fece1784f`, tree `85a83372ce924cc649c437108a0a0d8715d76d5f`, 905 файлов. Включает панель /staff (агрегаты владельца) и WSGI admission.
- Android: `d6cf39a68aadf5772570f4480d58523072fc1e10`, tree `8fe65aeb0ae95e55f4c622ea82c931f86f2a2615`, 799 файлов; непосредственный родитель `9c036a9b45d73e36d0dfbcf94110d2ef80bcbc69`. Последний коммит меняет 5 путей, отдельно датированные подтверждённые публичные стороны МГС.
- Общий предок `c4e518a7b183999844a6c3818db81090b5cf7926`. Коммерческая линия опережает его на 116 коммитов, мобильная на 45; у предыдущего Android — 44. Не fast-forward.

Для Android сравнение с общим предком даёт 136 путей: android/108, courtmon/2, docs/10, tests/15, tools/1. Из них 20 изменённых имеют тот же базовый Git blob на C и общем предке, 116 новых отсутствуют в полном C-инвентаре. GitHub Compare на C обрезан до 300 путей, поэтому вывод проверен по полному 905-файловому Git-инвентарю, а не только списку Compare.

## Граница полномочий

У старого Android `CommercialReaderGrant.kt` допускает только `ps1_`, v3, запрещает LAN/public details; `CommercialReaderActivity.kt` и новый пункт MainActivity — отключённый эксперимент, Gradle `COMMERCIAL_READER_EXPERIMENTAL=false`, origin пуст. Он не реализует современную независимую привязку. Текущий C PhoneLab использует одноразовый `mp2_` и проверяемую сессию `pm2_`, статус с TTL ≤60 сек, отдельные полномочия доступа к данным в транзакции. PoP/зашифрованный канал и shared-link — испытательные контракты, без публичного рабочего маршрута и без доказанной нативной регистрации телефона. JVM-тест `EncryptedPopInteropTest` не является рабочим клиентом (тестовый вектор, Android Keystore/API26 не доказаны).

Старый `PersonalReader` использует удалённый v3 `ps1_` / `/api/sync/snapshot`; личный LAN использует `pq1_`→`pl1_`, pinned TLS, `/api/personal/snapshot`, schema4/5, и отдельную модель данных. Ни один старый credential не преобразовывать в коммерческое право. Не добавлять поля/стороны/ссылки к старому коммерческому v3 и не включать старый relay/outbox/commands.

## Минимальный статический вариант на указанном базисе

1. Только мобильные источники: из 108 путей android/ взять 97. Исключить все 7 изменённых путей android/app/ (активность, manifest, Gradle, ресурсы, тест) и четыре добавленных `CommercialReaderGrant[Test].kt`, `CommercialEntitlementSummary.kt` и `CommercialEntitlementSummaryTest.kt`. Остальные: 13 замен +84 100644 новых; 79 Kotlin/Gradle файлов просмотрены на упоминания исключённых классов/flag, совпадений нет. Все 97 blob SHA и modes подтверждены полным рекурсивным GitHub tree Android. Получаем **989 файлов**, prospective Git tree `fa62776777f9c5c6ede03785eaee33d89f9d48a1`.
2. В том же варианте желательно 12 Android-only статических тестов `tests/test_personal_android*.py` (1 замена, 11 новых) и 9 документов `docs/ANDROID_*.md` (новые). Всего 118 путей, **1009 файлов**, prospective tree `fdd56db6bd2aa43c0ebe25caf03d5310a3b98395`. Оба дерева рассчитаны Git canonical SHA-1 на точных path/mode/blob; исходный C tree пересчитан и совпал. Вариант не создан и не испытан.
3. Не переносить семь путей старого Windows sidecar: `courtmon/personal_lan.py`, `courtmon/stable_lan_snapshot.py`, `docs/STABLE_211_LAN_SIDECAR.md`, `tests/test_personal_lan.py`, `tests/test_stable_lan_sidecar_ui.py`, `tests/test_stable_lan_snapshot.py`, `tools/personal_lan_sidecar.py`. Не менять сервер, WSGI, SQLite, админку, идентификаторы приложения, релизный workflow, рабочий профиль или конфигурацию origin. Вектор генератор проверяет исходный лабораторный коммит 0567f13b; не перегенерировать из произвольной текущей рабочей программы.
4. 20 входных файлов из `tests/fixtures/mobile_relay/`, `ios/CourtCore/Tests/CourtCoreTests/Fixtures/`, `tests/fixtures/signed_access/`, Android test TLS assets совпадают по blob и mode. `assets/app.ico`, три Inter шрифта и Inter-OFL.txt также совпадают. Новый jsoup 1.24.1, ZXing 4.3.0 и тестовые зависимости — существующая мобильная линия; сохранить пины, проверить offline dependency/license и отсутствие runtime ключей, не скачивать новые артефакты без отдельной необходимости. Технические IDs personal/commercial различны.
5. Если новый Android hearing-type коммит прошёл фактические тесты, сначала получить его точный ref/tree, пересчитать allowlist, изменённые базовые blobs и ожидаемое дерево; **не использовать старые деревья этого плана как финальные**.

## Реальная приёмка перед сведением

После разрешения единственного native slot, независимая временная копия и synthetic data: проверить полное дерево/mode/raw pre/post; выполнить Android core JVM полный suite, оба проекта `:app:compileDebugKotlin :personal:compileDebugKotlin`, оба lint и оба compileDebugAndroidTest (offline, без передачи APK), соответствующие Python `tests/test_android_contract.py`, `tests/test_personal_android*.py`, коммерческие server authority/phone_lab/shared_link/durable PoP/WSGI/staff тесты с изолированной временной SQLite. Существующий workflow проводит только app debug/lint и app instrumented; это не автоматическое доказательство personal device gate. Результаты реальных устройств/платежей/коммерческой авторизации отсутствуют.

Для следующей отдельной интеграции C телефона: согласовать новый account/device-bound протокол с существующим durable PoP; доверенный сервисный ключ и доказательство владения ключом телефона (не-exportable на поддерживаемом устройстве), одноразовая привязка, generation/expiry/replay/rotation/revocation, отдельные полномочия чтения/изменения минимальной публичной проекции, проверка в транзакции каждого ответа, lifecycle/background/logout/failed access, строгое отсутствие чужих или частных данных. Только после native device и реальной изолированной серверной приёмки разрешать signed production origin и сетевой маршрут. Никакого включения старого ps1/legacy relay вместо этого.

Ограничение: проверены Git provenance, границы исходного кода, перечисленные статические зависимости и prospective дерева. Gradle, Python suite, устройство и реальный сервер для этой комбинации ещё не запускались. Не является разрешением на merge/main/CI/публикацию/установку.
