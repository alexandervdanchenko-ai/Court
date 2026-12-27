"""Картотека арбитражных дел (КАД, kad.arbitr.ru): адреса карточек, разбор карточки и календаря,
скачивание актов, сопоставление заседаний с определениями, сборка обособленных споров.

ВАЖНО о доступе к kad.arbitr.ru. Сайт защищён проверкой браузера (fp.js/wasm) и капчей, прямые
http-запросы блокируются. Поэтому страницы КАД читаются ТОЛЬКО через встроенное окно браузера
программы (courtmon/browser.py + courtmon/cdp.py), как уже сделано для портала mos-gorsud.ru
(см. courtmon/mosgorsud.py: _browser_html, fetch). Капча проходится человеком в окне программы;
обход проверки браузера или капчи не предусмотрен и не допускается.

СВЕРКА НА ЖИВОМ САЙТЕ. Реальную разметку карточки КАД и формат календаря заседаний невозможно
проверить без доступа к сайту в будний день. Функции parse_card / parse_calendar / _browser_html
написаны по ПРЕДПОЛАГАЕМОЙ структуре сайта и помечены TODO: их селекторы нужно сверить на живых
данных. Логика, не зависящая от разметки (разбор номера дела, извлечение дат из текста актов,
сопоставление заседаний с актами, сборка обособленных споров), проверена модульными тестами.

Длинное тире не используется - только дефис.
"""
import re
from urllib.parse import urlsplit, unquote
from dataclasses import dataclass, field

from . import arb_extract as AX

BASE = "https://kad.arbitr.ru"
# карточка готова, когда появился её номер или список хронологии (сверено на сохранённых страницах КАД)
READY_JS = "document.querySelector('.js-case-header-case_num, #chrono_list_content, .b-case-chrono') !== null"
# проверка браузера / капча КАД: модальное окно капчи ВИДИМО и содержимого карточки ещё нет
CAPTCHA_JS = ("(function(){var m=document.querySelector('.b-pravocaptcha-modal_wrapper, #captcha, .b-checking');"
              "return !!(m && m.offsetParent !== null && (m.children.length || m.textContent.trim()));})()")


# Раскрытие хронологии в окне браузера: по умолчанию записи производств не загружены (заголовки свёрнуты),
# а длинная хронология разбита на страницы. Сценарий раскрывает каждое производство, листает страницы
# стрелкой «→» и возвращает HTML всех записей .b-chrono-item (сверено на сохранённых страницах КАД).
EXPAND_JS = r"""(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const count = () => document.querySelectorAll('.b-chrono-item').length;
  let partial = false;
  const heads = [...document.querySelectorAll('.js-chrono-item-header')]
    .filter(h => !h.classList.contains('b-chrono-item-header--vks') && h.querySelector('.b-case-instance'));
  for (const h of heads) {
    if (h.classList.contains('b-chrono-item-header-expanded')) continue;
    (h.querySelector('.js-collapse') || h).click();
    for (let i = 0; i < 40 && !h.classList.contains('b-chrono-item-header-expanded'); i++) await sleep(250);
    if (!h.classList.contains('b-chrono-item-header-expanded')) partial = true;
  }
  if (!heads.length) partial = true;
  let settled = false, last = -1;
  for (let i = 0; i < 40; i++) { const n = count(); if (n === last && n > 0) { settled = true; break; } last = n; await sleep(500); }
  if (!settled) partial = true;
  const keep = new Map();
  const add = () => document.querySelectorAll('.b-chrono-item').forEach(e => keep.set(e.outerHTML, 1));
  add();
  const pagers = document.querySelectorAll('.js-chrono-pagination').length;
  for (let p = 0; p < pagers; p++) {
    for (let page = 0; page < 40; page++) {
      const pg = document.querySelectorAll('.js-chrono-pagination')[p];
      if (!pg) { partial = true; break; }
      const cont = pg.closest('.js-chrono-items-container') || document;
      const first = () => { const f = cont.querySelector('.b-chrono-item'); return f ? f.outerHTML : ''; };
      const arrows = pg.querySelectorAll('.js-chrono-pagination-pager-item--arrow');
      const next = arrows[arrows.length - 1];
      if (!next) { partial = true; break; }
      if (next.classList.contains('disabled') || next.classList.contains('g-hidden')) break;
      const before = first();
      (next.querySelector('a') || next).click();
      let changed = false;
      for (let i = 0; i < 32; i++) { await sleep(250); if (first() !== before) { changed = true; break; } }
      if (!changed) { partial = true; break; }
      await sleep(300);
      add();
      if (page === 39) partial = true; // bounded traversal, may have more records
    }
  }
  return (partial || !keep.size ? '<!-- cm-kad-chrono-partial -->' : '<!-- cm-kad-chrono-complete -->') + [...keep.keys()].join('');
})()"""


class KadError(Exception):
    pass


# ---------------------------------------------------------------- номер и адреса
# А40-366112/2025 ; код суда (А40 - АС г. Москвы) + номер + год
NUMBER_RE = re.compile(r"^\s*[АA]\d{1,3}\s*-\s*\d+\s*/\s*\d{4}\s*(?:~[^\s]+)?\s*$")
_NUMBER_PARTS = re.compile(r"[АA](\d{1,3})\s*-\s*(\d+)\s*/\s*(\d{4})")


def normalize_number(number: str) -> str:
    """Приводит номер арбитражного дела к виду А40-366112/2025 (кириллическая А, без пробелов)."""
    if not number:
        return ""
    m = _NUMBER_PARTS.search(number.replace(" ", ""))
    if not m:
        return number.strip()
    return f"А{m.group(1)}-{m.group(2)}/{m.group(3)}"


def court_code(number: str) -> str:
    """Код арбитражного суда из номера дела: «А40» для А40-366112/2025."""
    m = _NUMBER_PARTS.search((number or "").replace(" ", ""))
    return f"А{m.group(1)}" if m else ""


def _url_parts(url):
    """Only the fixed court origin. No userinfo, control characters, or alternate host."""
    if not isinstance(url,str) or not url or any(ord(c)<32 or c.isspace() for c in url) or "\\" in url:
        return None
    try:
        p,b=urlsplit(url),urlsplit(BASE)
        if (p.scheme,p.hostname,p.port)!=(b.scheme,b.hostname,b.port) or p.username or p.password:
            return None
        decoded=unquote(p.path)
        if "\\" in decoded or any(ord(c)<32 for c in decoded) or any(t in (".","..") for t in decoded.split("/")) \
                or re.search(r"%2f|%5c",p.path,re.I):
            return None
        return p
    except (ValueError,TypeError):
        return None


def is_kad_url(url: str) -> bool:
    return _url_parts(url) is not None


def is_card_url(url: str) -> bool:
    return bool(card_id_from_url(url))


def card_id_from_url(url: str) -> str:
    p=_url_parts(url)
    m=re.fullmatch(r"/Card/([0-9a-f-]{8,64})/?",p.path,re.I) if p else None
    return m.group(1).lower() if m else ""


def _verified_card_id(url):
    from .kad_search import official_card_url
    target = official_card_url(url)
    return target.rsplit("/", 1)[-1] if target else ""


