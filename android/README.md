# CourtMonitor для Android

Первый нативный срез К4. `core` — чистый Kotlin/JVM-модуль, `app` — Android-экран реальной relay-активации и ручной
синхронизации с `applicationId=ru.danchenko.courtmonitor`. Это ещё не пользовательский релиз.

## Что реализовано

- строгий разбор `courtmon://pair` v1/v2: ключ фирмы, relay, Wi-Fi, публичный Telegram bot user ID и legacy gist;
- 256-битный ключ, AES-GCM `12-byte nonce + ciphertext + 16-byte tag`, raw DEFLATE и снимок `MobileSnapshot`;
- совместимость с общими Python/iOS fixtures, включая дела, события, акты, сроки, план и исполнительные листы;
- ограничение размера/распаковки, канонический base64 и отказ от изменённого AES-GCM;
- внутренняя привязка `node`, `snapshot_seq`, `generated_utc`, per-author anti-rollback и правила подтверждения правок;
- CI: JVM-тесты, Android lint, debug APK; Gradle distribution и wrapper JAR закреплены SHA-256;
- зашифрованное persistent pairing: firm/activation key и pair token защищены неэкспортируемым AES-256-GCM ключом
  Android Keystore, blob атомарно записывается через `AtomicFile` в `noBackupFilesDir`, не через SharedPreferences;
- устойчивый `install_id`, новый `node_id` при каждом reset, fail-closed чтение повреждений и изоляция состояний старого pairing;
  одноразовый Wi-Fi code не сериализуется, постоянный Wi-Fi pair token сохраняется только после завершения pairing;
- 6 новых JVM-тестов policy/сбоев и 3 instrumented-теста настоящего Keystore на изолированном эмуляторе API 35;
- `RelayOutbox`: одна sealed-запись на пакет, UUID/eid/q/base_seq и точные body bytes атомарно сохраняются до сети;
  после пересоздания store повторяется прежний пакет, новые записи его не меняют; команды имеют `q=0` и не двигают
  журнальный `nextQ/baseSeq`, а reset очереди сохраняет технические счётчики автора;
- `SyncProgressStore`: монотонные per-author `highWater/wifiAfter`, продвигаемые только после фактического применения
  валидного v2-снимка; повреждённый state и сбой записи не затирают прежнее состояние. Юридические payload остаются
  внутри firm-key AES-GCM, а outbox/progress размещаются через `AtomicFile` в `noBackupFilesDir`.
- `HttpsTransport` использует системный TLS для relay и обязательный pinned leaf SPKI для Wi-Fi; redirect,
  cleartext, trust-all и неограниченное чтение ответа запрещены, connect/read timeout — 30 секунд;
- `RelayClient` отправляет точные persistent body bytes и прежний Idempotency-Key, проверяет eid/command_id/seq/cursor
  и не подтверждает пакет при `journal_base_mismatch`. `WifiChannel` не переносит relay `node_id/base_seq` в trusted body;
- relay/Wi-Fi снимки проходят SHA-256, строгий base64 (relay), AES-GCM и внутреннюю v2-проверку автора/`snapshot_seq`.
  `sendNext` удаляет только проверенный transport packet; Wi-Fi ACK не продвигает relay base_seq, а snapshot cursor
  продвигается отдельно после фактического применения;
- `SyncProgressStore.apply` атомарно сохраняет сам применённый снимок и оба cursor одним firm-key AES-GCM blob. При
  пересоздании store снимок восстанавливается; wrong key, tampering, plaintext applied state и откат отклоняются без записи;
- `SyncCoordinator` выполняет последовательный `read → apply → send`, повторно проверяет v2 stamp, выбирает freshest среди
  авторов и отправляет не более одного пакета. Fallback между relay/Wi-Fi отсутствует; ошибка чтения или apply не скрывается
  отправкой. Если ACK/storage send завершается ошибкой после apply, восстановленный снимок и retry packet сохраняются;
- `PendingOverlayStore` атомарно хранит локальные правки и команды в firm-key AES-GCM blob в `noBackupFilesDir`.
  Overlay восстанавливается после пересоздания store, а `reconcile` восполняет разрыв между двумя atomic blob из sealed
  outbox. Сетевой ACK не удаляет pending: это делает только действительный v2-снимок с applied q/command_id;
