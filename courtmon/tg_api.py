"""Минимальный клиент Telegram Bot API (длинный опрос getUpdates)."""
import json

import requests

API = "https://api.telegram.org/bot{token}/{method}"


class TgError(Exception):
    pass


class TgApi:
    def __init__(self, token: str):
        self.token = token.strip()
        self.s = requests.Session()

    def call(self, method, files=None, timeout=40, **params):
        data = {}
        for k, v in params.items():
            if v is None:
                continue
            data[k] = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
        try:
            r = self.s.post(API.format(token=self.token, method=method), data=data, files=files, timeout=timeout)
            res = r.json()
        except (requests.RequestException, ValueError) as e:
            raise TgError(f"Нет связи с Telegram: {e}")
        if not res.get("ok"):
            raise TgError(res.get("description", "ошибка Telegram"))
        return res["result"]

    def me(self):
        return self.call("getMe")

    def updates(self, offset=None, timeout=25):
        # параметр timeout метода и таймаут HTTP-запроса различаются: HTTP ждёт дольше
        data = {"offset": offset, "timeout": timeout,
                "allowed_updates": json.dumps(["message", "callback_query", "my_chat_member"])}
        try:
            r = self.s.post(API.format(token=self.token, method="getUpdates"),
                            data={k: v for k, v in data.items() if v is not None}, timeout=timeout + 15)
            res = r.json()
        except (requests.RequestException, ValueError) as e:
            raise TgError(f"Нет связи с Telegram: {e}")
        if not res.get("ok"):
            raise TgError(res.get("description", "ошибка Telegram"))
        return res["result"]

    def send(self, chat_id, text, buttons=None, reply_to=None, force_reply=False):
        markup = None
        if buttons:
            markup = {"inline_keyboard": buttons}
        elif force_reply:
            markup = {"force_reply": True, "selective": True}
        # ограничение Telegram — 4096 символов
        chunks = [text[i:i + 3900] for i in range(0, len(text), 3900)] or [""]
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
        self.call("setMyCommands", commands=[{"command": c, "description": d} for c, d in commands])
