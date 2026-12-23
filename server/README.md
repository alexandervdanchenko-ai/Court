# Админ-центр лицензий «Мониторинг судебных дел»

Небольшой веб-сервис (Flask) на сервере владельца. Выдаёт фирмам-клиентам подписанные лицензии, принимает
оплату от платёжного сервиса и журналы диагностики. Отдельный компонент, не связанный с рабочей программой
на компьютере владельца.

> СЕРВЕР ПОКА НЕ РАЗВЁРНУТ. VPS в России ещё не арендован - это только код и инструкция. Запускать и проверять
> можно локально (встроенный сервер Flask и тесты через тестовый клиент), без реального сервера.

## Почему Flask, а не FastAPI

Клиентская часть проекта написана на стандартной библиотеке Python (`http.server`, синхронно, без asyncio и без
тяжёлых зависимостей). Flask - такой же синхронный минималистичный стиль; он уже есть в окружении, у него есть
встроенный тестовый клиент (`app.test_client()`), поэтому весь сервис проверяется локально без VPS. FastAPI тянет
asyncio, pydantic и httpx (которого в окружении нет) - это избыточно для четырёх эндпоинтов.

## Состав

```
server/
  admincenter/
    __init__.py      фабрика приложения
    app.py           эндпоинты (Flask)
    yookassa.py      создание платежа и проверка платежа повторным запросом к API ЮKassa
    renew.py         автопродление, dunning-повторы и события уведомлений
    storage.py       хранилище (SQLite): фирмы, ключи, установки, оплаты, журналы
    keys.py          подпись лицензий (Ed25519)
  keys/
    dev_ed25519_private.pem   ключ ДЛЯ РАЗРАБОТКИ (на бой заменить, см. ниже)
    dev_ed25519_public.pem
  admin_tool.py      инструмент владельца (ключи, продление, журналы)
  run.py             запуск (разработка) и объект WSGI для gunicorn
  requirements.txt
  tests/test_server.py
  tests/test_yookassa.py
  tests/test_paypage.py
  tests/test_renew.py
```

## Хранилище (SQLite)

- `firms` - фирма-клиент: наименование, тариф (`{"blocks": [...], "seats": N, "period_days": 30,
  "price": "1990.00"}`; цена необязательна), оплачено до (`paid_until`), статус (`active`/`blocked`),
  режим блокировки при неоплате (`lock_mode`: `hard` - полная, по умолчанию для новых фирм; `soft` - только
  фоновые функции, просмотр дел остаётся), случайный `pay_token` для публичной ссылки оплаты. Автопродление хранится
  в `auto_renew` (по умолчанию `0`), идентификатор привязки - в `saved_payment_method_id`; состояние dunning -
  в `renew_fail_count`, `last_renew_error`, `last_renew_attempt`. Отказ пользователя фиксируется отдельно в
  `auto_renew_disabled_at`. При открытии старой базы недостающие колонки добавляются, токены существующих фирм
  создаются один раз и в дальнейшем не меняются.
- `activation_keys` - ключи активации (не менее 50 символов разного регистра), привязаны к фирме.
- `installations` - установки (рабочие места) на конкретных компьютерах; их число ограничено тарифом.
- `payments` - учтённые оплаты (идемпотентно по `provider`+`ext_id`).
- `renew_payments` - создание/ожидание/успех автоплатежа для конкретного `firm_id`+`paid_until`; запись блокирует
  повторный платёж того же периода и сохраняет детерминированный Idempotence-Key.
- `diag_logs` - технические журналы диагностики (без паролей и персональных данных).

## Эндпоинты

- `POST /api/activate` - `{key, install_id, machine_info?}`. Проверяет формат и наличие ключа, статус фирмы и
  лимит рабочих мест; привязывает установку; возвращает `{license}` и, если владелец назначил роли, подписанное
  `{role}`.
- `POST /api/license` - `{key, install_id}`. Возвращает свежую подписанную лицензию (срок, тариф, статус) и
  подписанную роль только при наличии назначения. После `primary-clear` поле `role` отсутствует, и клиент при
  следующем успешном обновлении возвращается к автоматическим выборам.
