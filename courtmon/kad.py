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
from dataclasses import dataclass, field

from . import arb_extract as AX

BASE = "https://kad.arbitr.ru"
# карточка готова, когда появился её номер или список хронологии (сверено на сохранённых страницах КАД)
READY_JS = "document.querySelector('.js-case-header-case_num, #chrono_list_content, .b-case-chrono') !== null"
# проверка браузера / капча КАД: модальное окно капчи ВИДИМО и содержимого карточки ещё нет
CAPTCHA_JS = ("(function(){var m=document.querySelector('.b-pravocaptcha-modal_wrapper, #captcha, .b-checking');"
              "return !!(m && m.offsetParent !== null) && !document.querySelector('.js-case-header-case_num');})()")


# Раскрытие хронологии в окне браузера: по умолчанию записи производств не загружены (заголовки свёрнуты),
# а длинная хронология разбита на страницы. Сценарий раскрывает каждое производство, листает страницы
# стрелкой «→» и возвращает HTML всех записей .b-chrono-item (сверено на сохранённых страницах КАД).
EXPAND_JS = r"""(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const count = () => document.querySelectorAll('.b-chrono-item').length;
  const heads = [...document.querySelectorAll('.js-chrono-item-header')]
    .filter(h => !h.classList.contains('b-chrono-item-header--vks') && h.querySelector('.b-case-instance'));
  for (const h of heads) {
    if (h.classList.contains('b-chrono-item-header-expanded')) continue;
    (h.querySelector('.js-collapse') || h).click();
    for (let i = 0; i < 40 && !h.classList.contains('b-chrono-item-header-expanded'); i++) await sleep(250);
  }
  let last = -1;
  for (let i = 0; i < 40; i++) { const n = count(); if (n === last && n > 0) break; last = n; await sleep(500); }
  const keep = new Map();
  const add = () => document.querySelectorAll('.b-chrono-item').forEach(e => keep.set(e.outerHTML, 1));
  add();
  const pagers = document.querySelectorAll('.js-chrono-pagination').length;
  for (let p = 0; p < pagers; p++) {
    for (let page = 0; page < 40; page++) {
      const pg = document.querySelectorAll('.js-chrono-pagination')[p];
      if (!pg) break;
      const cont = pg.closest('.js-chrono-items-container') || document;
      const first = () => { const f = cont.querySelector('.b-chrono-item'); return f ? f.outerHTML : ''; };
      const arrows = pg.querySelectorAll('.js-chrono-pagination-pager-item--arrow');
      const next = arrows[arrows.length - 1];
      if (!next || next.classList.contains('disabled') || next.classList.contains('g-hidden')) break;
      const before = first();
      (next.querySelector('a') || next).click();
      let changed = false;
      for (let i = 0; i < 32; i++) { await sleep(250); if (first() !== before) { changed = true; break; } }
      if (!changed) break;
      await sleep(300);
      add();
    }
  }
  return [...keep.keys()].join('');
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


def is_kad_url(url: str) -> bool:
    return "kad.arbitr.ru" in (url or "").lower()


def is_card_url(url: str) -> bool:
    return bool(re.search(r"kad\.arbitr\.ru/Card/[0-9a-f-]{8,}", url or "", re.I))


def card_id_from_url(url: str) -> str:
    m = re.search(r"kad\.arbitr\.ru/Card/([0-9a-f-]{8,})", url or "", re.I)
    return m.group(1) if m else ""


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


# ---------------------------------------------------------------- признак банкротства
BANKRUPTCY_RE = re.compile(r"несостоятельн|банкрот", re.I)


def looks_bankruptcy(number: str, title: str = "", category: str = "") -> bool:
    """Дело о банкротстве: по категории/заголовку карточки («о несостоятельности (банкротстве)»)."""
    return bool(BANKRUPTCY_RE.search(" ".join([title or "", category or ""])))


# ---------------------------------------------------------------- доступ к сайту (через окно браузера)
def _browser_html(port, url, timeout=45, visible_wait=180):
    """Страница КАД через окно браузера программы (как mosgorsud._browser_html). Сначала фоновая вкладка;
    если КАД показал проверку браузера/капчу - вкладка выходит на передний план и программа ждёт,
    пока человек её пройдёт.

    TODO(сверка на живом сайте): селекторы READY_JS/CAPTCHA_JS и момент готовности карточки и календаря
    нужно проверить на kad.arbitr.ru в будний день - разметка здесь предполагаемая."""
    from .cdp import Chrome
    from .gas import profile_dir
    if not port:
        return None
    ch = Chrome(profile_dir(), port)
    if not ch.running():
        # окно могло быть закрыто по простою (cdp.close_idle): открывается снова, как для mos-gorsud.ru
        # (mosgorsud.fetch); проверку браузера и капчу по-прежнему проходит только человек
        try:
            ch.launch("about:blank", minimized=True)      # фоновая проверка: окно не поверх работы пользователя
        except Exception:  # noqa - браузер не открылся: как прежде, «нужно окно браузера»
            return None
    with ch.background_tab() as tab:
        tab.navigate(url, timeout=timeout)
        ok = tab.wait(READY_JS, 30)
        html = tab.eval("document.documentElement.outerHTML", timeout=30) or ""
        if ok and "kad.arbitr.ru" in (html or "") and not tab.eval(CAPTCHA_JS):
            return _with_chrono(tab, html)
        captcha = tab.eval(CAPTCHA_JS)
    if not captcha:
        return html
    # Проверку проходит человек. Общий центр не даёт другой вкладке перехватить передний план,
    # сохраняет заявку при перезапуске и продолжает чтение с этой же страницы после готовности.
    from . import captcha_browser as CB
    try:
        return CB.run(ch, url, READY_JS, visible_wait, "kad", "проверка браузера КАД",
                      case_ref=card_id_from_url(url), on_ready=_with_chrono)
    except CB.BrowserCheckBusy as ex:
        raise KadError("КАД ждёт завершения другой проверки браузера. Завершите её и повторите чтение.") from ex
    except CB.BrowserCheckPaused as ex:
        minutes = max(1, (int(ex.retry_wait) + 59) // 60)
        raise KadError(f"kad.arbitr.ru временно приостановлен после незавершённой проверки браузера; "
                       f"повтор через {minutes} мин") from ex
    except CB.BrowserCheckError as ex:
        raise KadError("kad.arbitr.ru запросил проверку браузера - пройдите её в окне браузера программы "
                       "и повторите") from ex


def _with_chrono(tab, html):
    """Дописывает к странице записи хронологии всех производств и всех страниц (EXPAND_JS)."""
    try:
        extra = tab.eval(EXPAND_JS, timeout=150) or ""
    except Exception:  # noqa - без раскрытия остаются заголовки производств, проверка не прерывается
        extra = ""
    if not extra:
        return html
    block = '<div id="cm-chrono-all" style="display:none">' + extra + "</div>"
    return html.replace("</body>", block + "</body>") if "</body>" in html else html + block


def fetch(session, url, port=None):
    """HTML страницы КАД. Требует окна браузера программы (прямые запросы сайт блокирует)."""
    if not port:
        raise KadError("Для картотеки КАД нужно окно браузера программы (прямые запросы kad.arbitr.ru блокирует). "
                       "Откройте окно браузера программы и повторите.")
    html = _browser_html(port, url)
    if not html:
        raise KadError("Не удалось прочитать страницу kad.arbitr.ru через окно браузера.")
    return html


def fetch_card(session, url, port=None) -> ArbCard:
    return parse_card(fetch(session, url, port), url)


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
    m = re.search(r"/PdfDocument/[0-9a-f-]+/([0-9a-f-]{8,})/", href or "", re.I)
    return m.group(1) if m else ""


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
    card = ArbCard(url=url, card_id=card_id_from_url(url))

    header = soup.select_one(".b-case-header")
    htext = header.get_text(" ", strip=True) if header else ""
    # В карточке может быть несколько номеров (например, номер апелляции 09АП-.../ГГГГ и номер дела
    # первой инстанции А40-.../ГГГГ). Берём именно арбитражный номер дела (А..-../....).
    cands = [e.get_text(strip=True) for e in soup.select(".js-case-header-case_num")]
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

    # стороны (роль, наименование, ИНН); имя берём из ссылки участника, адрес/«Данные скрыты» отбрасываем
    roles = dict(_PARTY_ROLES)
    if card.is_bankruptcy:
        roles.update({"plaintiffs": "Кредитор (заявитель)", "defendants": "Должник"})
    seen = set()
    for role_cls, label in roles.items():
        for td in soup.select(f"tbody td.{role_cls}, tr td.{role_cls}"):
            for a in td.select("li a"):
                name = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
                if name and name not in seen:
                    seen.add(name)
                    card.parties.append((label, name, ""))

    # производства (заголовки хронологии); заголовок вкладки «Онлайн-заседания» (--vks) - не производство
    inst_by_id = {}
    for item in soup.select(".b-chrono-item-header"):
        if "b-chrono-item-header--vks" in (item.get("class") or []) or not item.select_one(".b-case-instance"):
            continue
        inst_el = item.select_one(".l-col strong")
        instance = _txt(inst_el)
        court_ = _txt(item.select_one(".instantion-name")) or card.court
        de = item.select_one(".b-reg-date")
        md = re.search(r"\d{2}\.\d{2}\.\d{4}", _txt(de))
        date = md.group(0) if md else ""
        link = item.select_one("h2.b-case-result a[href]")
        href = link["href"] if link and link.has_attr("href") else ""
        if href.startswith("/"):
            href = BASE + href
        result = _txt(link)
        iid = item.get("data-id") or f"i{len(inst_by_id)}"
        rec = {"id": iid, "instance": instance, "court": court_, "date": date, "result": result, "url": href,
               "next": ""}
        nxt = item.select_one(".b-instanceAdditional")
        if nxt:
            rec["next"] = re.sub(r"^\s*Следующее заседание:\s*", "", _txt(nxt))
        inst_by_id[iid] = rec
        card.instances.append(rec)
        if href or result:
            kind = _act_type_from_url(href)
            name = f"{kind}: {result}" if (result and kind != "Судебный акт") else (result or kind)
            ext = _doc_id(href) or (date + "|" + result)[:60]
            rec["act"] = ArbAct(ext_id=ext, name=name, date=date, url=href, instance=instance)
            card.acts.append(rec["act"])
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
    known_acts = {a.ext_id for a in card.acts}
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
        key = (iid, date, kind, text, who, hd, ht)
        if key in seen_ev or not (date or text):
            continue
        seen_ev.add(key)
        rec = inst_by_id.get(iid)
        ev = ArbEvent(date=date, kind=kind, text=text, who=who, instance=(rec or {}).get("label", ""),
                      instance_id=iid, hearing_date=hd, hearing_time=ht, hearing_place=hp, url=href, ext_id=doc or "",
                      publish_at=pub_m.group(0) if pub_m else "", judges=roll[:200])
        card.events.append(ev)
        if href and (doc or _doc_id(href)) and (doc or _doc_id(href)) not in known_acts:
            ext = doc or _doc_id(href)
            known_acts.add(ext)
            kind_ = kind or _act_type_from_url(href)
            card.acts.append(ArbAct(ext_id=ext, name=f"{kind_}: {text}" if text else kind_, date=date, url=href,
                                    instance=ev.instance))

    # «Электронное дело»: все опубликованные акты со ссылками на PDF; судья по каждому акту
    for li in soup.select(".b-case-chrono-ed-item"):
        a = li.select_one("a.b-case-chrono-ed-item-link[href]")
        if a is None:
            continue
        href = a["href"]
        if href.startswith("/"):
            href = BASE + href
        ext = _doc_id(href)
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
# Основной путь - перехват ответа Fetch (план 0.69.0, п. 1; ниже, после _fetch_pdf_to): вкладка сама
# открывает адрес файла, для КАД это обычный запрос браузера и страницу проверки браузера сайт обрабатывает
# в нём сам, а программа читает тело ответа протоколом. Порционный fetch во вкладке остаётся запасным путём
# для исполнителя без домена Fetch.
ACT_CHUNK = 1024 * 1024            # порция передачи из вкладки, байт (base64 - около 1,4 МБ на одно обращение)
ACT_MAX = 512 * 1024 * 1024        # больше - не акт; защита от бесконечной передачи

FETCH_KEEP_JS = r"""(async (u, k) => {
  try {
    const r = await fetch(u, {credentials: 'include'});
    if (!r.ok) return {error: r.status};
    const b = new Uint8Array(await r.arrayBuffer());
    (window.__cmActs = window.__cmActs || {})[k] = b;
    const h = b.subarray(0, 256); let s = '';
    for (let i = 0; i < h.length; i++) s += String.fromCharCode(h[i]);
    return {size: b.length, type: r.headers.get('content-type') || '', head: btoa(s)};
  } catch (e) { return {error: String(e)}; }
})"""
CHUNK_JS = r"""((k, o, n) => {
  const b = (window.__cmActs || {})[k]; if (!b) return null;
  const c = b.subarray(o, o + n); let s = '';
  for (let i = 0; i < c.length; i += 32768) s += String.fromCharCode.apply(null, c.subarray(i, i + 32768));
  return btoa(s);
})"""
DROP_JS = "((k) => { if (window.__cmActs) delete window.__cmActs[k]; return true; })"


def act_destination(folder, act):
    """Стабильное имя PDF: идентификатор документа не позволяет разным актам перезаписать друг друга."""
    import hashlib
    from pathlib import Path
    from urllib.parse import urlsplit
    from .monitor import safe_name
    identity = f"{act.ext_id}|{urlsplit(act.url or '').path}"
    suffix = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
    stem = safe_name(f"{act.date or 'КАД'} {act.name}")[:98].rstrip(" .")
    return Path(folder) / f"{stem} [{suffix}].pdf"


def _cached_act_or_free(dest):
    """Повтор после сбоя записи реестра: используем готовый PDF того же акта.

    Не перезаписываем существующий файл с неподходящим содержимым: выбираем свободное имя.
    Не удаляем файлы пользователя. Ошибка доступа к существующему файлу остаётся ошибкой диска.
    """
    from pathlib import Path
    dest = Path(dest)
    for i in range(1, 100):
        candidate = dest if i == 1 else dest.with_name(f"{dest.stem} ({i}){dest.suffix}")
        if candidate.is_symlink():
            continue  # не читаем и не заменяем ссылку, выбранную пользователем
        if not candidate.exists():
            return None, candidate
        if candidate.is_file():
            with candidate.open("rb") as f:
                if f.read(5) != b"%PDF-":
                    continue
                size = f.seek(0, 2)
                f.seek(max(0, size - 65536))
                if b"%%EOF" in f.read():
                    return candidate, candidate
    raise OSError("Не найдено свободное имя судебного акта")


def download_act(session, act: "ArbAct", folder, port=None):
    """Скачивает PDF акта в папку (во «_ВХОДЯЩИЕ») через окно браузера программы. Основной путь - перехват
    ответа Fetch: вкладка сама открывает адрес файла (для КАД - обычный запрос браузера), тело ответа
    читается протоколом; исполнитель без домена Fetch - прежний fetch с credentials внутри вкладки
    порциями. Файл появляется под своим именем только целиком (временный .part + os.replace). Ошибка записи
    на диск - OSError, как прежде. Возвращает путь сохранённого файла (если целевой файл занят другой
    программой - «<имя> (2)», см. mosgorsud._replace).

    TODO(сверка на живом сайте): ссылки на PDF в КАД отдаются только с валидной сессией браузера -
    проверить, что загрузка через окно браузера работает на живых документах."""
    from pathlib import Path
    from .monitor import mark_downloaded
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    cached, dest = _cached_act_or_free(act_destination(folder, act))
    if cached is not None:
        return cached
    path = None
    why = "нужно окно браузера программы"
    if port:
        from .cdp import Chrome
        from .gas import profile_dir
        ch = Chrome(profile_dir(), port)
        if ch.running():
            with ch.background_tab(BASE + "/") as tab:
                # fetch с куки КАД - только со страницы КАД (не с about:blank новой вкладки, пока адрес не открылся)
                tab.wait(_ready_on(BASE), 20)
                intercept = True                 # домен Fetch исполнителя есть - файл перехватом ответа
                for u in pdf_candidates(act.url):
                    path, why2, intercept = _pdf_try(tab, u, dest, intercept)
                    if path:
                        break
                    why = why2 or why
                    if why2 == "html" and u == act.url:      # страница-просмотрщик: ссылка на сам PDF в ней
                        page = _fetch_text(tab, u)
                        for inner in _pdf_links_in_html(page):
                            path, why2, intercept = _pdf_try(tab, inner, dest, intercept)
                            if path:
                                break
                        if path:
                            break
    if path is None:
        if why == "html":
            why = "КАД вернул страницу вместо PDF - возможно, нужна проверка браузера в окне программы"
        raise KadError(f"не удалось скачать акт «{act.name}» ({why})")
    mark_downloaded(path, act.url)
    return path


def pdf_candidates(url):
    """Адреса PDF акта. Ссылка карточки /Kad/PdfDocument/<дело>/<документ>/<файл>.pdf открывает в браузере
    страницу просмотра; сам файл отдаётся по /Document/Pdf/<дело>/<документ>/<файл>.pdf?isAddStamp=True."""
    out = [url]
    m = re.search(r"/Kad/PdfDocument/([0-9a-f-]+)/([0-9a-f-]+)/([^?#]+)", url or "", re.I)
    if m:
        out.append(f"{BASE}/Document/Pdf/{m.group(1)}/{m.group(2)}/{m.group(3)}?isAddStamp=True")
    return out


def _pdf_links_in_html(html):
    links = re.findall(r"""(?:src|href|data)=["']([^"']*(?:/Document/Pdf/|\.pdf)[^"']*)""", html or "", re.I)
    return [BASE + h if h.startswith("/") else h for h in links]


def _fetch_text(tab, url):
    import json
    js = ("(async () => { try { const r = await fetch(%s, {credentials: 'include'}); return await r.text(); }"
          " catch (e) { return ''; } })()") % json.dumps(url)
    return tab.eval(js, timeout=60) or ""


def _ready_on(base):
    import json
    return f"location.origin === {json.dumps(base.rstrip('/'))} && document.readyState === 'complete'"


def _not_pdf(head, ctype):
    return "html" if head[:200].lstrip().lower().startswith((b"<!doctype", b"<html")) or "html" in (ctype or "") \
        else "не PDF"


def _fetch_pdf_to(tab, url, dest):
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
            return None, f"ответ сайта: {res['error']}"
        head = base64.b64decode(res.get("head") or "")
        if head[:5] != b"%PDF-":
            return None, _not_pdf(head, res.get("type", ""))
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
                    chunk = base64.b64decode(b64)
                    del b64
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    del chunk
            if done != size:
                MG._unlink(tmp)
                return None, f"файл получен из окна браузера не полностью: {done} из {size} байт"
            return MG.replace_file(tmp, dest), ""
        except BaseException:
            MG._unlink(tmp)
            raise
    finally:
        if res.get("size") is not None:
            try:
                tab.eval(f"{DROP_JS}({json.dumps(k)})", timeout=20)
            except Exception:  # noqa - вкладка закрывается после скачивания, память вкладки освободится
                pass


# ---------------------------------------------------------------- перехват ответа Fetch (план 0.69.0, п. 1)
INTERCEPT_TOTAL_S = 120          # всё ожидание файла, включая повторный запрос после страницы проверки КАД
INTERCEPT_PROBE_S = 30           # до первого перехваченного ответа; нет - домен Fetch у исполнителя не работает
INTERCEPT_EVENTS_MAX = 50        # предел перехваченных ответов за одно скачивание (защита от зацикливания)
INTERCEPT_NAV_S = 3              # ответ Page.navigate при перехваченном запросе не приходит: короткое ожидание
INTERCEPT_PATTERNS = ("*kad.arbitr.ru/Document/Pdf/*", "*kad.arbitr.ru/Kad/PdfDocument/*")


def _pdf_try(tab, url, dest, intercept):
    """(путь, причина, intercept): один адрес - перехватом ответа Fetch; исполнитель без домена Fetch
    ("unsupported" - один раз за серию скачивания) - прежним fetch внутри вкладки, флаг снимается."""
    if intercept:
        path, why = _fetch_pdf_intercept(tab, url, dest)
        if why != "unsupported":
            return path, why, True
    path, why = _fetch_pdf_to(tab, url, dest)
    return path, why, False


def _fetch_pdf_intercept(tab, url, dest):
    """(путь, причина): PDF ответа на открытие url самой вкладкой (домен Fetch протокола браузера).

    Адрес файла вкладка открывает как обычную страницу: для КАД это штатный запрос браузера и страницу
    проверки браузера сайт обрабатывает в нём сам (её ответ продолжается, повторный ответ читается снова);
    человека фоновое скачивание не ждёт - при повторяющейся странице ответ "html", как у _fetch_pdf_to.
    Тело читается целиком (Fetch.getResponseBody отдаёт его одним сообщением): для актов в пределах ACT_MAX
    это приемлемо, а потоковой передачи протокол здесь не даёт. Полученный файл браузер повторно не
    загружает (failRequest после чтения). "unsupported" - домен Fetch недоступен: прежний fetch во вкладке.
    Ошибки диска - OSError, как прежде."""
    import base64
    import time
    from . import mosgorsud as MG
    from .cdp import CdpError
    patterns = [{"urlPattern": p, "requestStage": "Response"} for p in INTERCEPT_PATTERNS]
    try:
        tab.call("Fetch.enable", patterns=patterns, timeout=20)
    except CdpError:
        return None, "unsupported"
    body, why, seen = None, "файл не получен", False
    try:
        tab.call("Page.enable", timeout=20)
        try:
            # приостановленный доменом Fetch основной ответ навигации не даёт Page.navigate вернуться
            # до continue/fail: его ответ здесь не нужен (запоздалый ответ старый id никто не ждёт -
            # протокол его игнорирует), а пришедшие за это время события уже в tab.events и обрабатываются
            # ниже; обрыв связи проявится на ожидании событий (probe) и в запасном пути
            tab.call("Page.navigate", url=url, timeout=INTERCEPT_NAV_S)
        except CdpError:
            pass
        end = time.time() + INTERCEPT_TOTAL_S
        probe = time.time() + INTERCEPT_PROBE_S
        for _ in range(INTERCEPT_EVENTS_MAX):
            left = end - time.time()
            if left <= 0:
                break
            wait = left if seen else max(1.0, min(left, probe - time.time()))
            ev = tab.wait_for(lambda e: e.get("method") == "Fetch.requestPaused", timeout=max(1.0, wait))
            if ev is None:
                if not seen:                 # ни одного перехваченного ответа: домен Fetch не работает
                    return None, "unsupported"
                break
            seen = True
            params = ev.get("params") or {}
            rid = params.get("requestId")
            if not rid:
                continue
            status = int(params.get("responseStatusCode") or 0)
            if 300 <= status < 400:                      # перенаправление браузер проходит сам
                _continue_request(tab, rid)
                continue
            headers = {str(h.get("name", "")).lower(): str(h.get("value", ""))
                       for h in params.get("responseHeaders") or []}
            length = int(headers.get("content-length") or 0)
            if length > ACT_MAX:
                _fail_request(tab, rid)
                return None, f"неверный размер файла: {length}"
            try:
                res = tab.call("Fetch.getResponseBody", requestId=rid, timeout=90)
            except CdpError as ex:                       # тело ушло браузеру: ждём следующий ответ
                _continue_request(tab, rid)
                why = f"тело ответа не прочитано: {ex}"
                continue
            raw = res.get("body") or ""
            data = base64.b64decode(raw) if res.get("base64Encoded", True) else raw.encode("utf-8", "replace")
            del raw
            if data[:5] == b"%PDF-" and len(data) <= ACT_MAX:
                _fail_request(tab, rid)                  # файл у программы: повтор браузером не нужен
                body = data
                break
            del data
            _continue_request(tab, rid)                  # страница проверки браузера: сайт обработает её сам
            why = "html"
    finally:
        try:
            tab.call("Fetch.disable", timeout=10)
        except CdpError:
            pass
    if body is None:
        return None, why
    f, tmp = MG.tmp_beside(dest)                # OSError (диск) - вызывающему коду, как прежде
    try:
        with f:
            f.write(body)
        return MG.replace_file(tmp, dest), ""
    except BaseException:
        MG._unlink(tmp)
        raise


def _continue_request(tab, rid):
    try:
        tab.call("Fetch.continueRequest", requestId=rid, timeout=20)
    except CdpError:                             # вкладка закрывается - ожидание всё равно прерывается
        pass


def _fail_request(tab, rid):
    try:
        tab.call("Fetch.failRequest", requestId=rid, errorReason="Aborted", timeout=20)
    except CdpError:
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
