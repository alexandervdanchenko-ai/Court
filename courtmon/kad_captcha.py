"""Пилотный адаптер общей очереди ручной проверки для КАД Арбитр.

Адаптер только распознаёт страницу, сохраняет техническую позицию очереди и
останавливает обработку оставшихся дел КАД. Проверку проходит человек. Здесь нет
обхода капчи, передачи HTML, cookie, профиля браузера или автоматического
подтверждения прохождения.
"""
import json
import re

from .captcha_center import (
    CAPTCHA, EXPIRED, LAYOUT_CHANGED, NONE, PASSED, SUSPENDED, WAITING,
    CaptchaCenter,
)

SITE = "kad"
CARD = "card"
UNKNOWN = "unknown"
UNEXPECTED_CARD = "unexpected_card"
CHECKPOINT_VERSION = 1

_CHALLENGE_SELECTORS = (
    ".b-pravocaptcha-modal_wrapper",
    "#captcha",
    ".b-checking",
)
_CARD_CONTENT_SELECTORS = (
    "#chrono_list_content",
    ".b-case-chrono",
    ".b-chrono-item",
    ".b-case-header-desc",
    ".b-case-participants",
    "#case-category",
)
_ERROR_MARKERS = (
    "502 bad gateway",
    "503 service unavailable",
    "504 gateway timeout",
    "internal server error",
    "bad gateway",
    "gateway timeout",
    "ошибка соединения",
    "сайт временно недоступен",
)


def _same_id(left, right):
    return type(left) is type(right) and left == right


def _dedup_ids(values):
    out = []
    for value in values or []:
        if not any(_same_id(value, old) for old in out):
            out.append(value)
    return out


def _visible(element):
    """Достаточное приближение offsetParent для сохранённой или имитированной страницы."""
    if element.has_attr("hidden") or (element.get("aria-hidden") or "").lower() == "true":
        return False
    classes = {str(x).lower() for x in element.get("class") or []}
    if "g-hidden" in classes:
        return False
    style = re.sub(r"\s+", "", (element.get("style") or "").lower())
    return "display:none" not in style and "visibility:hidden" not in style


def _normalized_number(value):
    from . import kad
    number = kad.normalize_number(value or "")
    return number if kad.NUMBER_RE.fullmatch(number) else ""


def _card_number(soup):
    for element in soup.select(".js-case-header-case_num"):
        number = _normalized_number(element.get_text(" ", strip=True))
        if number:
            return number
    return ""


def _is_card(soup):
    """Настоящая карточка: номер, шапка и содержимое дела, а не исчезнувшая модальная форма."""
    return bool(
        _card_number(soup)
        and soup.select_one(".b-case-header, #b-case-header")
        and any(soup.select_one(selector) is not None for selector in _CARD_CONTENT_SELECTORS)
    )


def classify_html(html, expected_number=""):
    """Вернуть card/captcha/layout_changed/unknown/unexpected_card.

    Пустые ответы и явные ошибки сервера не считаются капчей. Изменённая разметка
    отличается от нераспознанного ответа только при наличии оболочки КАД.
    """
    if not isinstance(html, str) or not html.strip():
        return UNKNOWN
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    number = _card_number(soup)
    # A meaningful visible challenge overrides even a stale valid card behind it.
    if any(_visible(el) and (el.get_text(" ",strip=True) or el.find()) for selector in _CHALLENGE_SELECTORS
           for el in soup.select(selector)):
        return CAPTCHA
    if _is_card(soup):
        expected = _normalized_number(expected_number)
        if expected and number != expected:
            return UNEXPECTED_CARD
        return CARD

    # Сначала точные селекторы действующей проверки КАД. Скрытый пустой контейнер,
    # который присутствует и в обычной карточке, сам по себе проверкой не является.
    for selector in _CHALLENGE_SELECTORS:
        if any(_visible(element) for element in soup.select(selector)):
            return CAPTCHA

    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).lower()
    if any(marker in text for marker in _ERROR_MARKERS):
        return UNKNOWN

    title = soup.title.get_text(" ", strip=True).lower() if soup.title else ""
    kad_shell = bool(soup.select_one(
        "#b-case-header, .b-case-header, #chrono_list_content, .b-case-chrono, .b-chrono-item"
    )) or "картотека арбитражных дел" in title or "kad.arbitr.ru" in title
    return LAYOUT_CHANGED if kad_shell else UNKNOWN


def make_checkpoint(queue_ids, position, case_id, card_id=""):
    """Только технические данные продолжения; исполняемого содержимого здесь нет."""
    return {
        "version": CHECKPOINT_VERSION,
        "site": SITE,
        "queue": list(queue_ids),
        "position": position,
        "case_id": case_id,
        "card_id": card_id or "",
    }