- `GET /pay/<token>` - публичная страница оплаты фирмы: название, период, цена, число рабочих мест и `paid_until`.
  Неизвестный токен возвращает HTTP 404. Если цена не задана, вместо кнопки показывается предложение связаться
  с разработчиком. Данные дел, ключей и установок на страницу не передаются.
- `POST /pay/<token>/create` - создаёт платёж ЮKassa по цене и периоду из тарифа и возвращает HTTP 302 на
  `confirmation.confirmation_url`. Ошибка сети/API показывается на той же странице без продления подписки.
  При включённом автопродлении или отмеченном чекбоксе добавляет `save_payment_method=true`.
- `POST /pay/<token>/autorenew/on` и `POST /pay/<token>/autorenew/off` - электронное включение/отключение
  автопродления. Включение требует сохранённого способа оплаты; отключение работает всегда.
- `POST /api/webhook/payment` - webhook платёжного сервиса. Принимается только с верной подписью
  HMAC-SHA256 (заголовок `X-Signature`, общий секрет `WEBHOOK_SECRET`). Фирма определяется в порядке приоритета:
  `metadata.firm_id`, `firm_id`, `key`. Период продления берётся из `tariff.period_days`; параметр webhook
  `period_days` используется только для старого тарифа без этого поля. Если заданы `tariff.price` и `amount`,
  суммы сравниваются как `Decimal` с точностью до копеек. Несовпадение - HTTP 400 без продления и записи платежа.
- `POST /api/webhook/yookassa` - для `payment.succeeded` сервер повторно запрашивает платёж
  через API с credentials магазина. Принимаются только платежи, связанные с локальным `payment_orders.order_id`,
  созданным до вызова API. Проверяются ожидаемый магазин (`recipient.account_id`), ID, аккаунт, валюта,
  сумма, `paid=true`, статус и отсутствие возврата на момент зачисления. Цена и период фиксируются в заказе,
  а не берутся из текущего тарифа после оплаты. ID платежа, начисление срока и отметка выполнения заказа
  фиксируются одной транзакцией. Повтор того же уведомления не меняет срок и не заменяет новый способ оплаты старым.
  Создание оплаты использует тот же order ID в metadata и ключе идемпотентности; повтор той же формы не создаёт
  новый заказ. Для автосписания повтор с неопределённым результатом прекращается по истечении 23 часов
  (гарантия идемпотентности ЮKassa — 24 часа) либо при изменении способа оплаты.
  **Миграция:** не подтверждённые ранее ЮKassa-платежи без локального заказа не начисляются автоматически;
  их необходимо сверить вручную перед миграцией. Уже учтённые платежи не переучитываются. HMAC-маршрут
  не принимает provider=yookassa. Реконсиляция пропущенных callback, отмена/возврат после начисления,
  личный кабинет и платёжная приёмка с тестовым магазином остаются отдельными этапами.
- `POST /api/diag` - приём журналов диагностики; данные дополнительно обезличиваются на сервере.

Оба webhook идемпотентны по паре `provider`+`ext_id`. Отклонённый платёж не записывается и поэтому не мешает
позднее принять корректное уведомление с тем же `ext_id`.

Лицензия подписывается закрытым ключом Ed25519 сервера; программа-клиент проверяет подпись встроенным открытым
ключом (`courtmon/build_config.py`, `SERVER_PUBLIC_KEY_PEM`). Для коммерческой сборки значение создаётся генератором
`tools/packaging/generate_build_config.py`, а не переменной окружения пользователя. Правка срока или тарифа без
закрытого ключа невозможна - подпись перестаёт сходиться. В лицензию входит и режим блокировки `lock_mode`: на клиенте
он не смягчается локальной настройкой, а повреждение кэша лицензии не превращает `hard` в `soft` (последний
действительный режим запоминается).

## Страница оплаты клиента

Для создания платежей и проверки webhook задайте серверу переменные окружения:

```
YOOKASSA_SHOP_ID=<идентификатор магазина ЮKassa>
YOOKASSA_SECRET_KEY=<секретный ключ API ЮKassa>
PUBLIC_BASE_URL=https://license.example.ru
```

