"""Подключение языковых моделей через программный интерфейс в формате OpenAI (chat/completions).
Этот формат поддерживают DeepSeek, OpenRouter (в том числе модели Hermes), а также локальные серверы
Ollama и LM Studio. Сведения о деле передаются выбранному сервису; при локальной модели — никуда
за пределы компьютера."""
import requests

PROVIDERS = {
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
    prov = db.get_setting("ai_provider", "deepseek")
    p = PROVIDERS.get(prov, PROVIDERS["custom"])
    return {
        "provider": prov,
        "base": (db.get_setting(f"ai_base_{prov}", "") or p["base"]).rstrip("/"),
        "key": db.get_setting(f"ai_key_{prov}", ""),
        "model": db.get_setting(f"ai_model_{prov}", "") or p["model"],
        "context": int(db.get_setting("ai_context", "") or p["context"]),
        "proxy": db.get_setting("ai_proxy", ""),
    }


def chat(cfg, messages, temperature=0.2, timeout=300):
    if not cfg["base"] or not cfg["model"]:
        raise AIError("В настройках не указаны адрес сервиса или модель.")
    headers = {"Content-Type": "application/json"}
    if cfg.get("key"):
        headers["Authorization"] = f"Bearer {cfg['key'].strip()}"
    if cfg["provider"] == "openrouter":
        headers["X-Title"] = "CourtMonitor"
    s = requests.Session()
    if cfg.get("proxy"):
        s.proxies = {"http": cfg["proxy"], "https": cfg["proxy"]}
    try:
        r = s.post(f"{cfg['base']}/chat/completions", headers=headers, timeout=(15, timeout),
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
        raise AIError(f"Ошибка сервиса ({r.status_code}): {msg or d}")
    return d["choices"][0]["message"]["content"], d.get("usage", {})


def test(cfg):
    text, _ = chat(cfg, [{"role": "user", "content": "Ответь одним словом: работает?"}], timeout=60)
    return text.strip()[:100]
