# Подключение Kimi к CourtMonitor: ретранслятор MCP с OAuth 2.1 (2026-12-13)

## Задача

Kimi (веб-чат, hosted) принимает у кастомных плагинов только удалённые MCP-серверы
с OAuth-авторизацией: stdio, localhost и авторизация токеном/ключом отклоняются
(ошибка `hostKind.local.unsupported` валидации плагина). Поэтому коннекторы
`--mcp` / `--mcp-ego` (stdio) и `--mcp-http` / `--mcp-ego-http` (127.0.0.1
с Bearer-токеном) для веб-чата не подходят.

Проверенные требования платформы к удалённому MCP:

- HTTPS-адрес, доступный из интернета;
- OAuth 2.1: authorization code + PKCE S256, публичный клиент (без секрета);
- динамическая регистрация клиентов RFC 7591 (Kimi регистрируется сам при подключении);
- метаданные сервера авторизации RFC 8414 и метаданные защищённого ресурса RFC 9728
  (ответ 401 с `WWW-Authenticate: Bearer ... resource_metadata=...`).

## Архитектура

```
 Kimi (облако)                 VPS: kimi-relay                 компьютер владельца
 ───────────────               ───────────────                 ───────────────────
 tools/call ──HTTPS/OAuth──>  server.py  <──TLS-туннель────  CourtMonitor.exe
 (Bearer token)               OAuth 2.1 + прокси            --mcp-tunnel
                              /mcp/court-monitor                │
                              /mcp/ego-browser                  └─ инструменты
                                                                 (та же база)
```

- Ретранслятор (`tools/kimi-relay/server.py`, только стандартная библиотека Python):
  публичный HTTPS (порт 443), OAuth 2.1, приём туннеля (порт 8443), SQLite
  (клиенты, коды, токены), heartbeat.
- Клиент туннеля (`courtmon/mcp_tunnel.py`, ключ `--mcp-tunnel`): подключается
  к ретранслятору сам (входящие порты на компьютере не нужны), исполняет запросы
  инструментов тем же движком (`courtmon/mcp_http._http_once`), переподключается
  с нарастающей паузой.
- Подтверждение доступа: страница `/authorize` требует PIN-код владельца
  (SHA-256 в конфигурации ретранслятора). Kimi (клиент) PIN никогда не видит.

## Установка ретранслятора на VPS

1. Любой Linux-VPS, открытые порты 443 и 8443, домен `relay.example.com`
   с A-записью на VPS.
2. TLS: `certbot --nginx` или свой сертификат; пути в `relay.json`.
3. `relay.json` (пример - в `tools/kimi-relay/README.md`):

```json
{
  "host": "0.0.0.0", "port": 443, "tunnel_port": 8443,
  "base_url": "https://relay.example.com",
  "certfile": "/etc/letsencrypt/live/relay.example.com/fullchain.pem",
  "keyfile": "/etc/letsencrypt/live/relay.example.com/privkey.pem",
  "channel_token": "см. генерацию ниже",
  "owner_pin_sha256": "python3 server.py --hash-pin <пин>",
  "db_path": "/var/lib/kimi-relay/relay.db"
}
```

4. systemd (фрагмент юнита):

```ini
[Unit]
Description=kimi-relay
After=network.target

[Service]
ExecStart=/usr/bin/python3 /opt/kimi-relay/server.py /opt/kimi-relay/relay.json
Restart=always
RestartSec=5
User=kimi-relay

[Install]
WantedBy=multi-user.target
```

5. Генерация секретов:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # channel_token
python3 server.py --hash-pin "пин владельца"                     # owner_pin_sha256
```

## Настройка клиента туннеля (компьютер владельца)

Файл `mcp-tunnel.json` в рабочей папке программы:

```json
{
  "url": "https://relay.example.com",
  "tunnel": "relay.example.com:8443",
  "token": "<channel_token как на ретрансляторе>",
  "servers": ["court-monitor", "ego-browser"]
}
```

Запуск: `CourtMonitor.exe --mcp-tunnel` (можно в планировщике Windows; журнал -
`mcp-tunnel.log`). Проверка: `curl https://relay.example.com/` показывает
`"connected": {"court-monitor": true, "ego-browser": true}`.

## Подключение Kimi

### Вариант 1. Кастомный плагин (веб-чат Kimi)

Манифест плагина (`kimi.plugin.json`), публикация - со страницы плагинов
(«Создано мной») или через конструктор плагинов:

```json
{
  "name": "court-monitor",
  "version": "1.0.0",
  "description": "Мониторинг судебных дел: реестр дел, судебные порталы, ego-браузер",
  "interface": {
    "displayName": "CourtMonitor",
    "defaultLocale": "ru-RU"
  },
  "mcpServers": {
    "court-monitor": {"url": "https://relay.example.com/mcp/court-monitor"},
    "ego-browser": {"url": "https://relay.example.com/mcp/ego-browser"}
  }
}
```

Далее: страница плагина -> установка -> кнопка авторизации MCP -> откроется
`/authorize` ретранслятора -> ввести PIN владельца -> «Разрешить». После этого
инструменты доступны в чате. Параметры доступа (access token 12 ч, refresh
30 сут) хранит платформа.

### Вариант 2. Kimi Code CLI (локально, без ретранслятора)

Kimi Code на компьютере владельца поддерживает stdio и локальный HTTP
с токеном - ретранслятор не нужен:

```bash
kimi mcp add --transport stdio court-monitor -- CourtMonitor.exe --mcp
kimi mcp add --transport stdio ego-browser -- CourtMonitor.exe --mcp-ego
```

Через ретранслятор (тот же адрес, что и у плагина):

```bash
kimi mcp add --transport http --auth oauth court-monitor https://relay.example.com/mcp/court-monitor
kimi mcp auth court-monitor
```

## Безопасность

- PIN владельца - единственный шаг, отделяющий чужой OAuth-клиент от данных;
  держите его в секрете и не используйте короткие комбинации.
- `channel_token` аутентифицирует туннель; TLS шифрует канал (сертификат
  ретранслятора проверяется клиентом системным хранилищем).
- Токены доступа привязаны к ресурсу (`/mcp/court-monitor` нельзя использовать
  для `/mcp/ego-browser`); коды - одноразовые, 10 минут; доступ только
  через HTTPS (http-redirect_uri отклоняются).
- Практика: белый список IP на VPS (22/8443), регулярная ротация PIN,
  бэкап `relay.db` не нужен (токены пересоздаются авторизацией).

## Ограничения и известные риски

- Туннель - один активный клиент на сервер; второй подключение вытесняет
  первое (в логах ретранслятора видно).
- Прерывание туннеля даёт ответ 503 `temporarily_unavailable` - Kimi
  покажет ошибку вызова; клиент переподключается сам.
- Heartbeat: соединение без ответа 90 с закрывается; NAT-keepalive держит
  типичные домашние маршрутизаторы.
- Контент страниц судов по-прежнему проходит через ego-браузер на компьютере
  владельца: исходящий трафик - как у браузера владельца.
