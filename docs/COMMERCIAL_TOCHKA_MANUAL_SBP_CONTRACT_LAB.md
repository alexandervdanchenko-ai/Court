# Точка Банк: ручная ежемесячная оплата через СБП с чеком

**Только независимый синтетический контракт, база C908 e52903b.**
Александр отправил заявку на интернет-эквайринг и «Чеки». Ответ банка,
юридическая договорная модель, реальная торговая точка, комиссия, тариф
фискализации и доступы не подтверждены. Код не обращается к банку даже
в песочнице, не создаёт реальные ссылки/счета, не принимает платежи,
не оформляет чеки/возвраты, не продлевает лицензии. Ни действующий сервер
licensing-only, ни коммерческая база или публичные маршруты не изменены.

## Выбор сценария

- Одна лицензия юриста, один ПК плюс телефон, семь пробных дней без карты.
  После пробного периода клиент сам оплачивает на ПК 2000,00 RUB
  за каждые 30 дней; не автосписание, не iOS IAP, не сохранение карты.
- Обычный C2B динамический QR на СБП через базовый SBP API не оформляет
  кассовый чек: банк прямо относит фискализацию к ответственности
  продавца. Поэтому для выбранной схемы нужен **интернет-эквайринг
  с фискализацией**, с подтверждённым подключением партнёра «Чеки».
- QR в кабинете ПК должен вести на согласованную платёжную ссылку
  эквайринга с одноразовой привязкой к заказу, а не на произвольный
  обычный банковский QR. Документация не подтверждает, что API возвращает
  непосредственно QR-код СБП для link-with-receipt: отображение QR и
  UX оплаты нужно проверить с банком. QR со ссылкой и QR платёжной
  системы — не одно и то же. Точные платёжные домены и URL allowlist,
  открытие в браузере телефона и редиректы верифицировать после
  подключения; нельзя доверять произвольному URL из вебхука/клиента.

