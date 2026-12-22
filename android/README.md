# CourtMonitor для Android

Первый нативный срез К4. `core` — чистый Kotlin/JVM-модуль, `app` — Android launcher с реальным
`applicationId=ru.danchenko.courtmonitor`. Это ещё не пользовательский релиз.

## Что реализовано

- строгий разбор `courtmon://pair` v1/v2: ключ фирмы, relay, Wi-Fi, публичный Telegram bot user ID и legacy gist;
- 256-битный ключ, AES-GCM `12-byte nonce + ciphertext + 16-byte tag`, raw DEFLATE и снимок `MobileSnapshot`;
- совместимость с общими Python/iOS fixtures, включая дела, события, акты, сроки, план и исполнительные листы;
- ограничение размера/распаковки, канонический base64 и отказ от изменённого AES-GCM;
- внутренняя привязка `node`, `snapshot_seq`, `generated_utc`, per-author anti-rollback и правила подтверждения правок;
- CI: JVM-тесты, Android lint, debug APK; Gradle distribution и wrapper JAR закреплены SHA-256.

## Инструменты

JDK 17, AGP 8.13.2, Gradle 8.13, Kotlin 2.3.20, compile/target SDK 36, min SDK 26. Target 36 выбран по требованию
Google Play для новых приложений и обновлений с 31.08.2026. Локальные JDK/SDK на текущем ПК не установлены;
сборка проверяется в `.github/workflows/android.yml` на Ubuntu.

**Проверено 22.12.2026 в CI:** 15 JVM-тестов `core` прошли, `:app:lintDebug` и `:app:assembleDebug` завершились
`BUILD SUCCESSFUL`, debug APK создан и опубликован как artifact. Полный коммерческий Python/Flask-набор с пятью
Android source-contract проверками — **424 passed**. Визуальная и интерактивная проверка на устройстве не выполнялась.

```bat
cd android
gradlew.bat --no-daemon :core:test :app:assembleDebug :app:lintDebug
```

JVM-тесты используют канонические `tests/fixtures/mobile_relay/` и `ios/CourtCore/Tests/CourtCoreTests/Fixtures/`
напрямую, без дублирования тестовых ключей и снимков.

## Границы текущего среза

Android Keystore, persistent outbox/high-water storage, HTTPS/pinned TLS, relay/Telegram transports, сканер QR,
экран реестра, лицензия/роль, фоновые задачи и устройственная приёмка ещё не реализованы. Launcher прямо сообщает
об этом и не содержит неработающих кнопок. INTERNET и CAMERA пока не запрашиваются. Наличие CI APK не означает
подписанный release, готовность Google Play/RuStore или проверку на Android-устройстве.
