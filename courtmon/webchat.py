"""ИИ-помощник через веб-чат DeepSeek (chat.deepseek.com) в окне браузера программы — без ключа API.

Программа открывает чат во вкладке своего окна браузера (того же, что для ГАС «Правосудие»; вход в DeepSeek
выполняется один раз и сохраняется в профиле), вставляет запрос, отправляет его и читает ответ, когда он перестаёт
меняться. Веб-чат не умеет вызывать инструменты программы напрямую, поэтому для ИИ-помощника используется текстовый
протокол: модель отвечает блоком {"tool": имя, "arguments": {...}}, программа выполняет инструмент и отправляет
результат следующим сообщением в тот же чат.

Ограничения: разметка сайта может меняться (тогда нужно обновить селекторы ниже); ответы идут медленнее, чем через
API; одновременно выполняется один запрос; длинные материалы ограничены размером сообщения веб-чата.
"""
import json
import re
import threading
import time
from urllib.parse import urlsplit

BASE = "https://chat.deepseek.com"
URL = BASE + "/"
MAX_PROMPT = 120_000          # символов в одном сообщении
_lock = threading.Lock()

INPUT = "document.querySelector('textarea')"
ANSWERS_JS = r"""(() => {
  const all = Array.from(document.querySelectorAll('.ds-markdown')).filter(e => !e.closest('[class*="think"]'));
  const last = all.length ? all[all.length - 1] : null;
  return {n: all.length, text: last ? last.innerText : '', busy: !!document.querySelector('[aria-label*="Stop" i], [aria-label*="Остановить" i]')};
})()"""
LOGIN_JS = "/sign_in|/login/.test(location.pathname) || !!document.querySelector('input[type=password]')"
SET_VALUE_JS = r"""((text) => {
  const el = document.querySelector('textarea'); if (!el) return -1;
  el.focus();
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(el, text);
  el.dispatchEvent(new Event('input', {bubbles: true}));
  return el.value.length;
})"""
CLICK_SEND_JS = r"""(() => {
  const ta = document.querySelector('textarea'); if (!ta) return false;
  let box = ta.parentElement;
  for (let i = 0; i < 6 && box; i++, box = box.parentElement) {
    const bs = Array.from(box.querySelectorAll('[role="button"], button')).filter(b => b.getAttribute('aria-disabled') !== 'true' && !b.disabled);
    if (bs.length) { bs[bs.length - 1].click(); return true; }
  }
  return false;
})()"""
BUSY_TEXT = re.compile(r"server is busy|сервер занят|try again later|повторите попытку позже", re.I)


class WebChatError(Exception):
    pass


def _chrome(port):
    from .cdp import Chrome
    from .gas import profile_dir
    return Chrome(profile_dir(), port)


def open_window(port):
    """Открыть DeepSeek в окне браузера программы (для входа)."""
    ch = _chrome(port)
    if not ch.running():
        ch.launch(URL)
        return
    with ch.tab(BASE, URL) as t:
        t.call("Page.bringToFront")


def _trusted_chat_url(url):
    try:
        p = urlsplit(url)
        return p.scheme == "https" and p.netloc == "chat.deepseek.com" and not p.fragment
    except (ValueError, TypeError):
        return False


def _guarded_eval(t, expr, **kwargs):
    result = t.eval('(() => { if (location.origin !== "https://chat.deepseek.com") return {denied:true}; '
                    + "return {value: (" + expr + ")}; })()", **kwargs)
    if not isinstance(result, dict) or result.get("denied") or "value" not in result:
        raise WebChatError("Адрес страницы DeepSeek изменился. Отправка остановлена.")
    return result["value"]