def _source_id(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", value))


def _check_tab_identity(tab, requested):
    if _verified_card_id(tab.eval("location.href")) != _verified_card_id(requested):
        raise KadError("КАД открыл другой адрес карточки. Данные не применены.")


def card_url(card_id: str) -> str:
    return f"{BASE}/Card/{card_id}"


# коды арбитражных судов первой инстанции (субъектовые) - для определения наименования суда.
# TODO(сверка): пополнить справочник по мере необходимости; апелляция/округ определяются из карточки.
COURT_NAMES = {
    "А40": "Арбитражный суд города Москвы",
    "А41": "Арбитражный суд Московской области",
    "А56": "Арбитражный суд города Санкт-Петербурга и Ленинградской области",
    "А60": "Арбитражный суд Свердловской области",
}


def court_name(number: str) -> str:
    return COURT_NAMES.get(court_code(number), "")


# ---------------------------------------------------------------- данные карточки
@dataclass
class ArbAct:
    """Опубликованный судебный акт (обычно определение или решение) в карточке дела."""
    ext_id: str = ""      # устойчивый идентификатор документа в КАД (ключ скачивания/дедупликации)
    name: str = ""        # тип акта («Определение», «Решение»)
    date: str = ""        # дата акта ДД.ММ.ГГГГ
    url: str = ""         # ссылка на PDF
    instance: str = ""    # инстанция (первая, апелляция, округ)
    text: str = ""        # извлечённый текст (после скачивания/распознавания)
    judge: str = ""       # судья из вкладки «Электронное дело» (если указан)
    legacy_ids: list = field(default_factory=list)  # старые data-id этой же ссылки, только из карточки


@dataclass
class ArbHearing:
    """Запись календаря заседаний карточки (дата/время/зал; предмет сайт не указывает)."""
    date: str = ""        # ДД.ММ.ГГГГ
    time: str = ""        # ЧЧ:ММ
    place: str = ""       # зал
    instance: str = ""
    subject: str = ""     # предмет - заполняется после сопоставления с определением
    subtype: str = ""
    act_ext_id: str = ""  # определение, которым заседание назначено (если найдено)
    questions: list = field(default_factory=list)  # вопросы заседания из хронологии (collect_hearing_questions)


@dataclass
class ArbEvent:
    """Запись хронологии карточки (.b-chrono-item): документ, событие или поступившее ходатайство."""
    date: str = ""        # ДД.ММ.ГГГГ
    kind: str = ""        # вид записи («Определение», «Ходатайства», «Информация о принятом судебном акте»)
    text: str = ""        # содержание («Об отложении судебного разбирательства»)
    who: str = ""         # судья (судьи) или подавшее документ лицо
    instance: str = ""    # производство (суд и инстанция)
    instance_id: str = ""
    hearing_date: str = ""   # «Дата и время судебного заседания» в записи
    hearing_time: str = ""
    hearing_place: str = ""
    url: str = ""         # ссылка на PDF, если документ опубликован
    ext_id: str = ""      # идентификатор документа в КАД (data-id), если есть
    publish_at: str = ""  # «Дата публикации» документа на сайте (может отличаться от даты акта)
    judges: str = ""      # судебный состав / судья-докладчик (rollover записи)


@dataclass
class ArbCard:
    url: str = ""
    card_id: str = ""
    number: str = ""
    court: str = ""
    is_bankruptcy: bool = False
    parties: list = field(default_factory=list)   # (роль, наименование, ИНН)
    acts: list = field(default_factory=list)       # [ArbAct]
    calendar: list = field(default_factory=list)   # [ArbHearing] - все заседания дела
    instances: list = field(default_factory=list)  # перечень производств в одной карточке: {id, label, court, ...}
    events: list = field(default_factory=list)     # [ArbEvent] - полная хронология (все страницы)
    judge: str = ""                                # судья основного производства (суд по номеру дела)
    numbers: list = field(default_factory=list)    # все номера из шапки (напр. 09АП-.../ГГГГ и А40-.../ГГГГ)
    category: str = ""                             # категория спора из шапки (у банкротства - «о несостоятельности...»)
    stage: str = ""                                # «первая инстанция» / «апелляционная инстанция» (шапка)
    entry_date: str = ""                           # дата поступления дела в суд из шапки («30 декабря 2025»)
    age: str = ""                                  # длительность рассмотрения из шапки («10 месяцев 6 дней»)
    partial: bool = False                          # раскрытие полной хронологии не подтверждено
    chronology_complete: bool = False               # explicit source traversal marker


# ---------------------------------------------------------------- признак банкротства
BANKRUPTCY_RE = re.compile(r"несостоятельн|банкрот", re.I)


def looks_bankruptcy(number: str, title: str = "", category: str = "") -> bool:
    """Дело о банкротстве: по категории/заголовку карточки («о несостоятельности (банкротстве)»)."""
    return bool(BANKRUPTCY_RE.search(" ".join([title or "", category or ""])))


# ---------------------------------------------------------------- доступ к сайту (через окно браузера)
def _browser_html(port, url, timeout=45, visible_wait=180, on_manual=None, expected_number="", strict_identity=False):
    """Страница КАД через окно браузера программы.

    Без адаптера сохраняется прежнее ожидание человека в видимой вкладке. С
    ``on_manual`` капча или обоснованно изменённая разметка сразу передаётся общей
    очереди, а вкладка остаётся открытой. Успехом считается только валидная
    карточка ожидаемого дела, не исчезновение модального окна.

    TODO(сверка на живом сайте): селекторы READY_JS/CAPTCHA_JS и момент готовности
    карточки и календаря нужно проверить на kad.arbitr.ru в будний день."""
    from .cdp import Chrome, hold, handoff
    from .gas import profile_dir
    if not port:
        return None
    ch = Chrome(profile_dir(), port)
    if not ch.running():
        # окно могло быть закрыто по простою (cdp.close_idle): открывается снова, как для mos-gorsud.ru
        try:
            ch.launch("about:blank", minimized=True)      # фоновая проверка: окно не поверх работы пользователя
        except Exception:  # noqa - браузер не открылся: как прежде, «нужно окно браузера»
            return None
    state = None
    with ch.background_tab() as tab:
        tab.navigate(url, timeout=timeout)
        ok = tab.wait(READY_JS, 30)
        html = tab.eval("document.documentElement.outerHTML", timeout=30) or ""
        captcha = bool(tab.eval(CAPTCHA_JS))
        from .kad_captcha import CAPTCHA, CARD, LAYOUT_CHANGED, UNEXPECTED_CARD, classify_html
        state = classify_html(html, expected_number)
        # A visible human verification always wins, even if a stale card is behind it.
        if captcha:
            state = CAPTCHA
        if state == CARD:
            if ok:
                if strict_identity:
                    _check_tab_identity(tab, url)
                result = _with_chrono(tab, html)
                if strict_identity:
                    _check_tab_identity(tab, url)
                return result
            raise KadError("КАД показал содержимое карточки, но страница не достигла состояния готовности")
        if state == UNEXPECTED_CARD:
            raise KadError("КАД вернул карточку другого дела; сведения не применены")
        if state not in (CAPTCHA, LAYOUT_CHANGED):
            raise KadError("КАД вернул нераспознанный ответ; это не распознано как капча")
        if state == LAYOUT_CHANGED and on_manual is None:
            raise KadError("Изменилась разметка КАД; требуется проверка человеком.")
    # Видимая вкладка остаётся на странице проверки. Адаптер регистрирует запрос и
    # прерывает только оставшуюся очередь КАД; человек подтверждает прохождение сам.
    with hold(ch.key, "проверка браузера КАД"), ch.tab(url, url) as t:
        t.call("Page.bringToFront")
        if on_manual is not None:
            handoff(t, "ручная проверка КАД")
            on_manual(state)
            raise KadError("Обработчик ручной проверки КАД не остановил очередь")
        if t.wait(f"({READY_JS}) && !({CAPTCHA_JS})", visible_wait):
            visible_html = t.eval("document.documentElement.outerHTML", timeout=30) or ""
            from .kad_captcha import CARD, classify_html
            if classify_html(visible_html, expected_number) == CARD:
                if strict_identity:
                    _check_tab_identity(t, url)
                result = _with_chrono(t, visible_html)
                if strict_identity:
                    _check_tab_identity(t, url)
                return result
        if t.eval(CAPTCHA_JS):
            handoff(t, "ручная проверка КАД")
    raise KadError("kad.arbitr.ru запросил проверку браузера - пройдите её в окне браузера программы и повторите")


def _with_chrono(tab, html):
    """Дописывает к странице записи хронологии всех производств и всех страниц (EXPAND_JS)."""
    try:
        extra = tab.eval(EXPAND_JS, timeout=150) or ""
    except Exception:  # noqa - сохраним данные шапки, но проверка явно частичная
        extra = "<!-- cm-kad-chrono-partial -->"
    if not isinstance(extra, str) or "<!-- cm-kad-chrono-complete -->" not in extra or "b-chrono-item" not in extra:
        extra = "<!-- cm-kad-chrono-partial -->" + (extra if isinstance(extra, str) else "")
    block = '<div id="cm-chrono-all" style="display:none">' + extra + "</div>"
    return html.replace("</body>", block + "</body>") if "</body>" in html else html + block


def fetch(session, url, port=None, on_manual=None, expected_number="", strict_identity=False):
    """HTML страницы КАД. Требует окна браузера программы (прямые запросы сайт блокирует)."""
    if not is_card_url(url) or (strict_identity and not _verified_card_id(url)):
        raise KadError("Недопустимый адрес карточки КАД.")
    if not port:
        raise KadError("Для картотеки КАД нужно окно браузера программы (прямые запросы kad.arbitr.ru блокирует). "
                       "Откройте окно браузера программы и повторите.")
    strict = {"strict_identity": True} if strict_identity else {}
    html = _browser_html(port, url, on_manual=on_manual, expected_number=expected_number, **strict)
    if not html:
        raise KadError("Не удалось прочитать страницу kad.arbitr.ru через окно браузера.")
    return html


def fetch_card(session, url, port=None, on_manual=None, expected_number="", strict_identity=False) -> ArbCard:
    strict = {"strict_identity": True} if strict_identity else {}
    return parse_card(fetch(session, url, port, on_manual=on_manual, expected_number=expected_number, **strict), url)


# ---------------------------------------------------------------- разбор карточки (сверено на страницах КАД)
# Роли сторон КАД задаются классом столбца таблицы участников.
_PARTY_ROLES = {"plaintiffs": "Истец/заявитель", "defendants": "Ответчик/должник",
                "third": "Третье лицо", "others": "Иное лицо"}
# Вид акта определяется по имени файла PDF (A40-..._ГГГГММДД_Opredelenija.pdf и т. п.).
_DOC_TYPES = ((re.compile(r"Reshenij|Postanovlenij", re.I), "Решение/постановление"),
              (re.compile(r"Opredelenij", re.I), "Определение"),
              (re.compile(r"Ispolnitel", re.I), "Исполнительный лист"),
              (re.compile(r"Zajavlenij|Isk", re.I), "Заявление"))


def _act_type_from_url(href: str) -> str:
    for rx, label in _DOC_TYPES:
        if rx.search(href or ""):
            return label
    return "Судебный акт"


def _doc_id(href: str) -> str:
    """Устойчивый идентификатор документа из ссылки /Kad/PdfDocument/<caseId>/<docId>/<файл>.pdf."""
    identity = _act_identity(href)
    return identity[1] if identity else ""


def _card_doc_id(href, card_id):
    """Публичный PDF должен принадлежать именно разбираемой карточке КАД."""
    identity = _act_identity(href)
    return identity[1] if identity and card_id and identity[0] == card_id.lower() else ""


def _txt(el):
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip() if el is not None else ""


_HEARING_RE = re.compile(r"(\d{2}\.\d{2}\.\d{4})(?:\s*,\s*(\d{1,2}:\d{2}))?\s*,?\s*(.*)$")


def _hearing_parts(text):
    """«21.09.2026, 15:20, ЗАЛ 4» / «17.11.2026, 15:30 , Зал судебных заседаний № 11021» -> (дата, время, зал)."""
    m = _HEARING_RE.search(text or "")
    if not m:
        return "", "", ""
    t = m.group(2) or ""
    if t:
        h, mi = t.split(":")
        t = f"{int(h):02d}:{mi}"
    place = re.sub(r"^[\s,]+|[\s,]+$", "", m.group(3) or "")
    return m.group(1), t, place


def _short_judge(name):
    """«Бубнова Н. Л.» -> «Бубнова Н.Л.» (как на сайтах судов общей юрисдикции)."""
    return re.sub(r"([А-ЯЁA-Z])\.\s+(?=[А-ЯЁA-Z]\.)", r"\1.", (name or "").strip())


# ---------------------------------------------------------------- шапка карточки
_STAGE_WORDS = {"первой": "первая", "апелляционной": "апелляционная", "кассационной": "кассационная",
                "надзорной": "надзорная"}
_AGE_RE = re.compile(r"((?:\d+\s+(?:год|года|лет|месяц|месяца|месяцев|день|дня|дней)\s*)+)$")
_ENTRY_RE = re.compile(r"\d{2}\s+[а-яё]+\s+\d{4}")


def _parse_header(card, htext: str):
    """Шапка карточки КАД (сверено на живых страницах А40-366112/2025 и А40-77343/2025):
    «<номера> Рассматривается в апелляционной инстанции <категория спора> <срок рассмотрения>
    <дата поступления ДД месяц ГГГГ> Отслеживать дело ...». У банкротного дела категория -
    «о несостоятельности (банкротстве) организаций и граждан», у обычного - например «экономические
    споры по гражданским правоотношениям». Стадия шапки - инстанция, где дело находится сейчас;
    перечень производств (все инстанции) разбирается отдельно по заголовкам хронологии."""
    m = re.search(r"Рассматривается в ([а-яё]+) инстанции", htext or "")
    if m:
        card.stage = _STAGE_WORDS.get(m.group(1), m.group(1)) + " инстанция"
    rest = htext[m.end():] if m else (htext or "")
    me = _ENTRY_RE.search(rest)
    if me:
        card.entry_date = me.group(0)
    before = (rest[:me.start()] if me else rest).strip()
    ma = _AGE_RE.search(before)
    if ma:
        card.age = re.sub(r"\s+", " ", ma.group(1)).strip()
        before = before[:ma.start()]
    card.category = re.sub(r"\s+", " ", before).strip(" ,")


def collect_hearing_questions(card):
    """Вопросы каждого заседания из хронологии карточки (без текстов актов).

    На одно заседание могут быть назначены несколько вопросов разными определениями: у каждой записи
    хронологии с «Дата и время судебного заседания» есть своя дата, вид и содержание. Группируем их по
    (дата, время, производство). Записи «Информация о принятом судебном акте» и «Событие» (например,
    «Назначено онлайн-заседание») - подтверждения того же назначения, а не отдельные вопросы: они идут
    следом за определением, но предмет вопроса даёт запись с PDF (обычно «Определение») либо заявление,
    которое рассматривается. Точный предмет (кто заявитель и что решено) уточняется разбором текста акта
    (arb_extract.analyze_act) - заголовок хронологии его не содержит."""
    qs = {}
    for ev in card.events:
        if not ev.hearing_date:
            continue
        key = (ev.hearing_date, ev.hearing_time, ev.instance)
        qs.setdefault(key, []).append({
            "date": ev.date, "kind": ev.kind, "text": ev.text, "who": ev.who,
            "ext_id": ev.ext_id, "url": ev.url, "has_pdf": bool(ev.url),
        })
    return qs


def hearing_subject(questions):
    """Краткий предмет заседания по его вопросам: содержание назначивших определений (без дублей
    служебных записей «Информация о принятом судебном акте»)."""
    texts = []
    for q in questions or []:
        if q.get("kind") == "Информация о принятом судебном акте":
            continue
        t = (q.get("text") or "").strip()
        if t and t not in texts:
            texts.append(t)
    return "; ".join(texts)


def hearing_time(value):
    """Валидное время HH:MM; неизвестное или некорректное время не подменяем полуночью."""
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", (value or "").strip())
    if not m:
        return ""
    hour, minute = map(int, m.groups())
    return f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else ""


def upcoming_hearings(card, now=None):
    """Будущие заседания; неизвестное время оставляем до конца указанного дня.

    На одну дату сначала идут оставшиеся заседания с известным временем, затем без времени.
    Не изменяем исходную карточку и не выдумываем время явки.
    """
    from datetime import datetime
    now = now or datetime.now()
    out = []
    for h in card.calendar:
        try:
            day = datetime.strptime(h.date, "%d.%m.%Y").date()
        except (ValueError, TypeError):
            continue
        clock = hearing_time(h.time)
        if day < now.date():
            continue
        if day == now.date() and clock:
            hour, minute = map(int, clock.split(":"))
            if (hour, minute, 0, 0) < (now.hour, now.minute, now.second, now.microsecond):
                continue
        out.append((day, not bool(clock), clock, h))
    return [h for _, _, _, h in sorted(out, key=lambda p: p[:3])]


def parse_card(html: str, url: str) -> ArbCard:
    """Разбор HTML карточки дела КАД (kad.arbitr.ru/Card/<id>). Разметка сверена на сохранённых страницах
    живой карточки (дело А40-366112/2025, ноябрь 2026):
    - номер - .js-case-header-case_num; признак банкротства - текст шапки .b-case-header;
    - стороны - таблица участников (столбцы plaintiffs/defendants/third/others; у банкротного дела это
      «Кредиторы (заявители)» и «Должники»);
    - производства - заголовки .b-chrono-item-header (data-id; инстанция в .l-col strong, суд в
      .instantion-name, итоговый акт в h2.b-case-result a, «Следующее заседание: ...» в .b-instanceAdditional).
      В одной карточке бывают разные производства одного номера (например, заявления о компенсации за
      нарушение разумного срока в АС округа) - каждое помечается своим судом и датой итога;
    - хронология - .b-chrono-item (data-instance_id, data-date, data-id документа): вид (.case-type), судья
      или заявитель (.case-subject), содержание (.b-case-result-text, ссылка на PDF), «Дата и время
      судебного заседания» (.additional-info). Хронология многостраничная: окно браузера программы
      раскрывает все производства и все страницы (EXPAND_JS) и дописывает записи в конец страницы;
    - «Электронное дело» - .b-case-chrono-ed-item: опубликованные акты со ссылками на PDF."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html or "", "html.parser")
    card = ArbCard(url=url, card_id=card_id_from_url(url), partial=("<!-- cm-kad-chrono-partial -->" in (html or "")))
    card.chronology_complete = (not card.partial and "<!-- cm-kad-chrono-complete -->" in (html or "")
                                and soup.select_one("#cm-chrono-all .b-chrono-item") is not None)

    header = soup.select_one(".b-case-header")
    htext = header.get_text(" ", strip=True) if header else ""
    # В карточке может быть несколько номеров (например, номер апелляции 09АП-.../ГГГГ и номер дела
    # первой инстанции А40-.../ГГГГ). Берём именно арбитражный номер дела (А..-../....).
    cands = [e.get_text(strip=True) for e in (header.select(".js-case-header-case_num") if header else [])]
    for v in cands:
        if v and v not in card.numbers:
            card.numbers.append(v)
    if soup.title:
        cands.append(soup.title.get_text(strip=True))
    num = ""
    for cand in cands:
        if _NUMBER_PARTS.search((cand or "").replace(" ", "")):
            num = cand
            break
    if not num:
        num = cands[0] if cands else ""
    if not num:
        m = _NUMBER_PARTS.search(htext.replace(" ", ""))
        num = m.group(0) if m else ""
    card.number = normalize_number(num)
    card.court = court_name(card.number)
    card.is_bankruptcy = looks_bankruptcy(card.number, htext)
    _parse_header(card, htext)

    # Каждый участник сохраняется отдельно, в том числе однофамильцы и совпадающие роли.
    from . import arb_participants
    roles = dict(_PARTY_ROLES)
    if card.is_bankruptcy:
        roles.update({"plaintiffs": "Кредитор (заявитель)", "defendants": "Должник"})
    card.parties = arb_participants.parse(soup, roles)

    # производства (заголовки хронологии); заголовок вкладки «Онлайн-заседания» (--vks) - не производство
    inst_by_id = {}
    known_acts = set()
    for item in soup.select(".b-chrono-item-header"):
        if "b-chrono-item-header--vks" in (item.get("class") or []) or not item.select_one(".b-case-instance"):
            continue
        inst_el = item.select_one(".l-col strong")
        instance = _txt(inst_el)
        source_court = _txt(item.select_one(".instantion-name"))
        court_ = source_court or card.court
        de = item.select_one(".b-reg-date")
        md = re.search(r"\d{2}\.\d{2}\.\d{4}", _txt(de))
        date = md.group(0) if md else ""
        link = item.select_one("h2.b-case-result a[href]")
        href = link["href"] if link and link.has_attr("href") else ""
        if href.startswith("/"):
            href = BASE + href
        result = _txt(link)
        source_id = item.get("data-id") or ""
        iid = source_id or f"i{len(inst_by_id)}"
        rec = {"id": iid, "source_id": source_id, "source_court": source_court,
               "instance": instance, "court": court_, "date": date, "result": result, "url": href,
               "next": ""}
        nxt = item.select_one(".b-instanceAdditional")
        if nxt:
            rec["next"] = re.sub(r"^\s*Следующее заседание:\s*", "", _txt(nxt))
        inst_by_id[iid] = rec
        card.instances.append(rec)
        ext = _card_doc_id(href, card.card_id)
        if ext and ext not in known_acts:
            kind = _act_type_from_url(href)
            name = f"{kind}: {result}" if (result and kind != "Судебный акт") else (result or kind)
            rec["act"] = ArbAct(ext_id=ext, name=name, date=date, url=href, instance=instance)
            card.acts.append(rec["act"])
            known_acts.add(ext)
    # подписи производств: суд + инстанция; одинаковые (два производства в АС округа) различаются датой итога
    labels = {}
    for rec in card.instances:
        base = f"{rec['court']}, {rec['instance'].lower()}" if rec["instance"] else rec["court"]
        labels.setdefault(base, []).append(rec)
    for base, recs in labels.items():
        for rec in recs:
            if len(recs) > 1 and rec["date"]:
                rec["label"] = f"{base} (итог {rec['date']})"
            elif len(recs) > 1 and not rec["result"]:
                rec["label"] = f"{base} (в производстве)"
            else:
                rec["label"] = base
            if rec.get("act") is not None:
                rec["act"].instance = rec["label"]

    # хронология (все страницы, если окно браузера их раскрыло); дубли страниц отбрасываются
    seen_ev = set()
    for it in soup.select(".b-chrono-item"):
        iid = it.get("data-instance_id") or ""
        date = (it.get("data-date") or "").strip() or _txt(it.select_one(".case-date"))
        kind = _txt(it.select_one(".case-type"))
        res = it.select_one(".b-case-result-text")
        if res is not None:
            for hidden in res.select(".g-valid_sign"):
                hidden.decompose()
        text = _txt(res)
        who = ", ".join(_txt(s) for s in it.select(".case-subject span[title]")) or _txt(it.select_one(".case-subject"))
        hd = ht = hp = ""
        add = it.select_one(".additional-info")
        addt = _txt(add)
        if "заседани" in addt.lower():
            hd, ht, hp = _hearing_parts(addt.split("заседания", 1)[-1])
        elif addt and not text:
            text = addt
        link = it.select_one("a.js-case-result-text--doc_link[href], h2.b-case-result a[href]")
        href = link["href"] if link is not None and link.has_attr("href") else ""
        if href.startswith("/"):
            href = BASE + href
        doc = it.get("data-id") or _doc_id(href)
        pub = it.select_one(".b-case-publish_info")
        pub_m = re.search(r"\d{2}\.\d{2}\.\d{4}(?:\s+\d{2}:\d{2}:\d{2})?", _txt(pub))
        roll = _txt(it.select_one(".js-judges-rolloverHtml"))
        # Preserve contradictory explicit rooms until the calendar can mark the slot uncertain.
        key = (iid, date, kind, text, who, hd, ht, hp)
        if key in seen_ev or not (date or text):
            continue
        seen_ev.add(key)
        rec = inst_by_id.get(iid)
        ev = ArbEvent(date=date, kind=kind, text=text, who=who, instance=(rec or {}).get("label", ""),
                      instance_id=iid, hearing_date=hd, hearing_time=ht, hearing_place=hp, url=href, ext_id=doc or "",
                      publish_at=pub_m.group(0) if pub_m else "", judges=roll[:200])
        card.events.append(ev)
        ext = _card_doc_id(href, card.card_id)
        if ext and ext not in known_acts:
            # data-id принадлежит записи хронологии, а не обязательно PDF.
            known_acts.add(ext)
            kind_ = kind or _act_type_from_url(href)
            card.acts.append(ArbAct(ext_id=ext, name=f"{kind_}: {text}" if text else kind_, date=date, url=href,
                                    instance=ev.instance))
        if ext and doc and str(doc)!=ext:
            for act in card.acts:
                if act.ext_id==ext and doc not in act.legacy_ids:
                    act.legacy_ids.append(str(doc))
                    break

    # «Электронное дело»: все опубликованные акты со ссылками на PDF; судья по каждому акту
    for li in soup.select(".b-case-chrono-ed-item"):
        a = li.select_one("a.b-case-chrono-ed-item-link[href]")
        if a is None:
            continue
        href = a["href"]
        if href.startswith("/"):
            href = BASE + href
        ext = _card_doc_id(href, card.card_id)
        j = li.select_one(".b-case-chrono-ed-item-declarers-name")
        judge_ = _short_judge((j.get("title") or _txt(j)) if j is not None else "")
        if ext and judge_:
            for act in card.acts:
                if act.ext_id == ext and not act.judge:
                    act.judge = judge_
        if not ext or ext in known_acts:
            continue
        known_acts.add(ext)
        date = _txt(li.select_one(".b-case-chrono-ed-item-date"))
        court_ = _txt(li.select_one(".b-case-chrono-ed-item-declarers b")).rstrip(",")
        card.acts.append(ArbAct(ext_id=ext, name=f"{_act_type_from_url(href)}: {_txt(a)}", date=date, url=href,
                                instance=court_, judge=judge_))

    # судья основного производства (суд по номеру дела): последний указанный в его хронологии
    main_ids = [r["id"] for r in card.instances if card.court and r["court"] == card.court] or \
               [r["id"] for r in card.instances[-1:]]
    for ev in card.events:            # хронология идёт от новых записей к старым
        if ev.instance_id in main_ids and ev.who and not re.search(r"[\"«]|ООО|АО |ИП |\bлиц", ev.who) \
                and re.search(r"[А-ЯЁ][а-яё]+\s+[А-ЯЁ]\.\s*[А-ЯЁ]\.$", ev.who.split(",")[0].strip()) \
                and not re.search(r"Ходатайств|Заявлени|Отзыв|Дополнени|Жалоб", ev.kind):
            card.judge = _short_judge(ev.who.split(",")[0])
            break

    card.calendar = parse_calendar(soup)
    # заседания: «Следующее заседание» производства и «Дата и время судебного заседания» в записях хронологии
    have = {(h.date, h.time, h.instance) for h in card.calendar}
    for rec in card.instances:
        if rec["next"]:
            d, t, p = _hearing_parts(rec["next"])
            if d and (d, t, rec["label"]) not in have:
                have.add((d, t, rec["label"]))
                card.calendar.append(ArbHearing(date=d, time=t, place=p, instance=rec["label"]))
    for ev in card.events:
        if ev.hearing_date and (ev.hearing_date, ev.hearing_time, ev.instance) not in have:
            have.add((ev.hearing_date, ev.hearing_time, ev.instance))
            card.calendar.append(ArbHearing(date=ev.hearing_date, time=ev.hearing_time, place=ev.hearing_place,
                                            instance=ev.instance))
    # вопросы заседаний из хронологии: на одно заседание - все назначившие его записи
    questions = collect_hearing_questions(card)
    for h in card.calendar:
        h.questions = questions.get((h.date, h.time, h.instance), [])
        if not h.subject:
            h.subject = hearing_subject(h.questions)
    return card


def parse_calendar(soup) -> list:
    """Заседания дела из карточки. На странице карточки КАД отдельного блока с датами будущих
    заседаний нет (в хронологии - только опубликованные акты), поэтому обычно список пуст, а даты
    заседаний восстанавливаются из текста определений. Если на странице всё же есть блок календаря
    (сохранённая страница «Календарь»), он разбирается здесь."""
    out = []
    for row in soup.select(".b-case-calendar tr, .calendar-item, .b-calendar-item, .js-calendar-item"):
        txt = row.get_text(" ", strip=True)
        md = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", txt)
        if not md:
            continue
        mt = re.search(r"(\d{1,2}):(\d{2})", txt)
        out.append(ArbHearing(date=md.group(0),
                              time=f"{int(mt.group(1)):02d}:{mt.group(2)}" if mt else "",
                              place=AX._find_place(txt)))
    return out


class _Empty:
    def get_text(self, *a, **k):
        return ""


# ---------------------------------------------------------------- скачивание акта
# Акт КАД отдаётся только сеансу окна браузера (проверка браузера и капча КАД проходятся человеком, их обход не
# допускается), поэтому файл читается запросом fetch внутри вкладки. Чтобы программа не держала в памяти весь файл
# и его base64 (прежде: строка base64 в JSON ответа протокола, её разбор и раскодированная копия - около четырёх
# размеров файла сразу), файл остаётся в памяти вкладки и передаётся порциями ACT_CHUNK во временный файл рядом с
# целевым (скрытый .part, как mosgorsud.download_doc); целевой файл появляется только после полного получения
# (os.replace с повторами). Свои давние .part в папке убираются.
ACT_CHUNK = 1024 * 1024            # порция передачи из вкладки, байт (base64 - около 1,4 МБ на одно обращение)
ACT_MAX = 512 * 1024 * 1024        # больше - не акт; защита от бесконечной передачи

FETCH_KEEP_JS = r"""(async (u, k) => {
  try {
    const r = await fetch(u, {credentials: 'same-origin', redirect: 'error'});
    if (!r.ok) return {error: r.status};
    const limit=512*1024*1024;
    const length=r.headers.get('content-length');
    const expected=length===null ? null : Number(length);
    if (expected!==null && (!Number.isSafeInteger(expected) || expected<0 || expected>limit)) return {error:'size'};
    const rd=r.body.getReader(); const chunks=[]; let total=0;
    while(true){const x=await rd.read();if(x.done)break; total+=x.value.length;
      if(total>limit){await rd.cancel();return {error:'size'};}chunks.push(x.value);}
    const encoding=r.headers.get('content-encoding');
    if(expected!==null && (!encoding || encoding==='identity') && total!==expected) return {error:'incomplete'};
    const b=new Uint8Array(total);let offset=0;
    for(const c of chunks){b.set(c,offset);offset+=c.length;}
    chunks.length=0;
    (window.__cmActs = window.__cmActs || {})[k] = b;
    const h = b.subarray(0, 256); let s = '';
    for (let i = 0; i < h.length; i++) s += String.fromCharCode(h[i]);
    const ct=r.headers.get('content-type')||'';
    const html = b.length<=2000000 && (ct.includes('html') || s.trimStart().toLowerCase().startsWith('<!doctype') || s.trimStart().toLowerCase().startsWith('<html'))
                 ? new TextDecoder().decode(b) : '';
    return {size: b.length, type: ct, head: btoa(s), viewer: html};
  } catch (e) { return {error: String(e)}; }
})"""
CHUNK_JS = r"""((k, o, n) => {
  const b = (window.__cmActs || {})[k]; if (!b) return null;
  const c = b.subarray(o, o + n); let s = '';
  for (let i = 0; i < c.length; i += 32768) s += String.fromCharCode.apply(null, c.subarray(i, i + 32768));
  return btoa(s);
})"""
DROP_JS = "((k) => { if (window.__cmActs) delete window.__cmActs[k]; return true; })"


def _act_identity(url):
    p=_url_parts(url)
    if p is None:
        return None
    m=re.fullmatch(r"/(?:Kad/PdfDocument|Document/Pdf)/([0-9a-z-]{1,64})/([0-9a-z-]{1,64})/([^/]+\.pdf)",p.path,re.I)
    return (m.group(1).lower(),m.group(2).lower()) if m else None


def act_destination(folder, act):
    import hashlib
    from pathlib import Path
    from .monitor import safe_name
    identity=_act_identity(act.url)
    if not identity:
        raise KadError("Недопустимая ссылка на судебный акт КАД.")
    # Same case and document through viewer and PDF URL obtain identical identity.
    # The URL's case/document IDs are stable even if the portal changes a title,
    # route or chronology event ID. Preserve the old digest for canonical records.
    digest=hashlib.sha256(("|".join((*identity,identity[1]))).encode()).hexdigest()[:20]
    stem=safe_name(f"{act.date or 'КАД'} {act.name}")[:90].rstrip(" .")
    return Path(folder)/f"{stem} [{digest}].pdf"


def _ordinary_pdf(path):
    import os
    from pathlib import Path
    p=Path(path)
    try:
        st=p.lstat()
        if p.is_symlink() or getattr(st,"st_file_attributes",0)&1024 or not p.is_file():
            return False
        if st.st_size<10 or st.st_size>ACT_MAX:
            return False
        with p.open("rb") as f:
            if not re.match(rb"%PDF-(?:1\.[0-7]|2\.0)[\x00\t\n\f\r ]", f.read(12)):
                return False
            f.seek(max(0,st.st_size-65536))
            # The last marker must actually terminate the file; a fake or interrupted
            # PDF with another payload appended is not accepted.
            return f.read().rstrip(b"\x00\t\n\f\r ").endswith(b"%%EOF")
    except OSError:
        return False


def _receipt_path(path):
    # Hidden technical record ignored by the inbox sorter. No URLs or document text.
    return path.with_name("." + path.name + ".cm-kad.json")


def _file_sha256(path):
    import hashlib
    h=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):
            h.update(chunk)
    return h.hexdigest()


def _identity_digest(destination, path):
    return {"v":1,"destination":destination.name,"sha256":_file_sha256(path),"size":path.stat().st_size}


def _destination_tag(path):
    m=re.search(r"\[([0-9a-f]{20})\](?: \((?:[2-9]|[1-9]\d)\))?$",path.stem)
    return m.group(1) if m else ""


def _related_act_files(dest):
    """Existing candidate filenames only, including changed titles with the same stable identity."""
    tag=_destination_tag(dest)
    for p in dest.parent.iterdir():
        if p.suffix.lower()!=dest.suffix.lower():
            continue
        if tag:
            if _destination_tag(p)==tag:
                yield p
        elif p==dest or re.fullmatch(re.escape(dest.stem)+r" \((?:[2-9]|[1-9]\d)\)",p.stem):
            yield p


def _cached_act_or_free(dest):
    import json
    from pathlib import Path
    dest=Path(dest)
    tag=_destination_tag(dest)
    # A previous retry may have used a suffix or a different title; a free
    # primary name does not prove that the document has never been saved.
    for p in _related_act_files(dest):
        r=_receipt_path(p)
        if p.is_symlink() or r.is_symlink():
            continue
        try:
            if not r.is_file() or r.stat().st_size>4096 or not _ordinary_pdf(p):
                continue
            record=json.loads(r.read_text(encoding="utf-8"))
            name=record.get("destination") if isinstance(record,dict) else None
            if not isinstance(name,str) or Path(name).name!=name:
                continue
            recorded=dest.with_name(name)
            if (tag and _destination_tag(recorded)!=tag) or (not tag and recorded!=dest):
                continue
            if record==_identity_digest(recorded,p):
                return p,p
        except (OSError,ValueError,TypeError):
            pass
    for i in range(1,100):
        p=dest if i==1 else dest.with_name(f"{dest.stem} ({i}){dest.suffix}")
        r=_receipt_path(p)
        if not (p.exists() or p.is_symlink() or r.exists() or r.is_symlink()):
            return None,p
    raise OSError("Не найдено свободное имя судебного акта.")


def _write_receipt(destination,path):
    import json
    record=_identity_digest(destination,path)
    # Exclusive: never overwrite an existing user file masquerading as receipt.
    receipt=_receipt_path(path)
    with receipt.open("x",encoding="utf-8") as f:
        json.dump(record,f,separators=(",",":"))
    from . import mosgorsud as MG
    MG._set_attrs(receipt,MG._FILE_ATTRIBUTE_HIDDEN)


def _publish_pdf(tmp,dest):
    """Publish complete file without replacing an existing PDF or symlink."""
    import os
    from . import mosgorsud as MG
    MG._set_attrs(tmp,MG._FILE_ATTRIBUTE_NORMAL)
    # A process may have stopped after publishing the PDF but before its receipt.
    # After an independent successful transfer, identical bytes prove recovery;
    # never trust a bare existing PDF before the transfer or overwrite it.
    expected_hash=None
    def same_pdf(path):
        nonlocal expected_hash
        try:
            if not _ordinary_pdf(path) or path.stat().st_size!=tmp.stat().st_size:
                return False
            if expected_hash is None:
                expected_hash=_file_sha256(tmp)
            return _file_sha256(path)==expected_hash
        except OSError:
            return False
    for candidate in _related_act_files(dest):
        if same_pdf(candidate):
            MG._unlink(tmp)
            return candidate
    for i in range(1,100):
        target=dest if i==1 else dest.with_name(f"{dest.stem} ({i}){dest.suffix}")
        if target.exists() or target.is_symlink() or _receipt_path(target).exists() or _receipt_path(target).is_symlink():
            if same_pdf(target):
                MG._unlink(tmp)
                return target
            continue
        try:
            if os.name=="nt":
                # Windows rename does not replace an existing destination.
                os.rename(tmp,target)
            else:
                os.link(tmp,target)
                tmp.unlink()
            return target
        except FileExistsError:
            if same_pdf(target):
                MG._unlink(tmp)
                return target
            continue
        except PermissionError:
            continue
    raise OSError("Не удалось безопасно сохранить PDF без перезаписи файлов.")


def download_act(session, act: "ArbAct", folder, port=None, guard=None):
    """Скачивает PDF акта в папку (во «_ВХОДЯЩИЕ») через окно браузера программы (fetch с credentials внутри
    вкладки КАД). Файл передаётся из вкладки порциями во временный файл и появляется под своим именем только
    целиком (см. выше). Ошибка записи на диск - OSError, как прежде. Возвращает путь сохранённого файла (если
    целевой файл занят другой программой - «<имя> (2)», см. mosgorsud._replace).

    TODO(сверка на живом сайте): ссылки на PDF в КАД отдаются только с валидной сессией браузера -
    проверить, что загрузка через окно браузера работает на живых документах."""
    from pathlib import Path
    from .monitor import mark_downloaded
    if guard is not None:
        guard()
    if not _act_identity(act.url):
        raise KadError("Недопустимая ссылка на судебный акт КАД.")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    identity_dest=act_destination(folder,act)
    cached,_free=_cached_act_or_free(identity_dest)
    if cached is not None:
        return cached
    # Recovery of previously issued receipts using the old event identifier.
    # A receipt is checked against the exact same court case and document IDs.
    import hashlib
    canonical_tag=_destination_tag(identity_dest)
    identity=_act_identity(act.url)
    for alias in (getattr(act,"legacy_ids",[]) or [])[:4]:
        legacy_tag=hashlib.sha256(("|".join((*identity,str(alias)))).encode()).hexdigest()[:20]
        legacy=identity_dest.with_name(identity_dest.name.replace(f"[{canonical_tag}]",f"[{legacy_tag}]"))
        cached,_free=_cached_act_or_free(legacy)
        if cached is not None:
            return cached
    path = None
    why = "нужно окно браузера программы"
    if port:
        from .cdp import Chrome
        from .gas import profile_dir
        try:
            if guard is not None:
                guard()
            ch = Chrome(profile_dir(), port)
            if ch.running():
                # Opening a new tab navigates to the court website.
                if guard is not None:
                    guard()
                with ch.background_tab(BASE + "/") as tab:
                    if not tab.wait(_ready_on(BASE), 20):
                        if guard is not None:
                            guard()
                        raise KadError("Не открылась страница КАД.")
                    viewer={}
                    if guard is not None:
                        guard()
                    path,why=_fetch_pdf_to(tab,act.url,identity_dest,viewer)
                    if path is None and why=="html":
                        for inner in _pdf_links_in_html(viewer.get("html"),act.url):
                            # A viewer can supply a second independent PDF
                            # request; an earlier admission does not authorize it.
                            if guard is not None:
                                guard()
                            path,why=_fetch_pdf_to(tab,inner,identity_dest)
                            if path or why!="не PDF":
                                break
        except (OSError,KadError):
            raise
        except Exception as ex:
            # A revoked/cancelled guard is not a browser or court failure.
            if guard is not None:
                from .monitor import MonitoringInterrupted
                if isinstance(ex, MonitoringInterrupted):
                    raise
                guard()
            # Browser construction/launch/navigation can fail before the inner fetch;
            # do not drop the whole case or its already received events.
            raise KadError("Не удалось прочитать ответ окна браузера КАД.") from None
    if path is None:
        if guard is not None:
            guard()
        if why=="html":
            why="КАД вернул страницу вместо PDF; пройдите проверку браузера самостоятельно."
        raise KadError(f"не удалось скачать акт «{act.name}» ({why})")
    mark_downloaded(path,act.url)
    try:
        _write_receipt(identity_dest,path)
    except OSError:
        # The PDF is intact. A failed recovery receipt must not hide success.
        pass
    return path


def pdf_candidates(url):
    """Only a genuine KAD document URL; no inferred link after access denial."""
    return [url] if _act_identity(url) else []


def _pdf_links_in_html(html, original=None):
    if not isinstance(html,str) or not html or len(html)>2_000_000:
        return []
    # Challenge content is not a document viewer. Never click/solve it.
    if re.search(r"pravocaptcha|captcha|проверка браузера|введите символы",html,re.I):
        return []
    identity=_act_identity(original) if original else None
    links=re.findall(r"""(?:src|href|data)=["']([^"']*(?:/Document/Pdf/|\.pdf)[^"']*)["']""",html,re.I)
    out=[]
    for h in links:
        h=h.replace("&amp;","&")
        url=BASE+h if h.startswith("/") and not h.startswith("//") else h
        if (_act_identity(url) and (identity is None or _act_identity(url)==identity)
                and url!=original and url not in out):
            out.append(url)
            if len(out)>=2:  # viewer must not create an unbounded retry queue
                break
    return out


