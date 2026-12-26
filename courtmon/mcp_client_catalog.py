"""Source-only previews for documented local MCP clients.

Does not configure clients, grant access, discover credentials, launch anything,
or start a transport. Current CourtMonitor commercial permission is global to
the signed-in account; the separate candidate admission contract below is
deliberately not connected to the existing stdio server.
"""
from dataclasses import dataclass
from pathlib import PureWindowsPath
import hmac
import json
from .mcp_policy import METADATA, DOCUMENTS

SERVER_NAME = "court-monitor-commercial"
SCOPES = {"off": frozenset(), "metadata": METADATA, "documents": METADATA | DOCUMENTS}

PAGED_METADATA = frozenset(("list_cases_page", "case_records_page"))
PAGED_DOCUMENTS = frozenset(("case_documents_page", "read_case_document_page",
                             "read_case_document_bytes_page"))

def paged_read_available():
    """Require the complete new runtime permission groups, not a build label."""
    return (PAGED_METADATA <= SCOPES["metadata"]
            and PAGED_DOCUMENTS <= (SCOPES["documents"] - SCOPES["metadata"]))

def preview_tools(scope):
    """Client filters prefer bounded readers only after the runtime union."""
    if scope not in ("metadata", "documents"):
        return frozenset()
    if paged_read_available():
        return PAGED_METADATA | (PAGED_DOCUMENTS if scope == "documents" else frozenset())
    # Keep compatible legacy filters before the complete runtime union.
    # Never advertise a partially merged new API.
    return SCOPES[scope] - PAGED_METADATA - PAGED_DOCUMENTS

NOTICE = ("Настройки передают данные внешнему ИИ. Существующее разрешение CourtMonitor "
          "общее для локальных MCP-клиентов; индивидуальное разграничение пока не реализовано. "
          "Фрагмент не устанавливает разрешение. Отзыв общего разрешения в CourtMonitor "
          "блокирует последующие запросы всех клиентов. Не копируйте реальные сведения "
          "из дел или токены в конфигурацию.")

@dataclass(frozen=True)
class Client:
    key: str
    title: str
    transport: str
    location_hint: str
    docs: str

CLIENTS = (
    Client("claude-desktop", "Claude Desktop", "local-stdio", "Существующий раздел подключения Claude Desktop",
           "https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop"),
    Client("claude-code", "Claude Code", "local-stdio", "Локальная конфигурация MCP; добавить JSON вручную",
           "https://code.claude.com/docs/en/mcp"),
    Client("kimi-code", "Kimi Code CLI", "local-stdio", "~/.kimi-code/mcp.json",
           "https://moonshotai.github.io/kimi-code/en/customization/mcp.html"),
    Client("gemini-cli", "Gemini CLI", "local-stdio", "~/.gemini/settings.json",
           "https://geminicli.com/docs/tools/mcp-server/"),
    Client("codex-cli", "Codex CLI", "local-stdio", "~/.codex/config.toml",
           "https://developers.openai.com/codex/mcp"),
    Client("cursor", "Cursor", "local-stdio", "~/.cursor/mcp.json",
           "https://cursor.com/guides/coding-agent-mcp"),
    Client("chatgpt", "ChatGPT (веб/приложение)", "plan-only", "Требуется отдельно проверенный Secure MCP Tunnel или HTTPS MCP",
           "https://developers.openai.com/plugins/deploy/connect-chatgpt"),
)
BY_KEY = {c.key: c for c in CLIENTS}

# Stable pure app-facing catalogue. The UI can render these entries without
# loading local client configuration, model accounts or the case registry.
def catalogue():
    return tuple({
        "key": c.key, "title": c.title, "transport": c.transport,
        "location_hint": c.location_hint, "docs": c.docs,
        "preview_available": c.transport == "local-stdio",
        "independent_grant_available": False,
        "paged_read_available": c.transport == "local-stdio" and paged_read_available(),
    } for c in CLIENTS)