def ask(port, prompt, chat_url=None, timeout=900, status=None, settle=6):
    """Отправить сообщение и дождаться ответа. chat_url — продолжить этот чат (иначе новый).
    Возвращает (текст ответа, адрес чата)."""
    say = status or (lambda _m: None)
    if len(prompt) > MAX_PROMPT:
        raise WebChatError(f"Сообщение слишком длинное для веб-чата ({len(prompt)} символов, допустимо до {MAX_PROMPT}). "
                           "Уменьшите объём материалов или подключите API.")
    if chat_url is not None and not _trusted_chat_url(chat_url):
        raise WebChatError("Недопустимый адрес чата DeepSeek.")
    with _lock:
        ch = _chrome(port)
        if not ch.running():
            say("Открываю DeepSeek в окне браузера программы…")
            ch.launch(URL)
            time.sleep(2)
        with ch.tab(BASE, chat_url or URL) as t:
            try:
                t.call("Emulation.setFocusEmulationEnabled", enabled=True)
            except Exception:  # noqa — старые версии браузера
                pass
            cur = t.eval("location.href") or ""
            target = chat_url or URL
            if chat_url is None or not cur.startswith(chat_url):
                t.navigate(target)
            if not t.wait(INPUT, 40):
                if t.eval(LOGIN_JS):
                    t.call("Page.bringToFront")
                    raise WebChatError("Войдите в DeepSeek в окне браузера программы (chat.deepseek.com) и повторите запрос.")
                raise WebChatError("Страница DeepSeek не загрузилась (поле ввода не найдено).")
            before = t.eval(ANSWERS_JS) or {"n": 0}
            say("Отправляю запрос в DeepSeek…")
            inserted = _guarded_eval(t, f"({SET_VALUE_JS})({json.dumps(prompt)})", timeout=120)
            if inserted != len(prompt):
                raise WebChatError("Не удалось безопасно заполнить поле DeepSeek.")
            time.sleep(0.7)
            if not _guarded_eval(t, CLICK_SEND_JS):
                raise WebChatError("Кнопка отправки DeepSeek не найдена.")
            t0, last, stable_since = time.time(), None, None
            say("DeepSeek отвечает…")
            while time.time() - t0 < timeout:
                time.sleep(1)
                st = t.eval(ANSWERS_JS) or {}
                if st.get("n", 0) <= before.get("n", 0):
                    if time.time() - t0 > 120:
                        raise WebChatError("DeepSeek не начал отвечать за 2 минуты — проверьте окно браузера программы.")
                    continue
                text = st.get("text") or ""
                if text != last:
                    last, stable_since = text, time.time()
                    continue
                if text.strip() and not st.get("busy") and time.time() - stable_since >= settle:
                    break
                if text.strip() and time.time() - stable_since >= settle * 4:
                    break                       # признак «идёт ответ» не исчез, но текст давно не меняется
            else:
                raise WebChatError("DeepSeek не закончил ответ за отведённое время.")
            if BUSY_TEXT.search(last or "") and len(last) < 200:
                raise WebChatError("DeepSeek сообщил, что сервер занят. Повторите запрос позже.")
            current = t.eval("location.href")
            if not _trusted_chat_url(current):
                raise WebChatError("Адрес страницы DeepSeek изменился.")
            return last.strip(), current


# ---------------------------------------------------------------- инструменты программы в веб-чате
PROTOCOL = """

ИНСТРУМЕНТЫ ПРОГРАММЫ
Ты работаешь внутри программы «Мониторинг судебных дел» и можешь пользоваться её инструментами. Чтобы вызвать
инструмент, ответь ТОЛЬКО блоком кода json такого вида (можно несколько объектов подряд, каждый — отдельным блоком):
```json
{"tool": "имя_инструмента", "arguments": {"параметр": "значение"}}
```
Ничего не пиши вокруг блока: программа выполнит инструмент и пришлёт результат следующим сообщением. Когда сведений
достаточно — ответь пользователю обычным текстом без блоков вызова. Не выдумывай результаты инструментов.

Доступные инструменты (имя — описание — параметры):
"""


def tools_text(tools):
    lines = []
    for t in tools:
        props = (t.get("schema") or {}).get("properties") or {}
        req = set((t.get("schema") or {}).get("required") or [])
        params = ", ".join(f"{k}{'*' if k in req else ''}: {v.get('type', 'string')}" for k, v in props.items())
        lines.append(f"• {t['name']} — {t['description']} ({params or 'без параметров'})")
    return PROTOCOL + "\n".join(lines) + "\n(* — обязательный параметр)"


def parse_calls(text):
    """Вызовы инструментов из ответа: [(id, имя, аргументы)] и текст без блоков вызова."""
    calls, spans = [], []
    dec = json.JSONDecoder()
    i = 0
    while True:
        j = text.find("{", i)
        if j < 0:
            break
        try:
            obj, end = dec.raw_decode(text, j)
        except ValueError:
            i = j + 1
            continue
        if isinstance(obj, dict) and isinstance(obj.get("tool"), str):
            args = obj.get("arguments") or obj.get("args") or {}
            calls.append((f"call{len(calls) + 1}", obj["tool"], args if isinstance(args, dict) else {}))
            spans.append((j, end))
        i = end
    rest = text
    for a, b in reversed(spans):
        rest = rest[:a] + rest[b:]
    rest = re.sub(r"```\s*json\s*```|```\s*```|^\s*json\s*$|^\s*(Копировать|Copy|Скачать|Download)\s*$", "", rest,
                  flags=re.M | re.I)
    return calls, rest.strip()


def messages_prompt(messages):
    """Одно сообщение для веб-чата из списка сообщений (system / user / assistant)."""
    parts = []
    for m in messages:
        if m["role"] == "system":
            parts.append("ИНСТРУКЦИИ:\n" + m["content"])
        elif m["role"] == "assistant":
            parts.append("ТВОЙ ПРЕДЫДУЩИЙ ОТВЕТ:\n" + m["content"])
        else:
            parts.append(m["content"])
    return "\n\n".join(parts)
