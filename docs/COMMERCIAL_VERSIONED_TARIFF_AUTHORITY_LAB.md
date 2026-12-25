# Управляемый сервером тариф: неизменяемые версии, будущая цена

База exact commercial convergence
`f50f3968692a182e310bc6eaf17c9fe2e0a8b698`,
tree `22221f1136345b01e5e4df21269c29d805382cbe`, 1014 raw.
Только независимый test-only lab. Не изменяет runtime, действующий VPS,
оплату, админку, личные/коммерческие программы. Не создаёт реальные QR,
платёж, чек, лицензию, уведомление или новое условие договора.

## Требование владельца

Поставщик CourtMonitor вправе назначать / изменять цену **будущих**
периодов. Текущая исходная версия тарифа — 2000,00 RUB / 30 дней,
семь пробных дней без карты. Одно место ПК плюс телефон, безлимит дел.
Ни изменение цены, ни уведомление не продлевает подписку и не означает
согласие клиента на списание. Ранее оплаченный период сохраняется без
перерасчёта; ранее созданный платёжный заказ/QR остаётся на тех условиях,
которые были зафиксированы при его создании. Не повторять оплату
автоматически. Новый тариф применяется к новому заказу по истечении
даты вступления, после уведомления/показа точных условий и явного
акцепта суммы и версии. Точная договорная модель, способ и срок
предварительного уведомления должны согласовываться отдельно;
60 секунд в lab — только удобная проверочная величина, не оферта
и не правовая рекомендация.

## Аудит существующего exact source

- `server/admincenter/accounts.py:19,232,465`: PRICE_RUB=2000.00,
  initial price в firm.tariff при регистрации; status отдаёт цену
  из этого же per-firm JSON и fallback константы. Это не глобальный
  versioned tariff. Trial=7 и period=30 отдельно.
- `server/admincenter/personal_checkout.py:74–91`: если order уже
  существует, сверяются идентификаторы; если нет, amount/period
  берутся из payment_details(firm). `storage.py:730–772` создаёт
  неизменяемый snapshot и проверяет повтор по точному tuple.
  Уже есть single-pending для браузера + rate limit 5 новых/час.
  Сохранить эти свойства, не переписывать старые Orders или фирму
  при изменении глобального тарифа.
- `server/admincenter/fiscal_ledger.py:208,212,247`: C908
  full-sale synthetic proof намеренно требует PRICE_RUB, 30 days,
  точную сумму 2000,00 и собственный read snapshot; это отдельный
  верный контракт только для исходной модели. Для разных версий
  будущая reviewed proof должна привязываться к immutable order+tariff
  version+receipt/credit evidence, не к текущему тарифу и не
  удалять строгие условия. Точка ещё отличается отдельными
  operationId/paymentId/transactionId; никакого alias ID.
- `server/admincenter/staff.py:338,362`: подтверждённые поступления
  фильтруются по сумме 2000,00 и вычисляются count * 2000. Так нельзя
  считать после смены цены; future canonical query суммирует только
  фактически подтверждённые точные snapshot amounts integer kopecks
  (без возвратов, с linkage и без review holds), не новую цену и не
  произвольные ручные продления. Старая сводка не расширена в lab.
- `server/admincenter/static/account_cabinet.js:111` уже отображает
  server price_rub+period_days, но :176–179 имеет существующий
  autoresubscription consent; отдельная manual-SBP release gate
  должна исключить автосписание/сохранение карты. Версия и цена
  authenticated server offer нужны и для Windows-кабинета: нельзя
  скрыто переходить на fallback 2000 или устаревшие цифры сайта.
  Сайт/лендинг отображает объявленную текущую цену и дату изменения,
  а authoritative финальная сумма — из authenticated offer, не
  редактируемое поле клиента; оферта не обещает неизменный навсегда тариф.
  Файл будущего сайта находится в отдельном направлении и не менялся.

## Проверенное синтетическое ядро

`server/tests/versioned_tariff_lab.py`: test-only tables с префиксом
lab_tariff в отдельной временной SQLite с явным marker и
`COURTMON_LICENSE_MODE=development`. Запрещены реальные аккаунты/платежи,
не используется live stage. Подключены настоящие C908/F50 Accounts и Staff
(вход с действительной MFA и role owner/support), не передаваемый извне
булев флаг роли. Ни один runtime endpoint или production migration не меняется.

- Owner создаёт immutable proposal с ожидаемой последней версией,
  новой суммой в целых копейках, будущим UTC effective_at, digest
  точных условий. Support/неавторизованный сеанс не могут создать.
  Owner подтверждает конкретный ID+digest и explicit true, в одной
  BEGIN IMMEDIATE транзакции проверяется актуальность версии и
  положительный интервал до даты действия; stale proposals отклоняются.
  Повтор той же операции идемпотентен, второй конфликтующий вариант
  не публикуется. Версии append-only, будущие даты строго возрастают,
  повышать и снижать стоимость можно. Уже опубликованная версия
  не редактируется задним числом; отмена запланированного изменения
  пока не реализована, нужна отдельная audited successor/cancel policy.