def onboarding_copy():
    return {
        "title": "ИИ-подключения",
        "intro": "Выберите локальный ИИ-клиент. CourtMonitor подготовит фрагмент настройки, но не установит его и не передаст данные.",
        "metadata": "Реестр и сведения о делах",
        "documents": "Все разрешённые дела и привязанные материалы (только чтение; действуют ограничения программы)",
        "shared_notice": "Разрешение в текущей версии общее для локальных клиентов. Индивидуальные разрешения ещё не подключены.",
        "consent": "Подготовить фрагмент для выбранного клиента. Понимаю, что результаты запроса могут передаваться этому внешнему ИИ.",
        "revoke": "Отозвать общий доступ: выберите «Запрещено» и примените разрешения MCP в CourtMonitor. Удаление фрагмента не заменяет отзыв.",
        "chatgpt": "Для ChatGPT нужен отдельно проверенный защищённый MCP-канал. Он не настроен и не активирован.",
        "metadata_summary": ("Дела и разрешённые записи — постранично." if paged_read_available()
                             else "Только сведения о делах; действуют прежние пределы выборки."),
        "documents_summary": ("Дела и материалы: постраничное чтение по запросу." if paged_read_available()
                              else "Все разрешённые дела и материалы, только чтение. Полное постраничное перечисление ещё не доступно."),
        "limits": ("Постраничное чтение разрешённых записей и материалов с явными ограничениями. "
                   "Текст поддерживаемых форматов читается ограниченными частями; текст PDF пока не извлекается. "
                   "Выбранный документ можно читать двоичными фрагментами до 64 КиБ; сборка файла ИИ-клиентом не проверена. "
                   "Автоматическая массовая передача, секреты и произвольные файлы не включены."
                   if paged_read_available() else
                   "Полное перечисление истории и материалов постранично ещё не подключено; защищённые настройки и произвольные файлы не передаются."),
    }

@dataclass(frozen=True)
class Preview:
    client: Client
    format: str
    text: str
    scope: str
    notice: str = NOTICE
    independent_server_grant: bool = False

def _launcher_path(value):
    # The caller must pass the already resolved, verified commercial launcher
    # (not user-controlled command text); this is additional shape validation.
    if not isinstance(value, str) or not value or len(value) > 1024:
        raise ValueError("Нужен путь штатного коммерческого запускателя.")
    if any(ord(ch) < 32 or ord(ch) == 127 or ch in '%$\'"|<>?*' for ch in value):
        raise ValueError("Недопустимый путь запускателя.")
    p = PureWindowsPath(value)
    if (not p.is_absolute() or len(p.drive) != 2 or not p.drive[0].isalpha()
            or p.drive[1] != ":" or p.name.casefold() != "courtmonitor.exe"
            or p.parent.name.casefold() != "courtmonitor-commercial"
            or ".." in p.parts or any(":" in part for part in p.parts[1:])):
        raise ValueError("Требуется локальный штатный коммерческий запускатель.")
    return str(p)

def preview_local(client_key, launcher, scope, *, consent_to_preview=False, acknowledge_shared_grant=False):
    """Return copyable preview only; no client configuration file is touched.

    Consent is for preparing the selected client snippet, not granting data to
    it. Server permission still requires existing explicit CourtMonitor grant.
    """
    if not isinstance(client_key, str) or client_key not in BY_KEY or BY_KEY[client_key].transport != "local-stdio":
        raise ValueError("Локальная конфигурация для этого клиента не подтверждена.")
    if not isinstance(scope, str) or scope not in ("metadata", "documents"):
        raise ValueError("Выберите допустимый режим чтения.")
    if consent_to_preview is not True or acknowledge_shared_grant is not True:
        raise PermissionError("Требуется отдельное согласие на подготовку фрагмента и подтверждение общего разрешения.")
    command = _launcher_path(launcher)
    client = BY_KEY[client_key]
    tools = sorted(preview_tools(scope))
    entry = {"command": command, "args": ["--mcp"]}
    mode_notice = (" Фильтр включает только новые ограниченные постраничные инструменты."
                   if paged_read_available() else " Действуют прежние пределы выборки; полный постраничный API ещё не подключён.")
    if client_key == "kimi-code":
        entry["enabledTools"] = tools
    elif client_key == "gemini-cli":
        entry.update(trust=False, includeTools=tools)
    elif client_key == "codex-cli":
        # JSON string quoting is valid for this restricted Windows path and
        # ASCII identifiers; no shell, injected environment or implicit trust.
        text = (f"[mcp_servers.{SERVER_NAME}]\n"
                f"command = {json.dumps(command, ensure_ascii=False)}\n"
                'args = ["--mcp"]\n'
                f"enabled_tools = {json.dumps(tools)}\n"
                'default_tools_approval_mode = "prompt"\n')
        return Preview(client, "toml", text, scope, NOTICE + mode_notice + " Фильтр клиента не является проверкой полномочий сервера.")
    elif client_key == "claude-code":
        entry["type"] = "stdio"
    text = json.dumps({"mcpServers": {SERVER_NAME: entry}}, ensure_ascii=False, indent=2)
    notice = NOTICE
    if client_key in ("claude-desktop", "claude-code", "cursor"):
        notice += " Этот формат не ограничивает набор инструментов; действуют общие разрешения программы."
    else:
        notice += mode_notice + " Фильтр клиента не является проверкой полномочий сервера."
    return Preview(client, "json", text, scope, notice)