`PUBLIC_BASE_URL` - внешний HTTPS-адрес сервиса без завершающего `/`. Он используется в `confirmation.return_url`,
поэтому после оплаты клиент возвращается на свою страницу `/pay/<token>`. Если переменная не задана, адрес строится
из текущего HTTP-запроса (подходит для локальной проверки, но для боя лучше задать его явно). Секретный ключ нужен
только серверу и не передаётся в HTML или ссылку.

Владелец получает ссылку командой (при необходимости адрес можно передать разово через `--base-url`):

```
python admin_tool.py paylink 1
# https://license.example.ru/pay/<pay_token>
python admin_tool.py paylink 1 --base-url https://license.example.ru
```

`new-firm` также печатает готовую ссылку, а `firms` только напоминает команду `paylink`, не раскрывая токен в общем
списке. Для старых баз токен создаётся миграцией; `paylink` не меняет уже выданную ссылку.

Поток оплаты:

1. Клиент открывает ссылку и проверяет фирму, период, цену и текущий срок `paid_until`, затем нажимает «Оплатить».
2. Сервер отправляет `POST https://api.yookassa.ru/v3/payments` с Basic-авторизацией, `capture=true`, валютой RUB,
   `metadata.firm_id` и случайным UUID в `Idempotence-Key` (новый UUID на каждую попытку создания). Сумма и период
   берутся из тарифа фирмы; поля формы не могут их подменить. Клиент получает редирект на страницу подтверждения ЮKassa.
3. После фактической оплаты ЮKassa вызывает уже существующий `POST /api/webhook/yookassa`. Только этот webhook после
   повторной проверки платежа через API продлевает подписку; создание платежа и возврат клиента сами по себе срок не меняют.
4. Клиент возвращается на страницу оплаты. Если webhook уже обработан, там виден новый `paid_until`; иначе нужно подождать
   примерно минуту и обновить страницу. В кабинете ЮKassa для уведомлений нужно указать
   `https://license.example.ru/api/webhook/yookassa` и включить событие `payment.succeeded`.

## Автопродление и отмена (376-ФЗ)

Автопродление по умолчанию выключено. Для первой привязки клиент отмечает «Сохранить способ оплаты для
автопродления» либо владелец уже включил `auto_renew`: сервер добавляет в первый платёж только
`save_payment_method=true` (по документации ЮKassa `payment_method_data` для этого не нужен). После успешной
оплаты webhook сохраняет `payment_method.id`, если подтверждено `payment_method.saved=true`. Сама привязка не
включает списания: клиент отдельно нажимает «Включить автопродление» на той же странице.

При включённом автопродлении страница показывает срок следующего списания (не позднее `paid_until`) и кнопку
«Отключить автопродление». Электронный отказ через `POST /pay/<token>/autorenew/off` принимается всегда, даже если
сохранённый способ отсутствует; новые автосписания сразу прекращаются, уже оплаченный период сохраняется. Включение
без сохранённого способа запрещено. Владельцу доступны команды:

```
python admin_tool.py autorenew 1 on
python admin_tool.py autorenew 1 off
python admin_tool.py firms    # состояние, наличие способа (без его id), число неудач
```

### Задача автосписаний

`admincenter.renew.run_auto_renew(store, fetch=..., now=...)` рассчитана на периодический запуск внешним
планировщиком (например, cron или systemd timer) в том же окружении с `YOOKASSA_SHOP_ID` /
`YOOKASSA_SECRET_KEY` и `ADMINCENTER_DB`:

```
cd /opt/courtlic && . .venv/bin/activate
python - <<'PY'
import os
from admincenter.renew import pending_notifications, run_auto_renew
from admincenter.storage import Storage
st = Storage(os.environ.get("ADMINCENTER_DB", "admincenter.db"))
print(run_auto_renew(st))
print(pending_notifications(st))
PY
```

