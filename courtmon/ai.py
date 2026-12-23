"""Подключение языковых моделей: Claude (Anthropic Messages API) и сервисы в формате OpenAI (chat/completions) —
DeepSeek, OpenRouter (в том числе модели Hermes), локальные серверы Ollama и LM Studio. Сведения о деле
передаются выбранному сервису; при локальной модели — никуда за пределы компьютера.

Кроме разового запроса (chat) поддерживается работа с инструментами (agent_step): модель сама запрашивает
сведения программы и вносит изменения через инструменты помощника (см. assistant.py)."""
import requests

from . import ai_policy as P
from . import pilot_integrations as PI

PROVIDERS = {
    "deepseek_web": {"title": "DeepSeek — через браузер (chat.deepseek.com, без ключа API)", "base": "", "model": "веб-чат",
                     "key": False, "context": 90000, "web": True},
    "anthropic": {"title": "Claude (Anthropic) — облако", "base": "https://api.anthropic.com", "model": "claude-sonnet-5",
                  "key": True, "context": 400000,
                  "models": ["claude-sonnet-5", "claude-opus-5-5", "claude-haiku-4-5-20251001", "claude-fable-5-1"]},
    "deepseek": {"title": "DeepSeek (облако)", "base": "https://api.deepseek.com", "model": "deepseek-chat",
                 "key": True, "context": 120000},
    "openrouter": {"title": "OpenRouter — модели Hermes и другие (облако)", "base": "https://openrouter.ai/api/v1",
                   "model": "nousresearch/hermes-3-llama-3.1-405b", "key": True, "context": 120000},
    "ollama": {"title": "Ollama — локальная модель на этом компьютере", "base": "http://localhost:11434/v1",
               "model": "hermes3", "key": False, "context": 24000},
    "lmstudio": {"title": "LM Studio — локальная модель на этом компьютере", "base": "http://localhost:1234/v1",
                 "model": "", "key": False, "context": 24000},
    "custom": {"title": "Другой сервис (формат OpenAI)", "base": "", "model": "", "key": True, "context": 60000},
}


class AIError(Exception):
    pass


def settings(db):
    if PI.active():
        return {"provider": "custom", "base": "", "key": "", "model": "", "context": 60000,
                "proxy": "", "web": False, "port": None}
    prov = db.get_setting("ai_provider", "anthropic")
    p = PROVIDERS.get(prov, PROVIDERS["custom"])
    return {
        "provider": prov,
        "base": (db.get_setting(f"ai_base_{prov}", "") or p["base"]).rstrip("/"),
        "key": db.get_setting(f"ai_key_{prov}", ""),
        "model": db.get_setting(f"ai_model_{prov}", "") or p["model"],
        "context": int(db.get_setting("ai_context", "") or p["context"]),
        "proxy": db.get_setting("ai_proxy", ""),
        "web": bool(p.get("web")),
        "port": _port(db) if p.get("web") else None,
    }


def _port(db):
    from .gas import port_of
    return port_of(db)


def _web(cfg, prompt, chat_url=None, timeout=900, status=None):
    PI.require_real(AIError)
    from . import webchat
    try:
        return webchat.ask(cfg["port"], prompt, chat_url=chat_url, timeout=timeout, status=status)
    except webchat.WebChatError as ex:
        raise AIError(str(ex))
    except Exception as ex:  # noqa — браузер закрыт, вкладка потеряна и т. п.
        raise AIError(f"Не удалось обратиться к DeepSeek в окне браузера: {ex}")


ANTHROPIC_VERSION = "2023-06-01"


def _session(cfg):
    PI.require_real(AIError)
    s = requests.Session()
    if P.commercial():
        s.trust_env = False
    if cfg.get("proxy"):
        s.proxies = {"http": cfg["proxy"], "https": cfg["proxy"]}
    return s


def _post(cfg, suffix, **kwargs):
    PI.require_real(AIError)
    if not P.commercial():
        return _session(cfg).post((cfg["base"] or ("https://api.anthropic.com" if suffix == "/v1/messages" else "")).rstrip("/") + suffix, **kwargs)
    P.require(cfg)
    base, _ = P.destination(cfg)
    try:
        with _session(cfg) as session:
            r = session.post(base + suffix, allow_redirects=False, **kwargs)
    except requests.exceptions.RequestException:
        raise AIError("Не удалось безопасно подключиться к модели.") from None
    if not 200 <= r.status_code < 300:
        raise AIError(f"Сервис модели отклонил запрос (HTTP {r.status_code}).")
    P.require(cfg)
    return r