def _ready_on(base):
    import json
    return f"location.origin === {json.dumps(base.rstrip('/'))} && document.readyState === 'complete'"


def _not_pdf(head, ctype):
    return "html" if head[:200].lstrip().lower().startswith((b"<!doctype", b"<html")) or "html" in (ctype or "") \
        else "не PDF"


def _fetch_pdf_to(tab, url, dest, viewer=None):
    """(путь, причина неудачи): файл через окно браузера (сессия и куки КАД) порциями во временный файл рядом с
    dest и os.replace. Принимается только PDF полной заявленной длины. Ошибки диска - OSError."""
    import base64
    import json
    import secrets
    from . import mosgorsud as MG
    k = secrets.token_hex(8)
    res = tab.eval(f"{FETCH_KEEP_JS}({json.dumps(url)}, {json.dumps(k)})", timeout=120) or {}
    try:
        if res.get("error"):
            error=res["error"]
            return None, f"ответ сайта: {error}" if type(error) is int else "не удалось получить ответ сайта"
        head = base64.b64decode(res.get("head") or "", validate=True)
        if head[:5] != b"%PDF-":
            why=_not_pdf(head, res.get("type", ""))
            if viewer is not None and why=="html" and isinstance(res.get("viewer"),str):
                viewer["html"]=res["viewer"][:2_000_000]
            return None,why
        size = int(res.get("size") or 0)
        if size <= 0 or size > ACT_MAX:
            return None, f"неверный размер файла: {size}"
        f, tmp = MG.tmp_beside(dest)            # OSError (диск) - вызывающему коду, как прежде
        done = 0
        try:
            with f:
                while done < size:
                    b64 = tab.eval(f"{CHUNK_JS}({json.dumps(k)}, {done}, {ACT_CHUNK})", timeout=60)
                    if not b64:
                        break
                    chunk = base64.b64decode(b64, validate=True)
                    del b64
                    if len(chunk)!=min(ACT_CHUNK,size-done):
                        break
                    f.write(chunk)
                    done += len(chunk)
                    del chunk
            if done != size:
                MG._unlink(tmp)
                return None, f"файл получен из окна браузера не полностью: {done} из {size} байт"
            if not _ordinary_pdf(tmp):
                MG._unlink(tmp)
                return None, "PDF повреждён или не завершён"
            return _publish_pdf(tmp, dest), ""
        except BaseException:
            MG._unlink(tmp)
            raise
    finally:
        if res.get("size") is not None:
            try:
                tab.eval(f"{DROP_JS}({json.dumps(k)})", timeout=20)
            except Exception:  # noqa - вкладка закрывается после скачивания, память вкладки освободится
                pass