За 3 дня до окончания (и после него) задача создаёт платёж с `payment_method_id`, `capture=true`, суммой из тарифа
и `metadata.firm_id`. Ключ идемпотентности детерминирован фирмой, периодом и номером попытки. Пока платёж периода
находится в `creating`/`pending`/`succeeded`, новый не создаётся. После сетевой ошибки повтор использует прежний
ключ; после подтверждённого `canceled` - ключ следующей попытки, чтобы ЮKassa могла провести новый платёж.

Подписка продлевается только при `status=succeeded`: непосредственно из проверенного ответа API через общий путь
учёта платежа либо позднее через webhook для ожидающего платежа. При ошибках применяются паузы 1, 2, 4, 8 и 16
часов; после 5 неудач попытки прекращаются, `auto_renew` остаётся включённым, а причина доступна для диагностики.
Успешная ручная оплата или повторное включение через `autorenew on` сбрасывает ошибки и разрешает новый цикл.

### Уведомления

`pending_notifications(store, now)` возвращает JSON-совместимые словари `subscription_expiring` (за 7 и 3
календарных дня), `renew_failed` (после каждой неудачи) и `auto_renew_disabled` (после электронного отказа
пользователя). В событиях есть `event_id`, `type`, `recipients`, `firm_id`, текст и относящиеся к событию поля.
Функция не доставляет сообщения: почтовый/Telegram-канал должен сохранять отправленные `event_id`, чтобы повторный
запуск не отправил дубли. Для боевого магазина автоплатежи также должны быть разрешены ЮKassa.

## Инструмент владельца

```
python admin_tool.py new-firm "ООО Ромашка" --seats 3 --days 30 --period-days 30 --price 1990.00 --blocks civil,writs,cards --lock-mode hard
python admin_tool.py issue-key 1
python admin_tool.py extend 1 30
python admin_tool.py status 1 blocked
python admin_tool.py lock-mode 1 soft    # мягкий режим: только фоновые функции, просмотр дел остаётся
python admin_tool.py autorenew 1 on      # владелец: включить автопродление
python admin_tool.py autorenew 1 off     # владелец: отключить автопродление
python admin_tool.py paylink 1          # ссылка страницы оплаты для передачи клиенту
python admin_tool.py firms
python admin_tool.py installs 1
python admin_tool.py primary 1 phone-p --backup pc-b1,pc-b2 --worker worker-1
python admin_tool.py primary-clear 1  # снять primary и весь резерв; повтор безопасен
python admin_tool.py logs --firm-id 1
COURTMON_LICENSE_MODE=production LICENSE_PRIVATE_KEY="$PWD/keys/ed25519_private.pem" python admin_tool.py pubkey > ../courtmon_pubkey.pem   # открытый ключ для генератора конфигурации клиента
python admin_tool.py sign-webhook '{"firm_id":1,"ext_id":"p1","amount":"1990.00"}' --secret <секрет>
```

## Server-worker для назначенного phone-primary

Worker — отдельный процесс пакета `courtmon`, а не часть Flask-приложения. Он нужен только когда телефон назначен
primary, а удалённые команды и плановые проверки должен исполнять сервер. Используется **один worker на фирму**;
несколько копий с одним назначением запускать нельзя.

1. Выпустите отдельный ключ активации (`python admin_tool.py issue-key <firm_id>`). На сервере worker подготовьте
   отдельную учётную запись, рабочую копию с пакетом `courtmon/` и её Python-окружение, отдельный home и каталог
   секретов. Доступ к home и секретам должен быть только у этой учётной записи (на Linux — владелец и режимы `700`
   для каталогов, `600` для файлов). Не записывайте значения секретов в командную строку или историю shell.
2. В activation-key-файле хранится только ключ активации. В firm-key-файле — ровно 32 raw-байта либо base64/base64url
   ключа фирмы. Оба файла передаются по защищённому каналу provisioning; worker читает их в память и не сохраняет
   в SQLite. Для первичной активации выполните один цикл `--once` из корня рабочей копии:

```
python -m courtmon.server_worker \
  --home /var/lib/courtmon-worker \
  --server https://license.example.ru \
  --install-id worker-1 \
  --node-id worker-1 \
  --activation-key-file /etc/courtmon-worker/activation_key \
  --firm-key-file /etc/courtmon-worker/firm_key \
  --once
```

