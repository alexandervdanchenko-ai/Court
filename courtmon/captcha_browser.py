"""Общий контур ручной проверки в браузере программы для модулей сайтов.

Никакого обхода проверки здесь нет: человек подтверждает браузер в штатной вкладке. Модуль лишь сериализует
вывод вкладок на передний план, сохраняет заявку в CaptchaCenter и автоматически продолжает прерванное чтение,
когда содержимое страницы появилось. Собственных потоков и таймеров не создаётся.
"""
import contextlib
import time
import uuid


class BrowserCheckError(Exception):
    """Проверка не завершена за отведённое время."""

    def __init__(self, message, html="", ticket_id=""):
        super().__init__(message)
        self.html = html or ""
        self.ticket_id = ticket_id or ""


class BrowserCheckBusy(BrowserCheckError):
    """До истечения срока вкладку не удалось вывести на передний план из-за другой проверки."""


def run(ch, url, ready_js, visible_wait, source, reason, case_ref="", on_ready=None,
        center=None, sleep=None, clock=None):
    """Открыть проверку человеку и вернуть HTML готовой страницы.

    Ожидание своей очереди входит в общий visible_wait, поэтому несколько одновременных заданий не складывают
    неограниченные таймауты. on_ready(tab, html) выполняется до закрытия вкладки (например, раскрытие хронологии
    КАД). При успехе заявка завершается до возврата результата; повторный мониторинг может безопасно продолжить
    обработку с того же URL. При ошибке связи исходное исключение сохраняется, а заявка получает retry-backoff.
    """
    from . import captcha_center as CC
    center = center or CC.center()
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    ticket = center.request(source, url, case_ref, reason, checkpoint="browser_html")
    key = ticket["id"]
    owner = uuid.uuid4().hex
    deadline = clock() + max(1.0, float(visible_wait))
    while True:
        rec = center.get(key)
        if not rec or rec.get("state") not in CC.PENDING:
            raise BrowserCheckError("Заявка на проверку браузера уже завершена; повторите чтение страницы",
                                    ticket_id=key)
        if center.activate(key, owner):
            break
        left = deadline - clock()
        if left <= 0:
            message = "Другая проверка браузера не завершена; эта страница ожидала своей очереди"
            # Если claim принадлежит другому worker, его активную заявку не завершаем. Невостребованная
            # waiting-заявка остаётся в центре: человек может открыть её кнопкой даже после busy-таймаута.
            center.expire(key, message, retry=False, owner=owner)
            raise BrowserCheckBusy(message, ticket_id=key)
        sleep(min(0.25, left))

    html = ""
    try:
        from .cdp import handoff, hold
        guard = hold(ch.key, reason) if getattr(ch, "key", None) else contextlib.nullcontext()
        with guard, ch.tab(url, url) as tab:
            tab.call("Page.bringToFront")
            handoff(tab, reason, url)
            if tab.wait(ready_js, max(0.1, deadline - clock())):
                html = tab.eval("document.documentElement.outerHTML", timeout=30) or ""
                if on_ready is not None:
                    html = on_ready(tab, html)
                center.resolve(key, owner)
                return html
            html = tab.eval("document.documentElement.outerHTML", timeout=30) or ""
    except Exception as ex:
        center.expire(key, f"{type(ex).__name__}: {ex}", retry=True, owner=owner)
        raise
    message = "Проверка браузера не завершена за отведённое время; пройдите её и повторите чтение"
    center.expire(key, message, retry=True, owner=owner)
    raise BrowserCheckError(message, html=html, ticket_id=key)