# ---------------------------------------------------------------- сопоставление заседаний и актов
def _to_min(time_str):
    m = re.match(r"(\d{1,2}):(\d{2})", time_str or "")
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def match_calendar_to_acts(calendar, act_appointments):
    """Сопоставляет каждую запись календаря дела с определением, которым заседание назначено.

    calendar - список ArbHearing (из карточки).
    act_appointments - список (act_ext_id, Appointment, analysis) по разобранным актам.

    Для каждой записи календаря ищем акт, в котором назначено заседание на ту же дату (и, если есть,
    близкое время и совпадающий зал). Найденному заседанию проставляются предмет, тип спора и ссылка
    на определение. Заседания без найденного определения помечаются «предмет не установлен».
    Возвращает тот же список calendar (изменённый на месте)."""
    for h in calendar:
        best = None
        best_score = -1
        for ext_id, appt, analysis in act_appointments:
            if appt.date != h.date:
                continue
            score = 1
            if h.time and appt.time:
                dm = abs((_to_min(h.time) or 0) - (_to_min(appt.time) or 0))
                if dm == 0:
                    score += 2
                elif dm <= 30:
                    score += 1
                else:
                    continue  # время указано у обоих, но сильно расходится - не этот акт
            if h.place and appt.place and _place_key(h.place) == _place_key(appt.place):
                score += 1
            if score > best_score:
                best, best_score = (ext_id, appt, analysis), score
        if best is not None:
            ext_id, appt, analysis = best
            h.act_ext_id = ext_id
            h.subject = analysis.subject or h.subject or "предмет не установлен"
            h.subtype = analysis.subtype
        else:
            h.subject = h.subject or "предмет не установлен"
    return calendar