3. Убедитесь, что телефон и worker активированы (`python admin_tool.py installs <firm_id>`), затем назначьте роли
   из каталога `server/`:

```
python admin_tool.py primary 1 phone-install-id --backup pc-backup-id --worker worker-1
```

Worker и phone-primary должны получить роль с одинаковым nonce. После назначения запустите ту же команду без
`--once` под supervisor отдельной учётной записи; `--interval 60` задаёт период в секундах (допустимо 5–3600).
Адрес обязан быть HTTPS без учётных данных, query и redirect; секреты в аргументах не передаются.

Worker исполняет только команды живого phone-primary с совпадающей подписанной ролью и проверенным `author_node`.
Если телефон offline или primary уже перешёл к резервному ПК, worker ждёт и не становится резервным координатором.
Browser-only источники, добавление КАД/mos-gorsud через браузер, ГАС и личные кабинеты не поддерживаются; капча
требует ручной проверки. Cookie, профили браузера и секреты через синхронизацию не передаются, лицензионная
блокировка не обходится. Постоянный lease/backoff и планировщик не заменяют наблюдение за службой и ручную сверку.

**Реальный VPS, supervisor, файловые ACL и headless-проверки сайтов пока не проверены.** Перед эксплуатацией нужны
приёмка по `docs/SECURITY_CHECKLIST.md` (пп. 83–88), проверка связки с собранным iPhone и production-ключи.

## Запуск локально (разработка)

```
cd server
python -m pip install -r requirements.txt
python run.py        # http://127.0.0.1:8000
python -m pytest tests/ -q
```

## Боевые ключи и build-time конфигурация клиента

Ключи в `keys/dev_*` - только для разработки и тестов. Перед продажей на сервере создаётся рабочая пара и
закрытый ключ в репозиторий НЕ попадает (см. `server/.gitignore`):

```
cd server
openssl genpkey -algorithm ed25519 -out keys/ed25519_private.pem
chmod 600 keys/ed25519_private.pem
python admin_tool.py pubkey > ../courtmon_pubkey.pem
cd ..
```

В production путь к закрытому ключу задаётся явно переменной `LICENSE_PRIVATE_KEY`. В локальной разработке допустим файловый fallback; ошибочный явно указанный путь не скрывается dev-ключом. В клиент передаётся только ОТКРЫТЫЙ ключ. Из корня репозитория непосредственно перед
обычной командой PyInstaller создайте игнорируемый `courtmon/_build.py`:

```
python tools/packaging/generate_build_config.py --commercial \
  --public-key courtmon_pubkey.pem \
  --server https://license.example.ru \
  --build 412
```

`--build` необязателен. Если `updater.current_build()` должен вернуть номер сборки, передайте его генератору:
генератор полностью заменяет `_build.py`, а последующая перезапись этого файла другим шагом удалит параметры
лицензирования. Поэтому генератор должен быть последним шагом подготовки `_build.py` перед PyInstaller.
Сгенерированный модуль содержит `SERVER_PUBLIC_KEY_PEM` (bytes, канонический PEM), `DEFAULT_SERVER` (строка без
завершающего `/`) и, при наличии `--build`, целочисленный `BUILD`, который продолжает использовать
`courtmon/updater.py`. Далее выполняются прежние команды сборки и упаковки без изменений.

Коммерческий режим отклоняет отсутствующие `--public-key`/`--server`, не-HTTPS URL, невалидный или не-Ed25519 PEM,
а также известный dev-ключ. Файл `courtmon/_build.py`, PEM-файлы и результаты сборки игнорируются git. Ручная вставка
ключа в исходник и runtime env override доверенного ключа не используются.

Для обычной разработки и CI генератор запускать не нужно: проверенные в git dev defaults находятся в
`courtmon/build_config.py`. Существующий `_build.py`, содержащий только `BUILD`, остаётся совместимым и не требует
ещё не выданных production-секретов. При необходимости development override можно создать командой без
`--commercial`; она также использует безопасные dev defaults.