- `SignedDocuments` проверяет Ed25519 через Bouncy Castle lightweight API, канонический JSON, строгий base64, размеры,
  глубину документа, `install_id`, фирму и сроки. `RelayClient` реализует `/api/activate` и `/api/license`;
- подписанные license/role входят в существующий encrypted pairing state и атомарно заменяются вместе. Ответ без role
  снимает назначение, а недействительная роль не трактуется как отсутствующая. `SignedAccessGate` повторно проверяется
  перед view, apply и send; soft lock оставляет только просмотр, hard lock запрещает и его;
- `RelayActivationFlow` выполняет первичную relay-активацию и refresh с одним значением времени на операцию.
  `saveActivatedPairing` одной encrypted write сохраняет pairing вместе с license/role; сеть, неверная подпись или сбой
  записи оставляют прежнее состояние. Refresh проверяет, что pairing не сменился во время сетевого запроса;
  `accessGate()` возвращает тот же обязательный `SignedAccessGate` для восстановленного состояния.
- безопасный re-pairing начинается с reset: `install_id` сохраняется, `nodeId` заменяется, а прямой `savePairing` поверх активного
  pairing запрещён. Outbox, pending и progress/applied snapshot изолированы в `sync/<nodeId>/`; старые encrypted/sealed файлы не
  удаляются и не мигрируют автоматически. Это не secure wipe и не межфайловая транзакция.
- `MainActivity` вызывает реальные relay activate/refresh и подтверждённый reset через один фоновый worker. Совмещённый QR явно
  используется только для relay через `PairInfo.forRelayActivation()`; Wi-Fi code не сохраняется. Введённый секрет очищается, исключается
  из autofill и saved view state, а ошибки не показывают произвольный exception text. QR-сканер и реестр не имитируются.
- `SyncRuntime` соединяет coordinator, per-node stores и каналы с `SignedAccessGate`, заново сверяя encrypted pairing перед каждым
  view/sync. `AndroidSyncRuntimeFactory` создаёт stores в `sync/<nodeId>/`; ручная relay-кнопка выполняет настоящий `read → apply → send`
  без скрытого fallback. Reset/re-pairing инвалидирует прежний runtime до сети, а failed ACK сохраняет packet для byte-for-byte retry.

## Инструменты

JDK 17, AGP 8.13.2, Gradle 8.13, Kotlin 2.3.20, compile/target SDK 36, min SDK 26. Target 36 выбран по требованию
Google Play для новых приложений и обновлений с 31.08.2026. Локальные JDK/SDK на текущем ПК не установлены;
сборка проверяется в `.github/workflows/android.yml` на Ubuntu.

**Проверено 22.12.2026 в CI:** 15 JVM-тестов `core` прошли, `:app:lintDebug` и `:app:assembleDebug` завершились
`BUILD SUCCESSFUL`, debug APK создан и опубликован как artifact. Полный коммерческий Python/Flask-набор с пятью
Android source-contract проверками — **424 passed**. Визуальная и интерактивная проверка на устройстве не выполнялась.

**Проверка Keystore-среза 22.12.2026:** **21 JVM-тест** `core`, **3 instrumented-теста** настоящего Android Keystore
на эмуляторе API 35, lint и debug APK завершились успешно; verifier подтвердил наличие всех трёх тестов. Полный
Python/Flask-набор — **425 passed**. Проверены восстановление новым экземпляром store, неверный ключ, tampering,
атомарный reset и отсутствие искомых plaintext-секретов в blob. Это не проверка перезагрузки ОС или физического телефона.

**Проверка outbox-среза 22.12.2026:** **31 JVM-тест** `core`, **5 instrumented-тестов** на эмуляторе API 35,
lint и debug APK завершились `BUILD SUCCESSFUL`; verifier подтвердил все пять тестов. Полный Python/Flask-набор —
**426 passed, 5 warnings**. Проверены byte-for-byte retry, команды без journal q/base mutation, сбои записи, повреждения,
reset со счётчиками и per-author курсоры. Это не проверка сети, перезагрузки ОС или физического телефона.