Официальные источники (проверены через индексированные страницы 25.12.2026):
[Интеграция интернет-эквайринга](https://developers.tochka.com/docs/tochka-api/internet-acquiring-integration);
[СБП и ЦР](https://developers.tochka.com/docs/tochka-api/opisanie-metodov/sbp-sistema-bystryh-platezhej);
[Платёжные ссылки](https://developers.tochka.com/docs/tochka-api/opisanie-metodov/platyozhnye-ssylki).

## Минимальный подтверждённый API-контракт

1. Отдельная регистрация магазина через интернет-банк завершена, когда
   Get Retailers показывает REG + isActive=true, merchantId и доступный
   sbp, cashbox подключена. CustomerCode бизнеса и merchantId должны
   быть закреплены за конкретным договором и расчётным счётом. Изоляция
   авторизации: JWT для одной собственной компании, минимальные
   ReadCustomerData / ReadAcquiringData / MakeAcquiringOperation.
   ManageWebhookData нужен отдельно для управления подпиской webhook,
   не выдавать избыточные права подписи, перевода/балансов/выписок.
   JWT для вызова API и RSA-подпись входящего webhook — разные назначения.
2. Создать локальный неизменный заказ с UUID, exact account, 2000,00
   RUB / 30 days, manual, no-save, срок, версия налоговой политики,
   уникальный paymentLinkId. Не использовать email в ID заказа.
3. Create Payment Operation With Receipt, POST
   /uapi/acquiring/v1.0/payments_with_receipt. Data включает
   customerCode, merchantId, amount, purpose, paymentMode=["sbp"],
   saveCard=false, preAuthorization=false, paymentLinkId, Client.email
   и Items. taxSystemCode, vatType, paymentObject, paymentMethod и
   возможное Supplier задаёт юридически/бухгалтерски согласованная
   политика; synthetic lab использует лишь условный full_payment,
   service, usn_income, none; это **не выбор режима/ставки для агентства**.
   Если требуется предоплата и затем зачёт, нужны оба корректных чека,
   не подмена их одной операцией.
4. Сохранить подтверждённый response operationId рядом с ранее
   записанным order/paymentLinkId. Никаких новых попыток создания
   после неоднозначного timeout: документация говорит, что повторный
   paymentLinkId отклоняется, но не обещает безопасного идемпотентного
   POST. Разрешение неизвестного результата через ограниченный по датам
   Get Payment Operation List и точную привязку (без догадок и без
   нового заказа) либо ручная сверка. Политика повторов ещё требует
   теста на фактической песочнице.
5. Webhook acquiringInternetPayment: JWT в исходном text/plain (не JSON),
   RS256 с публичным JWK банка по отдельному официальному адресу,
   валидный TLS/443; документировано до 30 повторных доставок с
   интервалом 10 с при не-200, плюс тестовое событие при регистрации.
   Нельзя засчитывать по подписи, redirect/callback, тексту SMS, чеку
   клиента или одному APPROVED. Подпись — только основание поставить
   нормализованный сигнал на сверку. Не хранить сырой JWT, полные
   банковские ответы, контактные данные, токены или картовые поля.
   Официальная страница событий acquiringInternetPayment была
   недоступна напрямую через поиск; exact payload-контракт и ротация
   ключей не полностью проверены, поэтому lab не интерпретирует claims
   как финансовое событие и не регистрирует реальный webhook.
6. Get Payment Operation Info, GET
   /uapi/acquiring/v1.0/payments/{operationId}: точный ранее сохранённый
   operationId, ровно одна операция, совпавшие customerCode,
   merchantId, paymentLinkId, amount, paymentMode, preAuthorization.
   Только APPROVED + paymentType=sbp (digitalRuble может прийти даже
   на ссылку СБП, в модели пользователя это не авторизованная оплата),
   отдельные paymentId и transactionId, paidAt/createdAt и однозначная
   история Order approval. Не предполагать, что идентификаторы равны.
   Документация GET не содержит currency или банковский accountId;
   описание продукта указывает рубли, но это не независимая
   аттестация конкретного счёта/валюты/зачисления.
7. Get Payment Registry по customerCode, merchantId и дате содержит
   суммы, комиссии, возвраты; он помогает сверить поступления и
   комиссии, но не является сам по себе чековой реестровой записью.
   Отдельно нужна авторитетная привязка банка к расчётному счёту и
   подтверждение валюты/суммы, с учётом комиссии. Не путать brutto,
   netto и факт зачисления. Не опрашивать банк на каждом открытии
   клиента, использовать ограниченную очередность сверки и ретраи.
8. Refund Payment Operation требует operationId и допустимый размер
   возврата; полный/частичный возврат или ON-REFUND/WAIT_FULL_PAYMENT
   не являются основанием для новой выдачи лицензии. Сохранять hold
   до подтверждённой сверки. Поздний повтор APPROVED не отменяет
   ранее зафиксированный refund. Возврат цифрового рубля API не
   поддерживает (ручная процедура банка), а в этой схеме он вообще
   не считается разрешённым способом оплаты.

Ссылки на официальное описание:
[JWT доступа](https://developers.tochka.com/docs/tochka-api/algoritm-raboty-s-jwt-tokenom),
[Вебхуки](https://developers.tochka.com/docs/tochka-api/opisanie-metodov/vebhuki),
[Create Payment Operation With Receipt](https://developers.tochka.com/docs/tochka-api/api/create-payment-operation-with-receipt-acquiring-v-1-0-payments-with-receipt-post),
[Get Payment Operation Info](https://developers.tochka.com/docs/tochka-api/api/get-payment-operation-info-acquiring-v-1-0-payments-operation-id-get),
[Get Payment Operation List](https://developers.tochka.com/docs/tochka-api/api/get-payment-operation-list-acquiring-v-1-0-payments-get),
[Справочник методов платёжных ссылок](https://developers.tochka.com/docs/tochka-api/api/rabota-s-platyozhnymi-ssylkami),
[История API](https://developers.tochka.com/docs/tochka-api/changelog).
Приведённые формы синтетические и намеренно узкие: неизвестные/лишние
поля, невозможность сопоставить ID, неподтверждённое состояние или тип
платежа не превращаются в положительную выдачу лицензии.

## Что нужно получить от Точки и партнёра «Чеки»

- Письменные условия подключения, комиссия за СБП и эквайринг, размер
  платежей/абонентской платы кассы/ОФД/ФН, условия и сроки зачисления,
  процедура частичного/полного возврата и возвратного чека, без
  первоначальных вложений, как желает владелец.
- Подтверждённая регистрация именно выбранной торговой точки, режим
  фискализации, договорный продавец и счёт/валюта; точные справочные
  fingerprint/идентификаторы, API scopes и песочница. Сценарий
  monthly manual SBP, без сохранения карты, не рекуррентный.
- **Отдельный доверенный интерфейс статуса каждого кассового чека**:
  какой API/партнёр возвращает registered/failed/pending, immutable
  fiscal ID, точную связь с operationId/paymentId/paymentLinkId,
  суммой/валютой, продавцом, видом чека (продажа/предоплата/зачёт/
  возврат), подтверждением регистрации/ОФД, процедурой исправления
  и ретраями. Поля Client/Items в ответе acquiring-info описывают
  параметры заказа, не зарегистрированный чек. Публичный GET
  acquiring-info не документирует самостоятельный receipt ID/status.
- Уточнить реальные платёжные URL, формат и допустимость QR
  link-with-receipt, точную схему payload webhook, rotation JWK,
  безопасное подтверждение тестового события, а также idempotency
  повторного создания, сверку неизвестного результата и возвратов.
- Согласование бухгалтером/юристом taxSystemCode, VAT, предмета/способа
  расчёта. Отдельный пользовательский экран оплаты и обработка
  ошибок без повторного выставления заказа.

## Реализовано только в этом lab

`server/tests/tochka_manual_sbp_lab.py`: чистый синтетический контракт,
обязательный explicit synthetic, только dummy привязка; маппинг запроса
with-receipt, generated fake RSA signature verification, строгий base64url,
запрет alg/key confusion/duplicate JSON/expired tokens, только digest
notification hint; уникальные local link/operation/payment/transaction,
точная wire сумма, readback APPROVED и история approval/hold. Дедупликация
и hold в памяти, не долговечны, не многопроцессны, не canonical ledger.
Никакого HTTP, endpoint, API token или банковского ключа. `Evidence`
никогда не возвращает receipt_proven=true или entitlement_allowed=true.
Прямое включение тестовой модели в production запрещено.

C908 fiscal full-sale proof не изменён. Он намеренно связывает
expected.operation_id==payment_id в прежней синтетической модели;
у Точки эти ID различны вместе с transactionId. Для будущей реальной
интеграции требуется reviewed canonical migration с явным отдельным
операционным, платежным и фискальным ID, атомарным кредитом, уникальными
провайдерскими ключами, сверкой возврата и receipt evidence. Не ослаблять
проверки ради подгонки нового провайдера; отдельно протестировать
дубли, гонки, падение после POST/COMMIT, новую доставку после рестарта,
устаревшие/конфликтные ответы, частичные возвраты и восстановление.

11 exact unittest на unprivileged Linux пройдены, с запрещёнными
socket connect/connect_ex/bind/listen/DNS. Подтверждены только
синтетические проверки, не банк, не касса, не реальные контакты. Проверено
что production fiscal gate и licensing-only preflight по-прежнему
блокируют новые платежи и payment provider creds. Следующий этап
после ответа банка: отдельная тестовая интеграция песочницы, точный
фискальный readback и независимый canonical transaction gate. 
