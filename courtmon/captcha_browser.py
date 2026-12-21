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


class BrowserCheckPaused(BrowserCheckError):
    """Сайт временно приостановлен после неуспешной ручной проверки."""

    def __init__(self, message, retry_wait=0.0):
        super().__init__(message)
        self.retry_wait = max(0.0, float(retry_wait))


def _has_resume_ticket(center, source, url, case_ref):
    """Есть ли уже созданную заявку именно этой страницы: её можно продолжить даже во время паузы источника."""
    for rec in center.pending(source):
        if rec.get("url", "") == url and rec.get("case_ref", "") == case_ref:
            return True
    return False


def run(ch, url, ready_js, visible_wait, source, reason, case_ref="", on_ready=None,
        center=None, sleep=None, clock=None):
    """Открыть проверку человеку и вернуть HTML готовой страницы.

    Ожидание своей очереди входит в общий visible_wait, поэтому несколько одновременных заданий не складывают
    неограниченные таймауты. on_ready(tab, html) выполняется до закрытия вкладки (например, раскрытие хронологии
    КАД). При успехе заявка завершается до возврата результата; повторный мониторинг может безопасно продолжить
    обработку с того же URL. При ошибке связи исходное исключение сохраняется, а заявка получает retry-backoff.

    Если источник уже получил паузу после неуспешной проверки, новая серия обращений не начинается до её конца.
    Существующая заявка той же страницы остаётся доступной: её может открыть человек кнопкой, а worker может
    продолжить её после перезапуска — пауза не должна блокировать завершение уже востребованной проверки.
    """
    from . import captcha_center as CC
    center = center or CC.center()
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    url = CC._clean(url, 2000)
    case_ref = CC._clean(case_ref, 160)
    paused_for = center.retry_wait(source)
    if paused_for > 0 and not _has_resume_ticket(center, source, url, case_ref):
        minutes = max(1, (int(paused_for) + 59) // 60)
        raise BrowserCheckPaused(
            f"Сайт временно приостановлен после незавершённой проверки; повтор через {minutes} мин",
            retry_wait=paused_for,
        )
    ticket = center.request(source, url, case_ref, reason, checkpoint="browser_html", ready_js=ready_js)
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