**Проверка network/pin-TLS-среза 22.12.2026:** **43 JVM-теста** `core`, **8 instrumented-тестов** на эмуляторе API 35,
lint и debug APK завершились `BUILD SUCCESSFUL`; verifier подтвердил все восемь тестов. Полный Python/Flask-набор —
**427 passed, 5 warnings**. На реальном Android TLS stack проверены loopback pairing без SAN, wrong-pin и запрет redirect;
JVM проверяет срок/serverAuth, точные пакеты/ACK и SHA/AES-GCM/v2-снимки. Тестовый EC keypair воспроизводится
`tools/generate_test_tls_fixture.py`, нужен только для loopback и не является production secret. Реальные ПК/LAN/VPS,
перезагрузка ОС и физический телефон не проверялись.

**Проверка apply/coordinator-среза 23.12.2026:** **53 JVM-теста** `core`, **9 instrumented-тестов** на эмуляторе API 35,
lint и debug APK завершились `BUILD SUCCESSFUL`; verifier подтвердил все девять тестов. Полный Python/Flask-набор —
**428 passed, 5 warnings**. Проверены атомарное encrypted recovery снимка и обоих cursor, freshest selection, anti-rollback,
wrong key/tampering/plaintext fail-closed, ошибки записи, relay/Wi-Fi `read → apply → send`, повтор равного снимка и сохранение
retry при недействительном снимке. Реальные ПК/LAN/VPS, перезагрузка ОС и физический телефон не проверялись.

**Проверка signed access-среза 23.12.2026:** **63 JVM-теста** и **10 instrumented-тестов** на эмуляторе API 35,
lint и debug APK завершились `BUILD SUCCESSFUL`; verifier подтвердил все десять тестов. Общие Python/Android fixtures
подтверждают Ed25519, канонический JSON,
изменение подписанного payload, сроки/фирму/install_id, soft/hard lock и сохранение license/role в encrypted pairing.
`SyncCoordinator` повторно проверяет доступ перед apply и send; ответ без role снимает прежнее назначение, а новое pairing
очищает доступ. Полный Python/Flask-набор — **429 passed, 5 warnings**. Рабочий activation/refresh UI, pending overlay/staging,
Telegram, реальные LAN/VPS, физические устройства/API 26–36, фоновые сценарии, миграция raw progress и release не проверены
или не реализованы; пп. 89–94 и статус **BLOCKED / PENDING MANUAL** сохраняются.

**Проверка pending overlay-среза 23.12.2026:** **68 JVM-тестов** и **11 instrumented-тестов** на эмуляторе API 35,
lint и debug APK завершились `BUILD SUCCESSFUL`; verifier подтвердил все одиннадцать тестов. Полный Python/Flask-набор —
**430 passed, 5 warnings**. Проверены encrypted restart recovery, восстановление разрыва outbox/overlay, конфликты
q/eid/ts, wrong key/tampering и проекция правок/команд поверх снимка. Transport ACK не очищает overlay прежде applied
q/command_id в действительном v2-снимке. Рабочий UI/activation flow, Telegram, реальные LAN/VPS, физические устройства/
API 26–36, фоновые сценарии, миграция raw progress и release не проверены или не реализованы; пп. 89–94 и статус
**BLOCKED / PENDING MANUAL** сохраняются.

**Проверка re-pairing-изоляции 23.12.2026:** **75 JVM-тестов** и **12 instrumented-тестов** на эмуляторе API 35,
lint и debug APK завершились `BUILD SUCCESSFUL`; verifier подтвердил все двенадцать тестов. Полный Python/Flask-набор —
**432 passed, 5 warnings**. Проверены поворот `nodeId` при неизменном `install_id`, запрет прямой замены pairing, сбой записи,
а также пустые outbox/pending/progress нового узла и сохранность состояний прежнего узла с прежним firm key на реальных
Keystore/AtomicFile. Старые файлы не удаляются и не мигрируют; это не secure wipe. Пользовательский UI/сканер, рабочий цикл,
Telegram, реальные LAN/VPS, физические устройства/API 26–36, background, миграция raw progress и release не проверены или не
реализованы; пп. 89–94 и статус **BLOCKED / PENDING MANUAL** сохраняются.

