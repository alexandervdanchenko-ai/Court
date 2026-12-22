# CourtMonitor для Android

Первый нативный срез К4. `core` — чистый Kotlin/JVM-модуль, `app` — Android launcher с реальным
`applicationId=ru.danchenko.courtmonitor`. Это ещё не пользовательский релиз.

## Что реализовано

- строгий разбор `courtmon://pair` v1/v2: ключ фирмы, relay, Wi-Fi, публичный Telegram bot user ID и legacy gist;
- 256-битный ключ, AES-GCM `12-byte nonce + ciphertext + 16-byte tag`, raw DEFLATE и снимок `MobileSnapshot`;
- совместимость с общими Python/iOS fixtures, включая дела, события, акты, сроки, план и исполнительные листы;
- ограничение размера/распаковки, канонический base64 и отказ от изменённого AES-GCM;
- внутренняя привязка `node`, `snapshot_seq`, `generated_utc`, per-author anti-rollback и правила подтверждения правок;
- CI: JVM-тесты, Android lint, debug APK; Gradle distribution и wrapper JAR закреплены SHA-256;
- зашифрованное persistent pairing: firm/activation key и pair token защищены неэкспортируемым AES-256-GCM ключом
  Android Keystore, blob атомарно записывается через `AtomicFile` в `noBackupFilesDir`, не через SharedPreferences;
- устойчивые `install_id/node_id`, fail-closed чтение повреждений и сброс pairing без смены технической идентичности;
  одноразовый Wi-Fi code не сериализуется, постоянный Wi-Fi pair token сохраняется только после завершения pairing;
- 6 новых JVM-тестов policy/сбоев и 3 instrumented-теста настоящего Keystore на изолированном эмуляторе API 35;
- `RelayOutbox`: одна sealed-запись на пакет, UUID/eid/q/base_seq и точные body bytes атомарно сохраняются до сети;
  после пересоздания store повторяется прежний пакет, новые записи его не меняют; команды имеют `q=0` и не двигают
  журнальный `nextQ/baseSeq`, а reset очереди сохраняет технические счётчики автора;
- `SyncProgressStore`: монотонные per-author `highWater/wifiAfter`, продвигаемые только после фактического применения
  валидного v2-снимка; повреждённый state и сбой записи не затирают прежнее состояние. Юридические payload остаются
  внутри firm-key AES-GCM, а outbox/progress размещаются через `AtomicFile` в `noBackupFilesDir`.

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

```bat
cd android
gradlew.bat --no-daemon :core:test :app:assembleDebug :app:lintDebug
```

JVM-тесты используют канонические `tests/fixtures/mobile_relay/` и `ios/CourtCore/Tests/CourtCoreTests/Fixtures/`
напрямую, без дублирования тестовых ключей и снимков.

## Границы текущего среза

HTTPS/pinned TLS, relay/Telegram transports, подключение outbox к рабочему циклу, сканер QR, экран реестра,
лицензия/роль и фоновые задачи ещё не реализованы. Persistent outbox/high-water — пока автономная база синхронизации,
а не работающий канал. Launcher прямо сообщает об этом и не содержит неработающих кнопок.
INTERNET и CAMERA пока не запрашиваются. Наличие CI APK не означает подписанный release или готовность магазинов.
Эмулятор API 35 проверен; физические устройства, остальные API 26–36, отзыв/смена ключа и UI не проверены.

Для локального instrumented-прогона после настройки SDK и эмулятора:

```bat
gradlew.bat --no-daemon :app:connectedDebugAndroidTest
python tools\verify_instrumented_tests.py
```