def _place_key(place):
    m = re.search(r"\d+[A-Za-zА-Яа-я]*", place or "")
    return m.group(0).lower() if m else (place or "").lower()


# ---------------------------------------------------------------- сборка обособленных споров
def subcase_key(analysis) -> str:
    """Устойчивый ключ обособленного спора по типу спора и заявителю/ответчику. Акты одного спора
    (назначение заседания, его отложение, итоговое определение) дают один и тот же ключ, что сшивает
    их в одну цепочку заседаний."""
    party = _norm(analysis.applicant) or _norm(analysis.respondent)
    parts = [p for p in [analysis.subtype or "", party] if p]
    return "|".join(parts) or "основное"


def _norm(s):
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def group_acts_into_subcases(acts_with_analysis):
    """Сшивает акты в обособленные споры.

    acts_with_analysis - список (ArbAct, ActAnalysis). Для обычного искового дела все акты попадают
    в один спор («основное»). Для банкротного дела акты распределяются по ключам (включение в реестр +
    заявитель и т. п.), плюс отдельная цепочка «отчёт АУ».
    Возвращает {ключ_спора: {"subtype", "applicant", "respondent", "amount_kop", "acts": [ArbAct]}}."""
    out = {}
    for act, analysis in acts_with_analysis:
        key = subcase_key(analysis)
        rec = out.setdefault(key, {"subtype": analysis.subtype, "applicant": analysis.applicant,
                                   "respondent": analysis.respondent, "amount_kop": analysis.amount_kop,
                                   "acts": []})
        rec["acts"].append(act)
        # дополняем сведения спора непустыми значениями из более информативных актов
        for f in ("subtype", "applicant", "respondent"):
            if not rec[f] and getattr(analysis, f):
                rec[f] = getattr(analysis, f)
        if rec["amount_kop"] is None and analysis.amount_kop is not None:
            rec["amount_kop"] = analysis.amount_kop
    return out
