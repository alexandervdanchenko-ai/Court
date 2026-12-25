# ЮKassa как резервный вариант: ручной СБП и независимый чек

Base exact commercial `02c03ef819f6ab6bdb7a3fe5a264a38b2b28acd3`,
tree `518a1b03c33b535429f998f1c20d277ac78ef2a7`, 1020 raw.
Только synthetic contract lab, no runtime changes. Владелец рассматривает
регистрацию ЮKassa. Аккаунт не создан, live API не вызывался; никаких
ключей/договоров/платежей/чеков/реальных пользователей. Точка и ЮKassa
остаются альтернативами до письменных условий. Действующий VPS и
тариф 2000 ₽/30 дней, семь бесплатных дней без карты не изменены.

## Что уже было в exact source

- `server/admincenter/yookassa.py` — фиксированный HTTPS origin, Basic
  Auth, timeout, запрет redirects, requests.Session.trust_env=False;
  `fetch_payment` GET по id; `create_payment` POST со стабильным
  Idempotence-Key и запретом production POST, требует test_ prefix
  и payment.test=true от API. Prefix — дополнительная защита, не
  независимая авторизация. Реальная GET проверка провайдера ещё не
  означает наделение правом выдачи лицензии.
- `personal_checkout.py:43–120`: оплата в действующем личном кабинете
  через один order UUID4, immutable order amount/currency/period,
  exact owner/merchant/mode, `payment_method_data.type=sbp`,
  capture=true, redirect, return URL, metadata order_id и firm_id,
  allowlisted HTTPS checkout host. Stable key=order_id retry, не
  создавать новый POST после 23h неизвестного результата (официальная
  идемпотентность 24h). Existing browser single-pending + bounded
  checkout rate; desktop bearer сейчас допускает до 5 новых/час и
  single-pending только для браузера — перед реальным релизом нужен
  одинаковый строгий manual pending policy для ПК.
- `app.py:498–552` webhook вызывает authenticated payment GET, сверяет
  возвращённый id, статус, exact local order; webhook JSON/redirect
  не определяет сумму. `storage.py:826–925` сверяет merchant/shop,
  recipient, metadata order/firm, exact amount/RUB, status and paid,
  SBP, immutable provider payment ID, duplicate payment/idempotent
  atomic local credit and refund hold. `reconciliation.py` GET
  known-order exact id, bounded scheduler reservation and unknown
  expired orders requiring review. Не дублируем эту реализацию.
- **Неподключённые/неподтверждённые границы**: нет реального receipt
  request или GET receipt adapter; fiscal ledger пока лишь explicit
  synthetic normalized expectation/observation. Legacy webhook/
  observe получает authenticated payment, но может зачислить внутренний
  legacy test fixture без полного независимого receipt proof и
  исторический метод/test provenance не фиксируется как доказательство.
  Production POST блокируется; текущий licensing-only stage запрещает
  provider keys. Не активировать live GET/webhook или реальную выдачу
  на этой базе. Public webhook требует отдельного ingress/rate limiting,
  duplicate queue и безопасной проверки источника до обращения к API;
  текущая повторная проверка ответа GET сохраняется всегда.
- Существующие UI/save_method/renew.py/autorenew пути могут сохранять
  способ оплаты. Александр хочет ручное продление: до боевого релиза
  исключить автосписание, saved method ID, save_payment_method=true,
  recurring worker/consent в реальных checkout/UI, без удаления
  исторических пользовательских данных. Существующий default false
  не доказывает отключение всех путей. Новый versioned tariff 02c
  synthetic-only и не связывает новые реальные checkout.
- `fiscal_ledger.py` & `versioned_tariff.py`: точное синтетическое
  proof payment + receipt + immutable policy/price snapshot, legacy 2000,
  current price not used for old orders. Никаких изменений или
  ослабления identity, refund, test or receipt gates в этом lab.

## Документированный сценарий ЮKassa

