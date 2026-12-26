# Android enrollment / receiver / PC check: exact integration hold and preview contract

This source-only record reconciles the latest Android UI source and the ten
reviewed new E2E contract paths, but does NOT enable any Android production
feature. No compile, APK, camera/permission change, real QR, network, key,
route, device or actual account/data acceptance during this candidate.
Windows pilot and independent release acceptance remain primary.

## Exact source dependencies

- Latest Android source `95009a6eb6d8d73152987855b8655da4b868781e`, tree
  `be78c09712fb6df8d34821834de677809306dbf9` is the accepted source baseline:
  approved light/plum palette, bottom agenda tabs and typed clock corrections.
  Its older retained preview APK is not this head and not a production app.
- It descends `60df98740a5d8b0ea5da5a0dd2edd854fd54ca38` (existing dormant
  `SharedLinkPageReceiver`, exact blob `4b895c2e...`, previously 9 JVM checks)
  and `74ee2c558ceb98d820e8cbb59055a0f74825f28a` (server-only independent
  receiver bridge). Receiver page/1 assumes separately authenticated server
  responses; it is **not the new endpoint-to-endpoint encrypted delta**.
- Endpoint envelope `ea3a552868157ebc0aeb4b2f000cd24343b95b6e`: 37 Python,
  3 new JVM known-answer +9 receiver regression checks. Endpoint ceremony
  `39ae6a153082ff4131b78a1e5972e2a45ab0d2d1`: 32 Python, 3 JVM. Both are
  synthetic dormant; Kotlin files are **test-only**, not runtime Android codecs.
- Compare from 60df: exactly 32 Android-source changed paths versus ten
  additive E2E/ceremony paths, no overlap. The convergence may overlay those
  exact ten blobs on 95009 without overwriting existing UI/receiver code.
- Independent PC check reference `a20f3279f4b4143e9f22fa63b8c97eca27226121`
  (`server/tests/test_independent_phone_pc_check_contract.py`, 15 prior tests)
  permits only fixed `check_cases_on_pc`, owner confirmation and exact
  authenticated status. It is not a runtime endpoint or part of these ten
  paths. No arbitrary arguments, command shell, URL or file permission.

## Synthetic presentation contract and proposed labels

`android/core/src/test/.../CommercialEnrollmentPresentationContractTest.kt`
contains a test-only model (not compiled/executed in this candidate). It
parses structurally bounded, public test-vector offer text `cm-e2e1:` plus
canonical unpadded base64url; the prefix is proposed fixture syntax, not
approved QR format. The offer is **not authenticated by that parse**. No
actual scanner or clipboard, secret, public route or UI action is introduced.
The model accepts only a fake test receipt with matching pair/generation,
account digest, both explicit consents and ack status; production verification
must come from the separate trusted authority and exact cryptographic transcript.
Independent `SharedLinkPageReceiver` admission is supplied separately and
stages only complete synthetic page/1; no conversion from a pair QR to an
old server-readable page permission, no local data changes. The model labels
this as fixture staging, never actual synchronization. PC check status is
separately modeled as pending and exact acknowledged states, not completion
on clicking a button. It carries no execution or actual server route.

Future user-facing Russian labels (not yet implemented/rendered):

1. `Код считан. Подключение не подтверждено.` (structural parse only).
2. `Сверьте отпечатки на телефоне и ПК. Ожидается подтверждение владельца.`
3. `Подключение подтверждено. Данные ещё не получены.` only after both
   endpoint transcript/consent/key-confirmation/ack and current data authority.
4. `Синхронизация выполняется` / `Последняя подтверждённая синхронизация ...`
   only after authenticated complete delta and durable local stage, not QR,
   transport delivery or an old page/1 fixture. On timeout/revoke hide data
   and distinguish cached/stale from confirmed; never invent success.
5. `Проверить дела на ПК` is fixed and only after explicit user action plus
   separate capability. Immediately `Запрос ожидает подтверждения ПК`, not
   `Проверено`. Upon authenticated matching PC status: `Требуется подтверждение
   на ПК`, then `Проверка выполняется`, then `Проверка завершена на ПК` only
   after exact terminal acknowledgement. Declined, expired, revoked,
   rate-limited, failed and uncertain states are distinct. A lost ack/crash
   is not proof of completion or safe automatic retry.

## Runtime integration/release checkpoints, not accepted yet

1. Reconcile exact app build inventory/branch as above; do not merge legacy
   personal LAN/Telegram/read-only `ps1_` into commercial independent authority.
   `CommercialReaderActivity` (`efe5525` legacy disabled path) currently uses
   v3 `CommercialReaderGrant` / `PersonalReaderProtocol`; production build
   flag is false/empty origin. No safe data path exists by switching that flag.
2. Implement separately reviewed native endpoint certificate issuance/verification
   and Android Keystore capability, independent trusted account/device scope,
   explicit owner confirmation of displayed full fingerprint, pairing lifetime,
   rollback-safe durable one-use state. Existing MobileKeyAuthority is
   status/logout only. Do not widen it or fake a signed data grant.
3. Implement native Android runtime codec for the tested E2E format, actual
   endpoint-only secret storage and directional keys, strict replay/cursor/
   generation checks, atomic durable selected-link/event state and tombstones
   (shared view only, no local document/case deletion). The old page receiver
   can remain a regression fixture; it is not E2E transport.
4. Separately implement opaque HTTPS mailbox admission with live authority and
   revocation, per-account/device quotas, expiry and scoped auditable status
   replies. Independent PC check command must remain a constrained separate
   capability with local user confirmation and durable idempotency, not field
   in the delta codec. No permanent tunnel or arbitrary remote command.
5. Only after these gates, integrate the actual enrollment screen into the
   latest approved UI, with distinct current/expired states, account/logout
   and independent phone access. QR camera is optional; use existing safe
   platform UI or manual input and request permissions only when actually
   required and approved. Do not add any permission now. Do not send secret
   strings to logs, screenshots, clipboard history or analytics.
6. Run exact source/native offscreen tests in authorized isolated environment,
   then physical Android device pairing, app lifecycle, expired entitlement,
   PC replacement/phone independence, old QR/replay/tamper, offline/pending/
   lost ack/revocation/restart, local registry/document preservation, UI
   visibility and accessibility. Confirm no release camera/network route or
   production secret was accidentally added. No such test/build occurred here.

The agendaPreview build type remains the existing isolated source set with
INTERNET removed; no production/preview manifest, MainActivity, agenda UI,
Gradle build config or permissions are changed by this candidate. This is a
reviewable next-step contract only; real phone synchronization remains held.
