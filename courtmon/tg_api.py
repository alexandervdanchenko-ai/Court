"""Минимальный клиент Telegram Bot API (длинный опрос getUpdates)."""
import json


import re as _re

API_BASE = "https://api.telegram.org"
TOKEN_RE = _re.compile(r"(bot)?\d{6,}:[A-Za-z0-9_-]{20,}")


def scrub(text):
    """Токен бота никогда не попадает в сообщения и журналы."""
    return TOKEN_RE.sub("<токен скрыт>", str(text))


class TgError(Exception):
    """Ошибка Bot API с машинными полями для очередей и повторов.

    Первый позиционный аргумент и текст исключения остаются прежними для существующего UI.
    """

    def __init__(self, message, status=None, code=None, retry_after=None):
        super().__init__(message)
        self.status = status
        self.code = code or ("network_error" if status is None else "telegram_error")
        self.retry_after = retry_after


def explain(status, description):
    """Понятное объяснение ошибки Telegram."""
    d = description or ""
    if status == 401 or "Unauthorized" in d:
        return "Telegram не принял токен (Unauthorized). Скопируйте токен у @BotFather заново (команда /token)."
    if status == 404:
        return "Telegram не нашёл бота с таким токеном. Проверьте, что токен скопирован полностью."
    if status == 409 or "Conflict" in d:
        return ("Конфликт: этот бот уже получает сообщения в другом месте — запущена ещё одна копия программы "
                "(в том числе на другом компьютере) или бот подключён к другому сервису. Закройте другие копии.")
    if status == 429:
        return "Telegram временно ограничил частоту запросов; повтор через минуту."
    return d or f"ошибка Telegram (код {status})"


def _response_error(response, result):
    parameters = result.get("parameters") if isinstance(result, dict) else None
    retry_after = parameters.get("retry_after") if isinstance(parameters, dict) else None
    try:
        retry_after = max(0, float(retry_after)) if retry_after is not None else None
    except (TypeError, ValueError):
        retry_after = None
    status = response.status_code
    description = result.get("description") if isinstance(result, dict) else ""
    code = "rate_limited" if status == 429 else {
        401: "auth_required",
        403: "access_denied",
        409: "request_conflict",
    }.get(status, "telegram_error")
    return TgError(explain(status, description), status=status, code=code, retry_after=retry_after)


class TgApi:
    def __init__(self, token: str, proxy: str = "", api_base: str = ""):
        # токен иногда копируют с пробелами, переносами или префиксом «bot»
        t = "".join((token or "").split())
        if t.lower().startswith("bot") and ":" in t[3:]:
            t = t[3:]
        self.token = t
        self.base = (api_base or API_BASE).strip().rstrip("/")
        import requests             # сетевой стек - при первом обращении к Telegram (план 7.2 п. 1, Н15)
        self.s = requests.Session()
        if proxy:
            self.s.proxies = {"http": proxy.strip(), "https": proxy.strip()}

    def call(self, method, files=None, timeout=40, **params):
        import requests
        data = {}
        for k, v in params.items():
            if v is None:
                continue
            data[k] = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
        try:
            r = self.s.post(self._url(method), data=data, files=files, timeout=(12, timeout))
        except requests.exceptions.ProxyError as e:
            raise TgError(scrub(f"Прокси-сервер не отвечает или отклоняет подключение: {e}"),
                          code="proxy_error") from None
        except requests.RequestException as e:
            kind = "превышено время ожидания" if isinstance(e, requests.exceptions.Timeout) else "соединение не установлено"
            raise TgError(f"Нет связи с сервером Telegram ({self.base.split('//')[-1]}): {kind}. Вероятно, доступ к Telegram "
                          "из этой сети ограничен — нужен прокси или VPN на компьютере (см. «Настройки»).",
                          code="network_error") from None
        try:
            res = r.json()
        except ValueError:
            raise TgError(explain(r.status_code, f"сервер ответил не в формате Telegram (код {r.status_code})"),
                          status=r.status_code, code="invalid_response") from None
        if not res.get("ok"):
            raise _response_error(r, res)
        return res["result"]

    def _url(self, method):
        return f"{self.base}/bot{self.token}/{method}"

    def me(self):
        return self.call("getMe")

    def delete_webhook(self):
        """Если бот ранее был подключён к другому сервису через webhook, getUpdates не работает (ошибка 409)."""
        try:
            self.call("deleteWebhook", drop_pending_updates="false")
        except TgError:
            pass

    def updates(self, offset=None, timeout=25):
        # параметр timeout метода и таймаут HTTP-запроса различаются: HTTP ждёт дольше
        import requests
        data = {"offset": offset, "timeout": timeout,
                "allowed_updates": json.dumps(["message", "callback_query", "my_chat_member"])}
        try:
            r = self.s.post(self._url("getUpdates"),
                            data={k: v for k, v in data.items() if v is not None}, timeout=(12, timeout + 15))
            res = r.json()
        except requests.RequestException as e:
            raise TgError(scrub(f"Нет связи с Telegram: {e}"), code="network_error") from None
        except ValueError:
            raise TgError("Сервер Telegram ответил не в формате JSON.", code="invalid_response") from None
        if not res.get("ok"):
            raise _response_error(r, res)
        return res["result"]

    def send(self, chat_id, text, buttons=None, reply_to=None, force_reply=False):
        markup = None
        if buttons:
            markup = {"inline_keyboard": buttons}
        elif force_reply:
            markup = {"force_reply": True, "selective": True}
        # ограничение Telegram — 4096 символов
        # делим по строкам, чтобы не разрезать HTML-разметку (как ссылки «ДЕЛО»)
        chunks, cur = [], ""
        for line in text.split("\n"):
            if len(cur) + len(line) + 1 > 3900 and cur:
                chunks.append(cur); cur = ""
            cur = (cur + "\n" + line) if cur else line
        chunks.append(cur)
        last = None
        for i, ch in enumerate(chunks):
            last = self.call("sendMessage", chat_id=chat_id, text=ch, parse_mode="HTML",
                             disable_web_page_preview=True,
                             reply_markup=markup if i == len(chunks) - 1 else None,
                             reply_to_message_id=reply_to if i == 0 else None,
                             allow_sending_without_reply=True)
        return last

    def photo(self, chat_id, png: bytes, caption="", force_reply=True):
        markup = {"force_reply": True, "selective": True} if force_reply else None
        return self.call("sendPhoto", chat_id=chat_id, caption=caption, reply_markup=markup,
                         files={"photo": ("captcha.png", png, "image/png")}, timeout=60)

    def document(self, chat_id, content: bytes, filename: str, caption=""):
        return self.call("sendDocument", chat_id=chat_id, caption=caption,
                         files={"document": (filename, content)}, timeout=120)

    def answer(self, callback_id, text=None):
        try:
            self.call("answerCallbackQuery", callback_query_id=callback_id, text=text)
        except TgError:
            pass

    def set_commands(self, commands):
        return self.call("setMyCommands", commands=[{"command": c, "description": d} for c, d in commands])
