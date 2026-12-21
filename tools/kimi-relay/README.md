# Kimi relay - ретранслятор MCP CourtMonitor с OAuth 2.1

Публикует MCP-коннекторы программы «Мониторинг судебных дел» (court-monitor, ego-browser)
для облачных агентов (Kimi): завершает OAuth-цикл (RFC 7591/8414/9728, PKCE S256) и
проксирует вызовы инструментов к программе через исходящий туннель.

Обоснование и полная схема - в `docs/proposals/2026-12-13_kimi_mcp_relay.md`.

## Запуск

1. Получите TLS-сертификат на домен (certbot или свой) - для Kimi нужен публичный HTTPS.
2. Создайте `relay.json`:

```json
{
  "host": "0.0.0.0",
  "port": 443,
  "tunnel_port": 8443,
  "base_url": "https://relay.example.com",
  "certfile": "/etc/letsencrypt/live/relay.example.com/fullchain.pem",
  "keyfile": "/etc/letsencrypt/live/relay.example.com/privkey.pem",
  "channel_token": "<длинная случайная строка - как у клиента в mcp-tunnel.json>",
  "owner_pin_sha256": "<SHA-256 PIN-кода владельца>",
  "db_path": "/var/lib/kimi-relay/relay.db"
}
```

3. `python3 server.py relay.json` (под systemd - юнит в документе proposals).

PIN владельца в виде SHA-256: `python3 server.py --hash-pin <пин>`.

## Проверка

- `curl https://relay.example.com/` - сводка: серверы и состояние туннеля;
- `curl https://relay.example.com/.well-known/oauth-protected-resource` - метаданные ресурса;
- после подключения клиента (`CourtMonitor.exe --mcp-tunnel`) в сводке
  `"connected"` оба сервера должны стать `true`.