## Развёртывание на VPS в России (когда сервер появится)

Сервис разворачивается за gunicorn и nginx с TLS. Импорт `run:app` по умолчанию использует production: обязательный явно заданный закрытый ключ Ed25519, запрет dev-ключа, права файла не шире 0600. Ошибка ключа останавливает запуск; fallback на известный dev-ключ запрещён. `python run.py` допускается только для локальной разработки. Для прямого вызова factory `create_app` в production обязательно задайте `COURTMON_LICENSE_MODE=production`.

1. Подготовка:

```
adduser --system --group courtlic
mkdir -p /opt/courtlic && cd /opt/courtlic
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
# скопировать сюда папки admincenter/, keys/ (с боевым закрытым ключом), run.py, admin_tool.py
openssl genpkey -algorithm ed25519 -out keys/ed25519_private.pem && chmod 600 keys/ed25519_private.pem
```

2. systemd - `/etc/systemd/system/courtlic.service`:

```
[Unit]
Description=CourtMonitor license admin center
After=network.target

[Service]
User=courtlic
Group=courtlic
WorkingDirectory=/opt/courtlic
Environment=ADMINCENTER_DB=/opt/courtlic/admincenter.db
Environment=WEBHOOK_SECRET=<общий секрет с платёжным сервисом>
Environment=YOOKASSA_SHOP_ID=<идентификатор магазина ЮKassa>
Environment=YOOKASSA_SECRET_KEY=<секретный ключ API ЮKassa>
Environment=PUBLIC_BASE_URL=https://license.example.ru
Environment=COURTMON_LICENSE_MODE=production
Environment=LICENSE_PRIVATE_KEY=/opt/courtlic/keys/ed25519_private.pem
ExecStart=/opt/courtlic/.venv/bin/gunicorn --workers 2 --bind 127.0.0.1:8000 run:app
Restart=always

[Install]
WantedBy=multi-user.target
```

```
systemctl daemon-reload && systemctl enable --now courtlic
```

3. nginx с TLS (сертификат - certbot/Let's Encrypt или российский УЦ) - `/etc/nginx/sites-available/courtlic`:

```
server {
    listen 443 ssl;
    server_name license.example.ru;
    ssl_certificate     /etc/letsencrypt/live/license.example.ru/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/license.example.ru/privkey.pem;
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
server {
    listen 80;
    server_name license.example.ru;
    return 301 https://$host$request_uri;
}
```

```
ln -s /etc/nginx/sites-available/courtlic /etc/nginx/sites-enabled/
nginx -t && systemctl reload nginx
```

4. В клиенте задать адрес сервера (настройка `license_server`, напр. `https://license.example.ru`) и включить
   лицензирование (`license_enabled = 1`) - только после того, как сервер развёрнут и проверен.

## Безопасность

- Закрытый ключ подписи - только на сервере, в репозиторий не попадает.
- Webhook оплаты принимается только с верной подписью HMAC-SHA256; для ЮKassa платёж дополнительно запрашивается
  у API с Basic-авторизацией, а тело уведомления не служит источником суммы, статуса или привязки к фирме.
- Период продления задаётся тарифом, сумма сверяется с его ценой; отклонённая оплата не меняет подписку и не
  создаёт запись идемпотентности.
- Ссылка оплаты содержит случайный токен (`secrets.token_urlsafe(24)`). HTML получает только название и публичные
  условия тарифа; `saved_payment_method_id` не выводится. Создание платежа не продлевает подписку — это делает
  только проверенный webhook ЮKassa либо общий учёт платежа после статуса `succeeded` при автосписании.
- Автопродление включается только явно, а электронное отключение доступно на странице независимо от наличия
  сохранённого способа. Журнал `renew_payments` и идемпотентность запрещают параллельный повтор автоплатежа периода.
- В журналы диагностики не принимаются пароли и персональные данные (обезличивание на клиенте и на сервере).
- Сам админ-центр не исполняет команды на компьютере клиента: он выдаёт лицензии/роли и принимает зашифрованные
  данные. Отдельный server-worker запускается только по явному решению владельца и действует по правилам выше.