Для интернет-оплаты СБП: POST /v3/payments с amount RUB, payment_method_data
type sbp, capture=true (одна стадия), confirmation redirect+return_url,
уникальный Idempotence-Key, metadata order_id/firm_id; ручной платёж
не передаёт payment_method_id/payment_token или save_payment_method=true.
Исходная цена берётся из immutable согласованного заказа, а не из
webhook/клиента или текущего тарифа. Оплачивается на готовой странице
по `confirmation_url`: QR отображает ЮKassa на ПК, на телефоне список
банков. Это не raw SBP QR API; не выдавать QR произвольной ссылки за
банковский QR. Не использовать offline pos_links, у них другие условия
и нет необходимой части интернет-фискализации. Срок оплаты СБП по
публичным docs — 1 час, тогда как идемпотентность API — 24 часа;
срок истечения пользовательской страницы **не** разрешает создавать
новый заказ, пока предыдущий payment status не проверен. Не путать
capture с автосписанием: capture=true завершает один добровольно
подтверждённый платёж, не recurring.

Подтверждённый платёж: GET /v3/payments/{payment_id} через тот же
аутентифицированный магазин; exact id, order/firm/recipient,
amount RUB, test/live provenance must match incoming environment,
status=succeeded AND paid=true, payment_method.type=sbp AND saved=false,
no refund/hold. income_amount — после комиссии, не сумма заказа/чека.
Отдельный сбп_operation_id не подменять provider payment_id. Redirect
возврата пользователя не доказывает результат. Webhook event only hint
and GET authoritative, no credit by untrusted JSON. Документировано
повторное получение того же эффекта до 24h, а после этого POST
может быть новым; удержание прежнего 23h cutoff и ручная сверка
неизвестного результата важны.

Чеки: если используется «Чеки от ЮKassa», в том же запросе payment
передаётся receipt с позициями и email для отправки чека. Для другой
кассы сценарий может отличаться: отдельно подтверждаются политика
продажа/предоплата/зачёт/возврат, предмет расчёта, VAT и договор продавца.
Обычный payment.succeeded не означает зарегистрированный чек.
receipt_registration — useful status hint, но для имеющегося
консервативного full-sale proof нужен **отдельный** exact
GET /v3/receipts?payment_id=... и GET /v3/receipts/{receipt_id}.
Receipt object содержит id, type, payment_id, status и fiscal
registration fields, items/amount/quantity/payment_mode/payment_subject.
Для статуса succeeded (зарегистрирован) сверяются exact payment linkage,
same authenticated merchant context, receipt id, сумма и согласованная
классификация. В общей схеме некоторые fiscal/settlement поля optional;
в narrow fixture отсутствие нужного свидетельства не превращается
в proof. Pending/canceled, отсутствующий чек, неоднозначный список,
частичный/полный refund — отдельная сверка, не автоматический credit.
Возврат имеет отдельный refund_id, status pending/succeeded/canceled,
сумму/currency и при необходимости refund receipt_registration;
GET refunds?payment_id=... и refund receipt ID должны быть учтены,
не полагаться на один payment refunded_amount (может отсутствовать
при отсутствии успешных возвратов). Не создавать возврат автоматически.