def _anthropic(cfg, system, messages, tools=None, temperature=0.2, timeout=300, max_tokens=16000):
    """Запрос к Claude (Messages API). Возвращает ответ сервиса (dict)."""
    if not cfg.get("key"):
        raise AIError("Не указан ключ доступа Claude API (console.anthropic.com → API Keys).")
    body = {"model": cfg["model"], "max_tokens": max_tokens, "messages": list(messages), "temperature": temperature}
    if system:
        body["system"] = system
    if tools:
        body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["schema"]} for t in tools]
    headers = {"x-api-key": cfg["key"].strip(), "anthropic-version": ANTHROPIC_VERSION, "content-type": "application/json"}
    try:
        r = _post(cfg, "/v1/messages", headers=headers,
                               json=body, timeout=(15, timeout))
    except requests.exceptions.ConnectionError:
        raise AIError("Нет связи с Claude API; проверьте интернет или укажите прокси в настройках.")
    except requests.exceptions.Timeout:
        raise AIError("Claude API не ответил вовремя; попробуйте ещё раз или уменьшите объём материалов.")
    try:
        d = r.json()
    except ValueError:
        raise AIError(f"Claude API ответил кодом {r.status_code} не в ожидаемом формате.")
    if r.status_code >= 400:
        err = d.get("error") or {}
        msg = err.get("message") if isinstance(err, dict) else str(err)
        hint = {401: " Ключ не принят — проверьте ключ API.", 403: " Доступ запрещён (возможно, регион или прокси).",
                429: " Превышен лимит запросов — повторите через минуту.", 529: " Сервис перегружен — повторите позже."
                }.get(r.status_code, "")
        if "credit" in (msg or "").lower():
            hint = " На счёте API недостаточно средств (console.anthropic.com → Billing)."
        raise AIError(f"Ошибка Claude API ({r.status_code}): {msg}.{hint}")
    return d