- Публичность предложения здесь означает сохранённую published_at
  версию, не реальную рассылку. Offer возвращает текущую и ближайшую
  предстоящую версии. Per-account observe_notice моделирует реальный
  показ точной версии авторизованному клиенту, не delivery email/SMS.
  Exact digest/identity, audit marker; для версии >1 quote невозможен
  без соответствующего marker. Новые клиенты после effective date
  увидят действующую цену до явно выраженного акцепта. Для существующих
  клиентов реальное своевременное уведомление должно быть доказуемым,
  связь с terms version, отсутствие отметки не трактуется как согласие.
- Quote фиксирует exact account/version/amount/currency/period,
  digest, shown_at и срок. При уже известной будущей версии срок
  заканчивается не позднее её effective_at; если новая версия
  опубликована после quote, проверка current version в момент
  accept всё равно блокирует устаревшее предложение.
- Explicit consent с точным quote/version/amount/RUB/30d и digest
  создаёт snapshot consent+actual F50-shaped payment_orders в одной
  SQLite write transaction, включая audit. Провайдер в fixture
  называется synthetic-tariff-lab, не существующий provider; no-save,
  manual, не создаётся никакой реальный checkout. Нельзя взять
  quote другого пользователя, подменить сумму/USD/период, создать
  повторный заказ с разными данными, использовать истёкший/старый
  quote. Повтор exact order ID возвращает предыдущую immutable цену
  даже после истечения quote и даты смены тарифа, только при
  действующей авторизации. Не переиспользуем уже существующие legacy
  order IDs, не модифицируем их; история pay_until/firm.tariff/trial
  не меняется. Canonical existing Storage.create_payment_order
  отдельно проверен на неизменном legacy snapshot.
- Сохранены single-pending/rate limits в том же transaction, в
  том числе два разных quote одновременно не создают два pending.
  Старый pending QR сохраняется, для нового заказа нужно сначала
  сверить его судьбу. Test-only cancelled fixture не вызывает реальный
  возврат или отмену.
- Audit append-only events propose/publish/notice_seen/accept_order,
  actor IDs, digest, version, amount, UTC time; никакого raw session,
  credentials, карты или court data. SQL ordinary UPDATE/DELETE
  guard на lab-таблицах; это не cryptographic tamper-evident audit
  или защита от DB admin, production требуется отдельная гарантия.
  Order binding corruption detection отказ в retry. Не передаются
  реальные персональные данные.

## Реальный следующий этап (не выполнен)

1. Review separate schema migration/version table on canonical DB,
   backup/restore, durable invariants (including unauthorized SQL
   mutation and multi-process), migration of historical snapshots:
   don't infer prior tariff ID if unknown, preserve historical
   amount/currency/period and legacy identity. Keep payment provider
   and receipt proof separate; automatic charge disabled.
2. Owner-only private admin commands through protected canonical
   writer, MFA re-auth, CSRF, explicit proposal/confirm and idempotent
   actor-bound commands, durable audit. No public admin write route.
   Existing private staff pilot remains read-only. Notification worker
   records exact terms version/evidence; minimum notice policy
   independently reviewed; if delivery/acceptance unknown do not create
   new priced order. No contact sent in this lab.
3. Real account status/Windows checkout, landing price projection and
   explicit accept at authenticated user session, canonical transaction
   migration from exact snapshot/quote; no new API while production
   fiscal gate still blocks. Existing account payment route's
   rate/pending/protected origin/session safeguards retained. Real
   desktop authenticated session binding, browser origin/CSRF, per-account
   registration, legacy-client fallback and user-visible review flow
   must be tested separately (lab uses actual authenticated web sessions).
4. Independent bank/receipt approval, version-bound fiscal and
   payment/order/credit linkage, exact mixed-price staff aggregate,
   refunds/stale callbacks/duplicate payment atomics, invoice/check
   product name/classification. No new provider/Tочка setup, no
   production key, no mutations to current VPS or canonical data.

## Evidence

13 unique exact native unittest on unprivileged Linux with synthetic
SQLite and throwaway keys, no skipped tests, actual Staff MFA role auth,
Accounts login, transaction + restart/two threads, stale authorization
and tampering checks. Includes actual previous Storage order creation
and immutable retry; no actual paid transaction/provider/settled QR.
Socket connect/connect_ex/bind/listen/DNS blocked. Runtime subset exact
35 raw pre/post; docs and two lab files only. No public API/browser,
actual notification, production server/admin, real database or payment.