Официальные источники, проверены 25.12.2026:
[Интернет-СБП](https://yookassa.ru/developers/payment-acceptance/integration-scenarios/manual-integration/other/sbp),
[Формат API и идемпотентность](https://yookassa.ru/developers/using-api/interaction-format),
[Webhook](https://yookassa.ru/developers/using-api/webhooks),
[Жизненный цикл платежа](https://yookassa.ru/developers/payment-acceptance/getting-started/payment-process),
[API Payment/Receipt/Refund](https://yookassa.ru/developers/api),
[Чеки при платежах](https://yookassa.ru/developers/payment-acceptance/receipts/54fz/yoomoney/payments),
[Чеки при возвратах](https://yookassa.ru/developers/payment-acceptance/receipts/54fz/yoomoney/refunds),
[Параметры чеков](https://yookassa.ru/developers/payment-acceptance/receipts/54fz/yoomoney/parameters-values),
[Возвраты](https://yookassa.ru/developers/payment-acceptance/after-the-payment/refunds),
[Реестры](https://yookassa.ru/developers/payment-acceptance/after-the-payment/reports).

## Ограничение настоящей песочницы

Официальные [тестовые магазины](https://yookassa.ru/docs/support/merchant/payments/implement/test-store)
и [быстрый старт](https://yookassa.ru/developers/payment-acceptance/getting-started/quick-start)
указывают тестирование оплаты картой и ЮMoney, **не СБП**. Тестовые
чеки могут идти в тестовую кассу, не реальному оператору. Нельзя
подтверждать реальное принятие SBP/QR по synthetic fixture или тестовым
карточным платежам. Даже если ЮKassa регистрация/тестовый магазин
доступны до договора, реальный SBP acceptance только после отдельного
согласованного merchant onboarding и отдельно одобренной операции.
Денег test shop не перечисляет; test/live keys, webhook URLs, orders
и fiscal contexts нельзя смешивать.

## Реализовано только в новом test-only lab

`server/tests/yookassa_receipt_readback_lab.py`: pure normalized
synthetic context, immutable order and approved fixture policy, exact
payment GET before + complete receipt-list + exact detail GET +
complete refund-list + payment GET after; bounded fresh bracket,
same synthetic merchant/gateway, exact requested IDs/type/status,
no-save SBP and receipt amount/items/settlement, mandatory synthetic
fiscal registration metadata. Strict duplicate JSON check, no guessed
missing/partial pages, no mixing list/detail/provider, no stale/foreign
receipt/refund, no raw payload or card/fiscal/PII stored or returned.
The modeled authenticated GET metadata is only test-harness evidence,
not a real authenticated HTTP transport or signature; sequential GET
does not create atomic provider snapshot. Any later refund requires
independent recheck and existing hold handling. No API credentials,
real endpoint, route, provider callback or mutation in the pure
normalizer. Returns existing typed SyntheticPaymentEvidence and
ReceiptObservation only; entitlement_allowed is always false.

Tests use exact existing Storage and FiscalLedger local synthetic
fixtures: normalized payment+receipt alone cannot prove linked
credit; after exact simulated credit, earlier canonical full-sale
predicate can verify synthetic proof. Replays produce one credit/receipt.
Versioned 2500.37 synthetic order proof uses immutable snapshot/policy,
production or disabled versioned gate denies. Preserve all runtime
source and old receipt/price constraints. 10 exact Linux unittest
passed, no skips, socket connect/connect_ex/bind/listen/DNS blocked.
Not a real provider or application acceptance.

## До подключения — спросить у ЮKassa

1. Условия и комиссия интернет-СБП, «Чеки от ЮKassa», возможные
   фиксированные ежемесячные расходы, сроки/комиссия
   перечисления/возврата, договор, статус продавца, торговая точка,
   привязанный расчётный счёт/валюта и типы разрешённых платежей.
2. SBP on merchant and one-time manual renew with no saved methods;
   не подключать автоплатежи. Отдельные test/live shop IDs and keys,
   test webhook URL, actual HTTPS readiness. Старые ключи/платёжные
   данные в код/лог/чат/GitHub не помещать.
3. Подтверждённый кассовый сценарий для подписки, фискальные
   классификации с бухгалтером/юристом, статус чека, фискальный ID,
   refund/advance/settlement receipt and reconciliation. В fixture
   full_payment/service/vat_code=1 — исключительно тестовые значения,
   не юридический вывод об агентстве.
4. Реальный SBP QR/redirect workflow, exact confirmation host,
   full merchant-specific readback and separate receipt status,
   refund/replay/pagination/stale readback, failure before commit,
   version-specific immutable amount and idempotent order.
5. Canonical migration with actual test/live provenance, manual payment
   only, secure webhook ingress, same-pending policy on desktop/mobile
   and web, mixed-price fiscal/financial reconciliation with real
   merchant evidence. Подключение только после независимой проверки
   и отдельного решения пользователя.

All payment activation remains blocked on the deployed licensing-only
pilot; this lab does not change it.