**Проверка activation UI 23.12.2026:** **76 JVM-тестов** и **14 instrumented-тестов** на эмуляторе API 35,
lint и debug APK завершились `BUILD SUCCESSFUL`; verifier подтвердил все четырнадцать тестов. Полный Python/Flask-набор —
**433 passed, 5 warnings**. JVM проверяет явный выбор relay из совмещённого QR и отказ для QR без relay. Реальные Activity на
эмуляторе проверяют очистку неверного секретного ввода без его показа в ошибке и подтверждённый reset с поворотом `nodeId`.
Успешный ответ реального relay в UI-тесте не выполнялся; визуальная и интерактивная приёмка на физическом устройстве не проводилась.
QR-сканер, реестр/правки, рабочий sync-цикл, Telegram, background, миграция raw progress и signed release остаются обязательными;
пп. 89–94 и статус **BLOCKED / PENDING MANUAL** сохраняются.

**Проверка manual sync runtime 23.12.2026:** **80 JVM-тестов** и **15 instrumented-тестов** на эмуляторе API 35,
lint и debug APK завершились `BUILD SUCCESSFUL` в CI run 51216146466; verifier подтвердил все пятнадцать тестов. Полный
Python/Flask-набор — **434 passed, 5 warnings**. JVM-тесты с fake transport проверяют read/apply/send, persistent restore, прежний
packet/Idempotency-Key после failed ACK, запрет старого runtime после reset/re-pairing и отсутствие fallback. Instrumented-тесты
проверяют наличие relay-контрола и его отсутствие для Wi-Fi-only pairing, но не выполняют успешный sync с реальным relay. QR-сканер,
реестр/правки, автоматический/background sync, Telegram, миграция raw progress, физические устройства/API 26–36, визуальная приёмка
и signed release остаются обязательными; пп. 89–94 и статус **BLOCKED / PENDING MANUAL** сохраняются.

```bat
cd android
gradlew.bat --no-daemon :core:test :app:assembleDebug :app:lintDebug
```

JVM-тесты используют канонические `tests/fixtures/mobile_relay/` и `ios/CourtCore/Tests/CourtCoreTests/Fixtures/`
напрямую, без дублирования тестовых ключей и снимков. Общий TLS fixture находится в `app/src/androidTest/assets/test_tls/`;
JVM читает его через test system property, Android — из assets тестового APK.

## Границы текущего среза

Telegram transport, сканер QR, экран реестра и фоновые задачи ещё не реализованы. Persistent pending overlay/staging
уже хранится и применяется координатором, но ещё не подключён к пользовательским правкам. `SyncRuntime` соединяет сеть, outbox,
persistent apply и access gate; `MainActivity` выполняет ручной relay `read → apply → send`, но автоматический/background sync не запущен.
Экран также вызывает реальные relay activate/refresh и подтверждённый reset, однако QR вставляется текстом: сканер отсутствует.
Повторное сопряжение меняет `nodeId`; outbox/pending/progress создаются заново для нового узла. Старые файлы остаются изолированными,
не удаляются и не мигрируют; это не secure wipe.
Миграция старого raw progress в encrypted state не реализована; этот срез ещё не был выпущен
пользователям. Ручной relay подключён к приложению, но не проверен с реальным сервером через UI; Wi-Fi adapter и pinned HTTPS проверены
отдельно и на loopback, но не подключены к прикладному экрану. Экран не содержит имитации реестра.
Для реальных HTTPS-адаптеров запрашивается INTERNET; CAMERA пока не запрашивается. Наличие CI APK не означает подписанный release или готовность магазинов.
Эмулятор API 35 проверен; физические устройства, остальные API 26–36, отзыв/смена ключа и ручная визуальная приёмка не проверены.

Для локального instrumented-прогона после настройки SDK и эмулятора:

```bat
gradlew.bat --no-daemon :app:connectedDebugAndroidTest
python tools\verify_instrumented_tests.py
```