def resume_case_ids(saved_ids, checkpoint):
    """Продолжить с сохранённой позиции; при любом сомнении - все saved_ids с начала.

    Поддерживаются обе допустимые формы вызова: полный исходный queue либо уже
    отфильтрованный центром список затронутых дел. Неотносящийся или повреждённый
    checkpoint никогда не добавляет новые идентификаторы и не исполняется.
    """
    saved = _dedup_ids(saved_ids)
    if not isinstance(checkpoint, dict):
        return saved
    try:
        if checkpoint.get("site") != SITE or checkpoint.get("version") != CHECKPOINT_VERSION:
            return saved
        queue = checkpoint.get("queue")
        position = checkpoint.get("position")
        case_id = checkpoint.get("case_id")
        card_id = checkpoint.get("card_id", "")
        if not isinstance(queue, list) or not queue or len(queue) > 10000:
            return saved
        if any(isinstance(value, bool) or not isinstance(value, (int, str)) for value in queue):
            return saved
        if len(_dedup_ids(queue)) != len(queue):
            return saved
        if isinstance(position, bool) or not isinstance(position, int) or not 0 <= position < len(queue):
            return saved
        if not _same_id(queue[position], case_id):
            return saved
        if not isinstance(card_id, str) or not re.fullmatch(r"[0-9a-fA-F-]{0,128}", card_id):
            return saved
        remaining = queue[position:]
        if saved == queue:
            return list(remaining)
        if len(saved) >= len(remaining) and saved[:len(remaining)] == remaining:
            return saved
    except (AttributeError, TypeError, ValueError):
        pass
    return saved


class KadManualRequired(Exception):
    """Оставшиеся дела КАД ждут человека; это не сбой сайта и не отмена других сайтов."""

    def __init__(self, case_ids, checkpoint, reason=CAPTCHA):
        self.site = SITE
        self.case_ids = list(case_ids)
        self.checkpoint = checkpoint
        self.reason = reason
        super().__init__("КАД Арбитр: требуется ручная проверка браузера")


class KadQueueAdapter:
    """Связь последовательной группы КАД с CaptchaCenter на соединении этой группы."""

    def __init__(self, db, case_ids, center=None, checkpoint=None):
        self.db = db
        self.center = center or CaptchaCenter(db)
        self.case_ids = resume_case_ids(case_ids, checkpoint) if checkpoint is not None \
            else _dedup_ids(case_ids)
        self.position = None
        self.case_id = None
        self.card_id = ""

    def begin_case(self, c):
        from . import kad
        case_id = c["id"]
        self.position = next(
            (index for index, value in enumerate(self.case_ids) if _same_id(value, case_id)),
            None,
        )
        if self.position is None:
            raise ValueError("дело КАД не входит в сохранённую очередь проверки")
        self.case_id = case_id
        self.card_id = kad.card_id_from_url(c["url"] or "")
        return self.position

    def checkpoint(self):
        if self.position is None:
            raise ValueError("позиция очереди КАД ещё не выбрана")
        return make_checkpoint(self.case_ids, self.position, self.case_id, self.card_id)

    def _request_manual(self, reason):
        remaining = self.case_ids[self.position:]
        checkpoint = self.checkpoint()
        # Активный запрос уже содержит самую раннюю точку остановки. Повторный
        # детект дополняет дела, но не передвигает продолжение вперёд.
        state = NONE
        try:
            state = self.center.site_status(SITE)["state"]
        except (AttributeError, KeyError, TypeError, ValueError):
            pass
        active = state in (WAITING, EXPIRED, SUSPENDED)
        self.center.request_manual(
            SITE,
            remaining,
            reason=reason,
            checkpoint=None if active else checkpoint,
        )
        raise KadManualRequired(remaining, checkpoint, reason)

    def inspect_html(self, html, c):
        """Классифицировать сохранённую/имитированную страницу в контексте текущего дела."""
        from . import kad
        self.begin_case(c)
        state = classify_html(html, c["number"] or "")
        if state == CARD:
            return CARD
        if state in (CAPTCHA, LAYOUT_CHANGED):
            self._request_manual(state)
        if state == UNEXPECTED_CARD:
            raise kad.KadError("КАД вернул карточку другого дела; сведения не применены")
        raise kad.KadError("КАД вернул нераспознанный ответ; это не распознано как капча")

    def fetch_card(self, session, c, port=None):
        """Живое получение карточки с ручной остановкой вместо блокирующего ожидания."""
        from . import kad
        self.begin_case(c)

        def on_manual(reason):
            self._request_manual(reason)

        card = kad.fetch_card(
            session,
            c["url"],
            port,
            on_manual=on_manual,
            expected_number=c["number"] or "",
        )
        expected = _normalized_number(c["number"] or "")
        actual = _normalized_number(card.number)
        if not actual or (expected and actual != expected):
            raise kad.KadError("КАД не вернул валидную карточку ожидаемого дела")
        return card


def decode_checkpoint(value):
    """Безопасно прочитать JSON из старого/внешнего вызова; ошибка означает fallback."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return None
    return value
