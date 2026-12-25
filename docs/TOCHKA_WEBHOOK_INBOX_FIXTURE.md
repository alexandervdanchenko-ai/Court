# Изолированный долговечный inbox webhook и polling

База: `2e1644d63b4f0dd19b6227538e60ed512cdfa25b`. Это отдельный
синтетический тестовый модуль, не импортируемый действующим приложением.
Не меняет order/ledger, лицензии, реальный банк, nginx или webhook-registration.

## Модель

- Один заранее созданный синтетический ExpectedOrder. Никаких записей по
  неизвестному заказу или данным из запроса. WSGI endpoint только
  fixture.invalid и `/_fixture/tochka/webhook`, HTTPS-контекст, POST,
  ограниченный Content-Length, text/plain, без query/compression/chunked.
  Default disabled; конфигурация должна иметь ожидаемый fixture order,
  действующий одобренный RSA pin и подходящий inbox. Проверка RS256 и
  immutable order binding предшествует транзакции.
- В SQLite фиксируется одна строка: digest неизменяемого заказа,
  синтетические ссылки на order/operation, состояние, счётчик попыток,
  generation, lease token/deadline, dirty, due, next_poll и last_clock.
  Нет сырых JWT/claims, банковского токена, ключей, PII, customer/merchant
  в явном виде, карточек, суммы в отдельном поле, ответов GET, чеков,
  платежей и лицензий. Digest — не payment dedup и не кредит.
- `BEGIN IMMEDIATE` + FULL synchronous в отдельном disposable SQLite.
  Схема должна в точности совпадать, одна фиксированная строка с marker
  и binding. Файл создаётся исключительно в отдельной synthetic tmp
  директории с точным basename, без adoption/truncation; проверка reparse/
  symlink/hardlink предохраняет от случайного использования иной базы.
  Это учебная локальная изоляция, не доказательство production ACL.
- HTTP 200 только ПОСЛЕ commit: до commit rollback/503; потеря ACK после
  commit -> после reopen повтор видит существующую pending работу и 200.
  Pending duplicate не повышает generation и не сбрасывает backoff.
  Signed event while leased выставляет dirty; после текущего нормального
  GET требуется новый цикл, иначе возможна потеря уведомления во время GET.
  Signed event while review выставляет dirty в устойчивой ручной очереди,
  не снимает блокировку. Подпись не доказывает текущую оплату.
- Worker атомарно claim-ит одну pending работу, lease token/generation CAS.
  Следующий worker не может claim до expiry. Claim заранее расходует попытку,
  поэтому гибель worker не бесконечно продлевает цикл. Старый worker
  не может finish после lease expiry или смены token. При истечении lease
  следующая попытка отложена с backoff. Сбой после GET и до записи результата
  означает повтор независимого GET (не выдачу повторной лицензии).
- Учебные интервалы: lease 30 s, максимум 4 попытки на цикл, backoff
  5/10/20 s (степенной), min replay delay 5 s, periodic fallback polling
  300 s независимо от наличия webhook. Неидемпотентных финансовых действий нет.
  Retry pending или невозможного GET; refund/contradiction/ambiguous GET ->
  persistent review. Exhausted retries -> review без автоматического
  возобновления/обхода лимита повторными webhook. Ошибка часов назад
  блокирует изменение. Ненадёжные реальные wall-clock jumps и monotonic
  lease strategy остаются отдельным production gate.
- GET только из независимого фиксированного `FixtureReadback`, вызван
  по заранее сохранённому ExpectedOrder. Normalized approved evidence
  из синтетических IDs -> просто completed bookkeeping; ни receipt proof,
  ни credit, ни лицензии. Сырые claims статуса/метода не сохраняются:
  подписанный callback (даже противоречивый) только причина сверки.
  Review не автоматически возобновляется, по нему оператор увидит dirty
  после последующего события в будущем рабочем дизайне.

## Проверки

20 из 20 native Windows Python 3.12 tests passed. Использованы реальные
SQLite transactions на отдельных disposable fixture-файлах, delete-journal,
FULL synchronous; два worker threads с отдельными соединениями и
конкурентные callback threads. Проверены rollback до commit, потеря ACK
после commit, reopen, replay, in-flight dirty, lease expiry, stale CAS,
сбой между GET и finish, bounded retry без reset при replay, contention,
clock rollback, missing webhook periodic polling, review и отсутствие
сырых claims/PII в таблице.

Сбои симулированы исключениями до/после транзакции или пропуском finish,
а не реальным отключением питания, kill процесса или проверкой ОС
на потерю/повреждение диска. Два threads не равны двум отдельным процессам
Gunicorn. Тест использует контролируемый clock, одиночный заказ и
локально созданные RSA-ключи. Сетевой/процессный audit hook блокирует
socket/subprocess/os.system/os.startfile. Никакие реальные данные,
банковские webhook/API, рабочая БД, fiscalization или settlement не тронуты.
Временные файлы удаляются только по точным именам из проверенной директории.

## Необходимая следующая приёмка перед боевым ACK

1. Многозаказный durable inbox и outbox, действительный ingress с
   TLS и body/header/time/rate limits до Python, отсутствие чувствительного
   логирования, проверенные права службы, отдельный прогрев и
   multi-process SQLite lock / WAL или иной transactional store.
2. Устойчивый worker process, independent authenticated fixed-URL GET,
   safe clock/lease boundaries, bounded backlog, retry on 429/5xx с
   jitter, scheduler и alert для exhausted/manual review, оценка
   reconciliation coverage и расписание polling для открытых заказов.
   Реальный GET может отличать transient transport error от schema
   contradiction; эта классификация в fixture упрощена.
3. Точный documented format тестового webhook банка, политика ACK
   подписанного test-event, прохождение регистрации и проверка callback
   только с разрешения владельца. Не считать тестовое событие оплатой.
4. Production database migration с проверкой ACL и backup/restore;
   idempotent settlement отдельно (UNIQUE order/provider operation/payment/
   transaction/approval refs, immutable evidence + CAS); atomic credit и
   проверенная фискализация по договорённой политике. Ни inbox, ни
   сам по себе normalized approval не выдают лицензию.
5. Реальная process-restart и power-loss durability, lock contention
   под нагрузкой, concurrent callbacks/jobs, stale credentials, key
   rotation, recovery procedures. Не включать публичный endpoint,
   автоматическую регистрацию либо платежи до приёмки.

Официальные требования raw RS256/text/plain/HTTP 200 с повторной доставкой:
[вебхуки Точки](https://developers.tochka.com/docs/tochka-api/opisanie-metodov/vebhuki).
Независимый GET:
[интеграция интернет-эквайринга](https://developers.tochka.com/docs/tochka-api/internet-acquiring-integration).