def chat(cfg, messages, temperature=0.2, timeout=300):
    PI.require_real(AIError)
    grant = P.require(cfg, ("text", "case", "test"))
    if grant and grant.scope == "test" and messages != TEST_MESSAGES:
        raise AIError("Тест подключения не должен содержать материалы дела.")
    if cfg.get("web"):
        from . import webchat
        text, _url = _web(cfg, webchat.messages_prompt(messages), timeout=180 if timeout <= 60 else max(timeout, 900))
        return text, {}
    if not cfg["base"] or not cfg["model"]:
        raise AIError("В настройках не указаны адрес сервиса или модель.")
    if cfg["provider"] == "anthropic":
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        msgs = [{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"]
        d = _anthropic(cfg, system, msgs, temperature=temperature, timeout=timeout)
        text = "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
        u = d.get("usage") or {}
        return text, {"prompt_tokens": u.get("input_tokens"), "completion_tokens": u.get("output_tokens")}
    headers = {"Content-Type": "application/json"}
    if cfg.get("key"):
        headers["Authorization"] = f"Bearer {cfg['key'].strip()}"
    if cfg["provider"] == "openrouter":
        headers["X-Title"] = "CourtMonitor"
    try:
        r = _post(cfg, "/chat/completions", headers=headers, timeout=(15, timeout),
                   json={"model": cfg["model"], "messages": messages, "temperature": temperature})
    except requests.exceptions.ConnectionError:
        local = "localhost" in cfg["base"] or "127.0.0.1" in cfg["base"]
        raise AIError("Локальный сервер модели не запущен (запустите Ollama или LM Studio)." if local
                      else "Нет связи с сервисом модели; проверьте интернет или прокси.")
    except requests.exceptions.Timeout:
        raise AIError("Сервис модели не ответил вовремя; попробуйте уменьшить объём материалов.")
    try:
        d = r.json()
    except ValueError:
        raise AIError(f"Сервис ответил кодом {r.status_code} не в ожидаемом формате.")
    if r.status_code == 401:
        raise AIError("Сервис не принял ключ доступа (401).")
    if r.status_code == 402:
        raise AIError("На счёте сервиса недостаточно средств (402).")
    if r.status_code >= 400 or "choices" not in d:
        msg = (d.get("error") or {}).get("message") if isinstance(d.get("error"), dict) else d.get("error")
        raise AIError("Некорректный ответ модели." if P.commercial() else f"Ошибка сервиса ({r.status_code}): {msg or d}")
    return d["choices"][0]["message"]["content"], d.get("usage", {})


TEST_MESSAGES = [{"role": "user", "content": "Ответь одним словом: работает?"}]

def test(cfg):
    PI.require_real(AIError)
    text, _ = chat(cfg, TEST_MESSAGES, timeout=60)
    return text.strip()[:100]


# ---------------------------------------------------------------- работа с инструментами
class Conversation:
    """Разговор с моделью, которая может вызывать инструменты программы. Хранит историю в формате выбранного
    сервиса (Anthropic — блоки content; OpenAI — tool_calls)."""

    def __init__(self, cfg, system, tools):
        PI.require_real(AIError)
        self.cfg, self.system, self.tools = cfg, system, tools
        self.anthropic = cfg["provider"] == "anthropic"
        self.web = bool(cfg.get("web"))
        self.messages = [] if self.anthropic else [{"role": "system", "content": system}]
        self.usage = {"in": 0, "out": 0}
        self.chat_url = None           # веб-чат: адрес текущего разговора
        self._pending = []
        self.status = None

    def say(self, text):
        if self.web:
            self._pending.append(text)
            return
        self.messages.append({"role": "user", "content": text})

    def step(self, timeout=300):
        """Один ответ модели: (текст, [(id, имя инструмента, аргументы)]). Пустой список вызовов — ответ окончательный."""
        PI.require_real(AIError)
        grant = P.require(self.cfg, ("text", "metadata"))
        if grant and any(grant.scope != "metadata" or t.get("name") not in P.METADATA for t in self.tools):
            raise AIError("Каталог инструментов не соответствует разрешению.")
        if self.web:
            from . import webchat
            body = "\n\n".join(self._pending)
            self._pending = []
            if self.chat_url is None:
                body = "ИНСТРУКЦИИ:\n" + self.system + webchat.tools_text(self.tools) + "\n\nЗАПРОС ПОЛЬЗОВАТЕЛЯ:\n" + body
            text, self.chat_url = _web(self.cfg, body, self.chat_url, timeout=max(timeout, 900), status=self.status)
            calls, rest = webchat.parse_calls(text)
            self._names = {cid: name for cid, name, _a in calls}
            return rest, calls
        if self.anthropic:
            d = _anthropic(self.cfg, self.system, self.messages, self.tools, timeout=timeout)
            content = d.get("content") or []
            self.messages.append({"role": "assistant", "content": content})
            u = d.get("usage") or {}
            self.usage["in"] += u.get("input_tokens") or 0; self.usage["out"] += u.get("output_tokens") or 0
            text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
            calls = [(b["id"], b["name"], b.get("input") or {}) for b in content if b.get("type") == "tool_use"]
            return text, calls
        return self._openai_step(timeout)

    def results(self, results):
        """Результаты инструментов: [(id, текст, ошибка)]."""
        P.require(self.cfg, ("text", "metadata"))
        if self.web:
            self._pending.append("РЕЗУЛЬТАТЫ ИНСТРУМЕНТОВ:\n" + "\n\n".join(
                f"[{getattr(self, '_names', {}).get(i, i)}]{' ОШИБКА' if err else ''}: {text[:20000]}" for i, text, err in results)
                + "\n\nПродолжай: при необходимости вызови следующий инструмент или дай окончательный ответ.")
            return
        if self.anthropic:
            self.messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": i, "content": text, "is_error": bool(err)} for i, text, err in results]})
        else:
            for i, text, _err in results:
                self.messages.append({"role": "tool", "tool_call_id": i, "content": text})

    def _openai_step(self, timeout):
        import json
        cfg = self.cfg
        headers = {"Content-Type": "application/json"}
        if cfg.get("key"):
            headers["Authorization"] = f"Bearer {cfg['key'].strip()}"
        body = {"model": cfg["model"], "messages": list(self.messages), "temperature": 0.2,
                "tools": [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                            "parameters": t["schema"]}} for t in self.tools]}
        if P.commercial() and not self.tools:
            body.pop("tools")
        try:
            r = _post(cfg, "/chat/completions", headers=headers, json=body, timeout=(15, timeout))
            d = r.json()
        except requests.exceptions.RequestException as ex:
            raise AIError(f"Нет связи с сервисом модели: {ex}")
        except ValueError:
            raise AIError(f"Сервис ответил кодом {r.status_code} не в ожидаемом формате.")
        if r.status_code >= 400 or "choices" not in d:
            msg = (d.get("error") or {}).get("message") if isinstance(d.get("error"), dict) else d.get("error")
            raise AIError("Некорректный ответ модели." if P.commercial() else f"Ошибка сервиса ({r.status_code}): {msg or d}. Возможно, модель не поддерживает инструменты.")
        m = d["choices"][0]["message"]
        u = d.get("usage") or {}
        self.usage["in"] += u.get("prompt_tokens") or 0; self.usage["out"] += u.get("completion_tokens") or 0
        msg = {"role": "assistant", "content": m.get("content") or ""}
        calls = []
        if m.get("tool_calls"):
            msg["tool_calls"] = m["tool_calls"]
            for tc in m["tool_calls"]:
                try:
                    args = json.loads(tc["function"].get("arguments") or "{}")
                except ValueError:
                    args = {}
                calls.append((tc["id"], tc["function"]["name"], args))
        self.messages.append(msg)
        return m.get("content") or "", calls
