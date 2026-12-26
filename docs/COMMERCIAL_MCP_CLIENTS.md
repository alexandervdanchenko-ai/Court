# Каталог локальных MCP-клиентов (source-only, 58fa8fbb)

CourtMonitor commercial already uses STDIO and a shared account-session authorization in mcp_policy.py. Existing Claude Desktop install/retarget/uninstall remains unchanged. This branch adds preview generation only; no client configuration file is read/written, no processes/ports/tunnels/requests, no actual case data. Preview is produced from the verified commercial launcher path supplied by application code, after explicit request for a selected client and acknowledgment of the shared scope. Path-shape validation is not signed-launcher verification. Use official model clients, not scripts or shell commands supplied by the model.

- Claude Desktop (existing workflow), Claude Code, Kimi Code CLI, Gemini CLI, Cursor: JSON fragment, local CourtMonitor launcher + --mcp.
- Codex CLI: TOML fragment, explicit approval prompt.
- ChatGPT app/web: connection plan only, separately approved authenticated Secure MCP Tunnel or correctly configured HTTPS MCP; no local STDIO snippet presented as working ChatGPT connector. Never expose a port or create a tunnel automatically; actual account/workspace availability unverified.
- Kimi Code CLI only, not Kimi web or an unsupported desktop build; compatibility with installed client versions not tested. No new transport for any client.

Current scope names: metadata (registry & eligible case information), documents (metadata + allowed linked case document readers). Existing per-call licensed scope, protected paths, local file rules and data minimization unchanged. Client-side tool filters (Gemini/Kimi/Codex) are convenience only, not authorization. Claude/Cursor fragments have no such filter. Shared program scope still controls all local processes, so removing one client config is not independent revocation. Select Off and apply existing permissions to revoke all subsequent MCP calls; client removal only prevents that entry from launching. User must review any external client's data-processing settings and privilege before connecting. Application retains no new access or token; no automatic transfer or upload.

## Future independent scopes (contract only)

The future trusted launcher or authenticated channel must identify the *specific granted client instance*. Neither initialize.clientInfo, tool args, a command-line client label, process title, nor unverified client-supplied identity can authorize access. Keep owner approvals explicit, default off, scope stored per grant/session and refreshed on every invocation; separate revocation must cancel/deny subsequent calls using that grant, without weakening current global scope, licence and existing authorization checks. Candidate pure admission contract takes an internal verified binding, current licence/session/scope and fresh grant lookup; validates intersection, refuses revoked/missing/stale/malformed identity. **No integration currently creates that verified binding.** Do not advertise independent scopes until trusted launch identity, proof of possession/secure local registration, persistence and revoked-call test are implemented and reviewed; never put the licence token or user data into client config or logs. Legacy Claude shared path must remain compatible until a safe migration, not be used as fallback for rejected per-client auth.

## Conditional paged reading

This catalogue detects the complete five-tool runtime permission groups. Before the separate runtime union, local previews retain the existing legacy filters and display the old limits; list_cases truncates at 200, history/act records and file listings are bounded. A partial or wrongly scoped paged API is not advertised. After merging the separate paged-runtime candidate (b5dcb0a or its reviewed successor), new filter-capable client snippets prefer only:
- metadata: list_cases_page, case_records_page;
- documents: metadata plus case_documents_page, read_case_document_page, read_case_document_bytes_page.

Follow opaque cursors and offsets with explicit incomplete/unsupported results; see COMMERCIAL_MCP_READ_PAGES.md in the merged source. Eligible records and case-linked files only, not a transactional export. Bounded text extraction is separate from reading one explicitly selected document as Base64 chunks of up to 64 KiB; PDF text remains unsupported in the bounded extractor, actual host-side binary assembly has not been tested. Do not iterate over all documents automatically. No bulk transfer, credentials, protected settings, raw paths or arbitrary filesystem access in the new paged tools. Claude/Cursor fragments still have no local tool filter, so server controls remain necessary and legacy methods remain visible. The new tools are not implemented in this catalogue-only branch.

## Official compatibility references, checked 26/27 Dec 2026

- Claude Desktop https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop (existing local workflow also in source claude_desktop.py)
- Claude Code https://code.claude.com/docs/en/mcp
- Kimi Code CLI https://moonshotai.github.io/kimi-code/en/customization/mcp.html
- Gemini CLI https://geminicli.com/docs/tools/mcp-server/
- Codex CLI https://developers.openai.com/codex/mcp
- Cursor https://cursor.com/guides/coding-agent-mcp
- ChatGPT https://developers.openai.com/plugins/deploy/connect-chatgpt

App-facing pure API: `catalogue()`, `onboarding_copy()` and `prepare_application_preview()`. The latter insists the trusted application confirms the actual launcher; false or absent verification yields a refusal. The preview-only helper never checks the filesystem. The compact commercial Sync settings panel is connected in the preceding UI-hook source candidate; no client configuration, permission or transport is activated by opening it.

Run offline tests with `python -B -m unittest discover -s tests -p test_mcp_client_catalog.py -v`. Fixtures exercise configuration format and staged admission only; no actual client launch, tool call, remote endpoint or live dataset.

## Матрица сценариев

| Сценарий | Реализованное доказательство | Не проверено / следующий этап |
|---|---|---|
| Все шесть документированных локальных хостов; ChatGPT и неподдерживаемые web/desktop | Парсинг JSON/TOML, фиксированный `--mcp`, ChatGPT/unknown отказ | Реально установленные клиенты, их версия, настройки workspace и протокол инициализации |
| Отсутствует launcher, кириллица/пробелы, неправильная или сетевая команда | Чистый preview не обращается к диску; форма пути и запрет переменных/переходов/неподходящего exe; кириллица | Перед реальным подключением приложение должно подтвердить существующий правильный подписанный launcher; отсутствие файла означает недоступность, не успех |
| Конфигурация уже содержит чужие записи | Чистое удаление только точной собственной JSON-записи, изменённая запись отклоняется | Никакое чтение/запись конфигурации клиента не реализованы в этом кандидате; TOML удаляется вручную, старый Claude workflow без изменений |
| Выбор metadata/documents/off, подтверждение per-client preview | Только существующие read-наборы; off/нет согласия отказ, фильтр клиента не является авторизацией | Независимая реальная выдача разрешений в UI/проверка процесса ещё не подключены |
| Лицензия активна/истекла/offline, изменение общего scope | Строгое текущее булево решение лицензии и пересечение scope; недоступное решение отказ | Реальное вычисление лицензии/72h offline выполняет существующий LIC, данная чистая функция его не заменяет |
| Отзыв, переподключение, смена учётной записи, два клиента | Свежий lookup каждый вызов; отозванный, отсутствующий или устаревший grant отклоняется; два синтетических отдельных grant | Доказанная независимая транспортная идентичность, защищённое хранение grants, одновременные реальные STDIO-процессы и интегрированный отзыв ещё нужны |
| Запрет credentials, записей, удалений, произвольных файлов и удалённых сервисов | В snippets нет данных дел, env или токенов; admission не расширяет CATALOG | Полные права пути/аргументов остаются в существующих mcp_policy/mcp_server; реальные операции не выполнялись |
| ChatGPT cloud HTTPS/Tunnel | Только план и официальный источник, без URL, порта, токена или автозапуска | Отдельная явно разрешённая интеграция, проверенная аутентификация и тестирование в синтетической среде |