def prepare_application_preview(client_key, launcher, scope, *, launcher_verified=False,
                                consent_to_preview=False, acknowledge_shared_grant=False):
    """App-facing preview gate; caller confirms the installed launcher path.

    A syntactically valid but missing/unverified binary is not readiness.
    This does not independently verify the executable's publisher signature.
    """
    if launcher_verified is not True:
        raise ValueError("Штатный запускатель не найден или не подтверждён.")
    return preview_local(client_key, launcher, scope,
                         consent_to_preview=consent_to_preview,
                         acknowledge_shared_grant=acknowledge_shared_grant)

def remove_exact_json_entry(config, preview):
    """Return a copy without this exact generated entry; never modify a file.

    This is removal of client-side configuration, NOT server grant revocation.
    Other MCP entries and user choices are preserved; modified entries refuse.
    """
    if not isinstance(preview, Preview) or preview.format != "json" or not isinstance(config, dict):
        raise ValueError("Для этого формата удалите только свою запись вручную.")
    expected = json.loads(preview.text)["mcpServers"][SERVER_NAME]
    servers = config.get("mcpServers")
    if not isinstance(servers, dict) or servers.get(SERVER_NAME) != expected:
        raise ValueError("Запись не совпадает с подготовленной конфигурацией.")
    return {**config, "mcpServers": {k:v for k,v in servers.items() if k != SERVER_NAME}}

# Independent grant contract, deliberately not wired to stdio. Integration must
# prove the transport/launcher identity independently before constructing this
# internal binding; a model-supplied label/args/clientInfo is never sufficient.
@dataclass(frozen=True)
class VerifiedBinding:
    client_key: str
    grant_id: str
    session_tag: str

@dataclass(frozen=True)
class ClientGrant:
    client_key: str
    grant_id: str
    session_tag: str
    scope: str
    active: bool

def candidate_admit(binding, lookup, live_session_tag, global_scope, licensed, tool):
    """Fail-closed contract for future trusted host admission, not current auth.

    The host must authenticate identity and re-read actual licence, account
    session and grant on every call, then apply existing mcp_policy.allowed,
    paid_operation/read-only and argument/file validators. This never approves
    consultant, writes or a wider scope than the existing global grant.
    """
    try:
        # Validate trusted internal inputs too; bad lookup or stale identity
        # must never cause a permissive fallback.
        if (type(binding) is not VerifiedBinding or licensed is not True
                or not isinstance(binding.client_key, str) or binding.client_key not in BY_KEY
                or BY_KEY[binding.client_key].transport != "local-stdio"
                or not isinstance(binding.grant_id, str) or not binding.grant_id
                or not isinstance(live_session_tag, str) or not live_session_tag
                or not isinstance(binding.session_tag, str)
                or not hmac.compare_digest(binding.session_tag, live_session_tag)
                or not isinstance(global_scope, str) or global_scope not in SCOPES
                or not isinstance(tool, str)):
            return False
        g = lookup(binding.grant_id)
        return bool(type(g) is ClientGrant and g.active is True
                    and g.client_key == binding.client_key and g.grant_id == binding.grant_id
                    and isinstance(g.session_tag, str)
                    and hmac.compare_digest(g.session_tag, live_session_tag)
                    and isinstance(g.scope, str) and g.scope in SCOPES and tool in SCOPES[g.scope]
                    and tool in SCOPES[global_scope])
    except Exception:
        return False
