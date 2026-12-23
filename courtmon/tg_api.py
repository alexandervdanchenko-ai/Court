"""Минимальный клиент Telegram Bot API (длинный опрос getUpdates)."""
import json
from .pilot_integrations import active as pilot_active, notice as pilot_notice


import re as _re

API_BASE = "https://api.telegram.org"
TOKEN_RE = _re.compile(r"(bot)?\d{6,}:[A-Za-z0-9_-]{20,}")


def scrub(text):
    """Токен бота никогда не попадает в сообщения и журналы."""
    return TOKEN_RE.sub("<токен скрыт>", str(text))


class TgError(Exception):
    def __init__(self, message, status=None, code="", retry_after=None, description=""):
        super().__init__(message)
        self.status = status
        self.code = code
        self.retry_after = retry_after
        self.description = description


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
    result = result if isinstance(result, dict) else {}
    parameters = result.get("parameters") if isinstance(result.get("parameters"), dict) else {}
    retry_after = parameters.get("retry_after")
    if isinstance(retry_after, bool) or not isinstance(retry_after, (int, float)) or retry_after < 0:
        retry_after = None
    status = response.status_code
    description = scrub(str(result.get("description") or ""))
    code = "rate_limited" if status == 429 or retry_after is not None else {
        401: "auth_required",
        403: "access_denied",
        409: "request_conflict",
    }.get(status, "api_error")
    return TgError(explain(status, description), status=status, code=code,
                   retry_after=retry_after, description=description)


class TgApi:
    def __init__(self, token: str, proxy: str = "", api_base: str = ""):
        if pilot_active():
            raise TgError(pilot_notice("Telegram"), code="local_pilot")
        # токен иногда копируется с пробелами, переносами или префиксом «bot»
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
        if pilot_active():
            raise TgError(pilot_notice("Telegram"), code="local_pilot")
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
                          status=r.status_code, code="invalid_response")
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
        # делим по строкам, чтобы не разрезать HTML-разметку (в том числе ссылки «ДЕЛО»)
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

    def download_file(self, file_id, max_bytes):
        """Скачать один документ Bot API с жёстким лимитом и без переадресаций.

        ``file_path`` — только относительный путь, выданный getFile. Он никогда не
        становится самостоятельным URL и не может выйти за пределы ``/file/bot…/``.
        """
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
            raise ValueError("max_bytes должен быть положительным целым.")
        info = self.call("getFile", file_id=file_id)
        if not isinstance(info, dict) or info.get("file_id") != file_id:
            raise TgError("Telegram вернул некорректный ответ getFile.", code="invalid_response")
        path = info.get("file_path")
        parts = path.split("/") if isinstance(path, str) else []
        if not path or len(path) > 512 or path.startswith("/") or "\\" in path or \
                any(not _re.fullmatch(r"[A-Za-z0-9_.-]+", part) or part in (".", "..") for part in parts):
            raise TgError("Telegram вернул некорректный путь документа.", code="invalid_response")
        size = info.get("file_size")
        if size is not None and (isinstance(size, bool) or not isinstance(size, int) or size < 0):
            raise TgError("Telegram вернул некорректный размер документа.", code="invalid_response")
        if size is not None and size > max_bytes:
            raise TgError("Документ Telegram превышает разрешённый размер.", status=413, code="payload_too_large")
        import requests
        try:
            response = self.s.get(f"{self.base}/file/bot{self.token}/{path}", stream=True,
                                  timeout=(12, 120), allow_redirects=False)
        except requests.RequestException:
            raise TgError("Нет связи с сервером Telegram при скачивании документа.",
                          code="network_error") from None
        try:
            if response.status_code != 200:
                raise _response_error(response, {})
            length = response.headers.get("Content-Length")
            if length is not None:
                try:
                    declared = int(length)
                except (TypeError, ValueError):
                    raise TgError("Telegram вернул некорректный Content-Length.", code="invalid_response") from None
                if declared < 0 or declared > max_bytes:
                    raise TgError("Документ Telegram превышает разрешённый размер.",
                                  status=413, code="payload_too_large")
            chunks, total = [], 0
            for chunk in response.iter_content(64 * 1024):
                total += len(chunk)
                if total > max_bytes:
                    raise TgError("Документ Telegram превышает разрешённый размер.",
                                  status=413, code="payload_too_large")
                chunks.append(chunk)
            return b"".join(chunks)
        except requests.RequestException:
            raise TgError("Скачивание документа Telegram прервано.", code="network_error") from None
        finally:
            response.close()

    def answer(self, callback_id, text=None):
        try:
            self.call("answerCallbackQuery", callback_query_id=callback_id, text=text)
        except TgError:
            pass

    def set_commands(self, commands):
        self.call("setMyCommands", commands=[{"command": c, "description": d} for c, d in commands])
