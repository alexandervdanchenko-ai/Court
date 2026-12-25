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
  let settled = false;
  let last = -1;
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


def is_kad_url(url: str) -> bool:
    return "kad.arbitr.ru" in (url or "").lower()


def is_card_url(url: str) -> bool:
    return bool(re.search(r"kad\.arbitr\.ru/Card/[0-9a-f-]{8,}", url or "", re.I))


def card_id_from_url(url: str) -> str:
    m = re.search(r"kad\.arbitr\.ru/Card/([0-9a-f-]{8,})", url or "", re.I)
    return m.group(1) if m else ""


def _verified_card_id(url):
    from urllib.parse import urlsplit
    try:
        p = urlsplit(url or "")
        if p.scheme not in ("http", "https") or p.netloc.lower() != "kad.arbitr.ru" or p.fragment:
            return ""
        found = re.fullmatch(r"/Card/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/?",p.path,re.I)
        return found.group(1).lower() if found else ""
    except (ValueError,TypeError):
        return ""


def _check_tab_identity(tab, requested):
    actual=tab.eval("location.href",timeout=10)
    if not isinstance(actual,str) or not actual.startswith("https://") or not _verified_card_id(requested) or _verified_card_id(actual)!=_verified_card_id(requested):
        raise KadError("Браузер открыл другой адрес карточки КАД.")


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
    questions: list = field(default_factory=list)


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
    ext_id: str = ""      # прежний ключ документа/строки; не официальный ID события
    source_instance_id: str = ""  # actual unique proceeding header data-id
    source_court: str = ""        # explicitly published proceeding court, no fallback
    source_row_data_id: str = ""  # literal DOM data-id, never asserted to be an event ID
    source_document_id: str = ""  # verified public PDF link belonging to this card
    source_event_id: str = ""     # no confirmed event identity in ordinary markup yet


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
    partial: bool = True                           # no complete marker, no full verification
    numbers: list = field(default_factory=list)
    category: str = ""
    stage: str = ""
    entry_date: str = ""
    age: str = ""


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
    from .cdp import Chrome, hold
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
            _check_tab_identity(tab, url)
            result = _with_chrono(tab, html)
            _check_tab_identity(tab, url)
            return result
        captcha = tab.eval(CAPTCHA_JS)
    if not captcha:
        raise KadError("КАД не подтвердил готовность карточки; повторите проверку позже.")
    # проверку браузера/капчу проходит только человек; пока она идёт, браузер не закрывается по простою
    with hold(ch.key, "проверка браузера КАД"), ch.tab(url, url) as t:
        t.call("Page.bringToFront")
        if t.wait(f"({READY_JS}) && !({CAPTCHA_JS})", visible_wait) and not t.eval(CAPTCHA_JS):
            _check_tab_identity(t,url)
            result = _with_chrono(t, t.eval("document.documentElement.outerHTML", timeout=30) or "")
            _check_tab_identity(t,url)
            return result
    raise KadError("kad.arbitr.ru запросил проверку браузера - пройдите её в окне браузера программы и повторите")


def _with_chrono(tab, html):
    """Дописывает к странице записи хронологии всех производств и всех страниц (EXPAND_JS)."""
    try:
        extra = tab.eval(EXPAND_JS, timeout=150) or ""
    except Exception:  # noqa - без раскрытия остаются заголовки производств, проверка не прерывается
        extra = ""
    # Empty/malformed expansion is not proof of no events. Require the
    # explicit completion marker and at least one actual chronology row.
    if not isinstance(extra,str) or "<!-- cm-kad-chrono-complete -->" not in extra or "b-chrono-item" not in extra:
        extra = "<!-- cm-kad-chrono-partial -->" + (extra if isinstance(extra,str) else "")
    block = '<div id="cm-chrono-all" style="display:none">' + extra + "</div>"
    return html.replace("</body>", block + "</body>") if "</body>" in html else html + block


def fetch(session, url, port=None):
    """HTML страницы КАД. Требует окна браузера программы (прямые запросы сайт блокирует)."""
    if not _verified_card_id(url):
        raise KadError("Недопустимый адрес карточки КАД.")
    if not port:
        raise KadError("Для картотеки КАД нужно окно браузера программы (прямые запросы kad.arbitr.ru блокирует). "
                       "Откройте окно браузера программы и повторите.")
    # Fetch only canonical HTTPS card; never forward a query or credentials.
    html = _browser_html(port, card_url(_verified_card_id(url)))
    if not html:
        raise KadError("Не удалось прочитать страницу kad.arbitr.ru через окно браузера.")
    return html


def fetch_card(session, url, port=None) -> ArbCard:
    from bs4 import BeautifulSoup
    html=fetch(session,url,port)
    soup=BeautifulSoup(html or "", "html.parser")
    if not soup.select_one(".b-case-header .js-case-header-case_num"):
        raise KadError("КАД не подтвердил шапку карточки дела.")
    card=parse_card(html,url)
    if not court_code(card.number):raise KadError("КАД не подтвердил номер дела.")
    return card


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


def _source_id(value):
    """Conservative explicit source token; never derive identity from a label."""
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", value) else ""


def source_document_id(href, card_id):
    """Public document identity, not event or incoming-statement identity.

    Use the same origin/route parser as the P0 PDF guard, and retain the
    stricter witnessed UUID shape for typed ordinary-card provenance.
    """
    uuid = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
    if not isinstance(card_id, str) or not re.fullmatch(uuid, card_id, re.I):
        return ""
    identity = _act_identity(href)
    return (identity[1] if identity and identity[0] == card_id.lower()
            and re.fullmatch(uuid, identity[1], re.I) else "")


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


def hearing_time(value):
    """Валидное время HH:MM; неизвестное или некорректное время не подменяем полуночью."""
    if not isinstance(value, str):
        return ""
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", value.strip())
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
    card = ArbCard(url=url, card_id=card_id_from_url(url), partial=("<!-- cm-kad-chrono-complete -->" not in (html or "") or "<!-- cm-kad-chrono-partial -->" in (html or "")))

    header = soup.select_one(".b-case-header")
    htext = header.get_text(" ", strip=True) if header else ""
    # В карточке может быть несколько номеров (например, номер апелляции 09АП-.../ГГГГ и номер дела
    # первой инстанции А40-.../ГГГГ). Берём именно арбитражный номер дела (А..-../....).
    cands = [e.get_text(strip=True) for e in soup.select(".js-case-header-case_num")]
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
    if not soup.select_one("#cm-chrono-all .b-chrono-item"):
        card.partial = True
    card.court = court_name(card.number)
    card.is_bankruptcy = looks_bankruptcy(card.number, htext)
    from . import kad_metadata
    kad_metadata.parse_header(card, header)

    # стороны (роль, наименование, ИНН); имя берём из ссылки участника, адрес/«Данные скрыты» отбрасываем
    roles = dict(_PARTY_ROLES)
    if card.is_bankruptcy:
        roles.update({"plaintiffs": "Кредитор (заявитель)", "defendants": "Должник"})
    from . import arb_participants
    card.parties = arb_participants.parse(soup, roles)

    # производства (заголовки хронологии); заголовок вкладки «Онлайн-заседания» (--vks) - не производство
    inst_by_id = {}
    source_card_id = _verified_card_id(url)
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
        canonical = _card_doc_id(href, source_card_id)
        if href and not canonical:
            href = ""  # foreign/invalid PDF is not linked to this card
        source_id = _source_id(item.get("data-id"))
        iid = item.get("data-id") or f"i{len(inst_by_id)}"
        rec = {"id": iid, "source_id": source_id, "source_court": source_court,
               "instance": instance, "court": court_, "date": date, "result": result, "url": href,
               "next": ""}
        nxt = item.select_one(".b-instanceAdditional")
        if nxt:
            rec["next"] = re.sub(r"^\s*Следующее заседание:\s*", "", _txt(nxt))
        inst_by_id[iid] = rec
        card.instances.append(rec)
        if canonical and canonical not in known_acts:
            kind = _act_type_from_url(href)
            name = f"{kind}: {result}" if (result and kind != "Судебный акт") else (result or kind)
            rec["act"] = ArbAct(ext_id=canonical, name=name, date=date, url=href, instance=instance)
            card.acts.append(rec["act"])
            known_acts.add(canonical)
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

    # Explicit proceeding source identity may be used only when unambiguous.
    # A generated display iN is not an official ID. Duplicate header IDs
    # cannot prove which court an event belongs to.
    source_groups = {}
    display_counts = {}
    for rec in card.instances:
        display_counts[rec["id"]] = display_counts.get(rec["id"], 0) + 1
        if rec["source_id"]:
            source_groups.setdefault(rec["source_id"], []).append(rec)
    source_instances = {key: values[0] for key, values in source_groups.items()
                        if len(values) == 1 and display_counts.get(key) == 1}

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
        row_data_id = _source_id(it.get("data-id"))
        doc = it.get("data-id") or _doc_id(href)  # legacy chronology key remains local
        canonical = _card_doc_id(href, source_card_id)
        if href and not canonical:
            href = ""
        key = (iid, date, kind, text, who, hd, ht, hp, doc, href)
        if key in seen_ev or not (date or text):
            continue
        seen_ev.add(key)
        rec = inst_by_id.get(iid)
        source_rec = source_instances.get(_source_id(iid))
        # Do not let a colliding display fallback masquerade as a source ID.
        if source_rec is not rec:
            source_rec = None
        ev = ArbEvent(date=date, kind=kind, text=text, who=who, instance=(rec or {}).get("label", ""),
                      instance_id=iid, hearing_date=hd, hearing_time=ht, hearing_place=hp, url=href, ext_id=doc or "",
                      source_instance_id=(source_rec or {}).get("source_id", ""),
                      source_court=(source_rec or {}).get("source_court", ""),
                      source_row_data_id=row_data_id,
                      source_document_id=source_document_id(href, source_card_id))
        card.events.append(ev)
        if canonical and canonical not in known_acts:
            known_acts.add(canonical)
            kind_ = kind or _act_type_from_url(href)
            card.acts.append(ArbAct(ext_id=canonical, name=f"{kind_}: {text}" if text else kind_, date=date, url=href,
                                    instance=ev.instance))

    # «Электронное дело»: все опубликованные акты со ссылками на PDF
    for li in soup.select(".b-case-chrono-ed-item"):
        a = li.select_one("a.b-case-chrono-ed-item-link[href]")
        if a is None:
            continue
        href = a["href"]
        if href.startswith("/"):
            href = BASE + href
        ext = _card_doc_id(href, source_card_id)
        if not ext or ext in known_acts:
            continue
        known_acts.add(ext)
        date = _txt(li.select_one(".b-case-chrono-ed-item-date"))
        court_ = _txt(li.select_one(".b-case-chrono-ed-item-declarers b")).rstrip(",")
        card.acts.append(ArbAct(ext_id=ext, name=f"{_act_type_from_url(href)}: {_txt(a)}", date=date, url=href,
                                instance=court_))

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
    kad_metadata.attach_hearing_questions(card, hearing_time)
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
    const expected = new URL(u);
    if (location.origin !== expected.origin) return {error:'origin'};
    const r = await fetch(u, {credentials: 'same-origin', redirect: 'error'});
    if (r.redirected || !r.url || new URL(r.url).origin !== expected.origin ||
        new URL(r.url).pathname !== expected.pathname) return {error:'identity'};
    if (!r.ok) return {error: r.status};
    const limit=512*1024*1024;
    const length=r.headers.get('content-length');
    const declared=length===null ? null : Number(length);
    if (declared!==null && (!Number.isSafeInteger(declared) || declared<0 || declared>limit)) return {error:'size'};
    const rd=r.body.getReader(); const chunks=[]; let total=0;
    while(true){const x=await rd.read();if(x.done)break; total+=x.value.length;
      if(total>limit){await rd.cancel();return {error:'size'};}chunks.push(x.value);}
    const encoding=r.headers.get('content-encoding');
    if(declared!==null && (!encoding || encoding==='identity') && total!==declared) return {error:'incomplete'};
    const b=new Uint8Array(total);let offset=0;
    for(const c of chunks){b.set(c,offset);offset+=c.length;}
    chunks.length=0;
    (window.__cmActs = window.__cmActs || {})[k] = b;
    const h = b.subarray(0, 256); let s = '';
    for (let i = 0; i < h.length; i++) s += String.fromCharCode(h[i]);
    const ct=r.headers.get('content-type')||'';
    const html = b.length<=2000000 && (ct.includes('html') || s.trimStart().toLowerCase().startsWith('<!doctype') || s.trimStart().toLowerCase().startsWith('<html'))
                 ? new TextDecoder().decode(b) : '';
    return {size: b.length, type: ct, head: btoa(s), viewer: html, url: r.url, redirected: r.redirected};
  } catch (e) { return {error:'fetch'}; }
})"""
CHUNK_JS = r"""((k, o, n) => {
  const b = (window.__cmActs || {})[k]; if (!b) return null;
  const c = b.subarray(o, o + n); let s = '';
  for (let i = 0; i < c.length; i += 32768) s += String.fromCharCode.apply(null, c.subarray(i, i + 32768));
  return btoa(s);
})"""
DROP_JS = "((k) => { if (window.__cmActs) delete window.__cmActs[k]; return true; })"


def _id_key(value):
    return value.lower() if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F-]+", value) else value


def _act_identity(url):
    """Fixed KAD origin and separate same-document path identifiers.

    BASE is a module constant in production; existing local browser fixtures
    may replace it with their isolated loopback origin. No runtime override.
    Query/fragment do not change document identity and are never file paths.
    """
    from urllib.parse import unquote, urlsplit
    if not isinstance(url, str) or not url or "\\" in url or any(
            ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url):
        return None
    try:
        p, base = urlsplit(url), urlsplit(BASE)
        if ((p.scheme, p.hostname, p.port) != (base.scheme, base.hostname, base.port)
                or p.username is not None or p.password is not None):
            return None
        m = re.fullmatch(r"/(?:Kad/PdfDocument|Document/Pdf)/([A-Za-z0-9_-]{1,128})/"
                         r"([A-Za-z0-9_-]{1,128})/([^/\\]+)", p.path, re.I)
        if not m:
            return None
        filename = unquote(m.group(3), errors="strict")
        if (not filename.lower().endswith(".pdf") or "/" in filename or "\\" in filename or
                any(ord(ch) < 32 or ord(ch) == 127 for ch in filename)):
            return None
        return tuple(_id_key(value) for value in m.groups()[:2])
    except (ValueError, TypeError):
        return None


def _card_doc_id(href, card_id):
    """Only a public document belonging to the expected verified card."""
    identity = _act_identity(href)
    return identity[1] if identity and card_id and identity[0] == _id_key(card_id) else ""


def act_destination(folder, act):
    """Stable previous personal filename: same KAD case/document, any safe official PDF route."""
    import hashlib
    from pathlib import Path
    from .monitor import safe_name
    ids = _act_identity(act.url)
    if not ids:
        raise KadError("не распознан публичный адрес судебного акта КАД")
    identity = f"kad-doc-v1|{ids[0]}|{ids[1]}"
    suffix = hashlib.sha256(identity.encode("ascii")).hexdigest()[:24]
    stem = safe_name(f"{act.date or 'КАД'} {act.name or 'Судебный акт'}")
    stem = re.sub(r"[\x00-\x1f\x7f]", "-", stem)[:90].rstrip(" .") or "КАД"
    return Path(folder) / f"{stem} [{suffix}].pdf"


def _complete_act_pdf(path):
    """Небольшая проверка рамки PDF, не подмена полноценной проверки содержимого."""
    from pathlib import Path
    with Path(path).open("rb") as f:
        if f.read(5) != b"%PDF-":
            return False
        size = f.seek(0, 2)
        if size <= 5 or size > ACT_MAX:
            return False
        f.seek(max(0, size - 65536))
        # Полный заявленный размер недостаточен: оборванный ответ может
        # содержать заголовок, но не завершать последнюю редакцию PDF.
        return f.read().rstrip(bytes((0, 9, 10, 12, 13, 32))).endswith(b"%%EOF")


def _cached_act_or_free(dest, identity=None):
    """Reuse only an exact verified receipt; preserve all other files."""
    from pathlib import Path
    from .kad_receipts import verified, receipt_path
    dest = Path(dest)
    free = None
    # Look through every bounded suffix even if an earlier name became free.
    for i in range(1, 100):
        candidate = dest if i == 1 else dest.with_name(f"{dest.stem} ({i}){dest.suffix}")
        receipt = receipt_path(candidate)
        if candidate.is_symlink() or receipt.is_symlink():
            continue
        if not candidate.exists() and not receipt.exists():
            if free is None:
                free = candidate
            continue
        if identity and verified(candidate, identity, max_size=ACT_MAX):
            return candidate, candidate
    if free is not None:
        return None, free
    raise OSError("Не найдено свободное имя судебного акта")


def _publish_new_pdf(tmp, dest):
    """Publish a verified transfer without overwriting an existing file."""
    import os
    from . import mosgorsud as MG
    from .kad_receipts import receipt_path
    MG._set_attrs(tmp, MG._FILE_ATTRIBUTE_NORMAL)
    for i in range(1, 100):
        target = dest if i == 1 else dest.with_name(f"{dest.stem} ({i}){dest.suffix}")
        receipt = receipt_path(target)
        if target.exists() or target.is_symlink() or receipt.exists() or receipt.is_symlink():
            continue
        try:
            if os.name == "nt":
                # Windows rename refuses an already existing target.
                os.rename(tmp, target)
            else:
                os.link(tmp, target)
                tmp.unlink()
            return target
        except (FileExistsError, PermissionError):
            continue
    raise OSError("Не найдено свободное имя судебного акта")


def download_act(session, act: "ArbAct", folder, port=None):
    """Same-origin, same-document PDF transfer through the program browser.

    The caller must additionally bind the link to the monitored case. Never
    infer a direct URL after access denial; only use a verified viewer link.
    """
    from pathlib import Path
    from .monitor import mark_downloaded
    identity = _act_identity(act.url)
    if not identity or identity[1] != _id_key(act.ext_id):
        raise KadError("Ссылка не соответствует судебному акту КАД.")
    folder = Path(folder)
    dest = act_destination(folder, act)
    folder.mkdir(parents=True, exist_ok=True)
    cached, dest = _cached_act_or_free(dest, identity)
    if cached is not None:
        return cached
    path = None
    why = "нужно окно браузера программы"
    if port:
        from .cdp import Chrome
        from .gas import profile_dir
        try:
            ch = Chrome(profile_dir(), port)
            if ch.running():
                with ch.background_tab(BASE + "/") as tab:
                    if not tab.wait(_ready_on(BASE), 20):
                        raise KadError("Не открылась страница КАД.")
                    viewer = {}
                    path, why = _fetch_pdf_to(tab, act.url, dest, viewer)
                    if path is None and why == "html":
                        for inner in _pdf_links_in_html(viewer.get("html"), act.url):
                            path, why = _fetch_pdf_to(tab, inner, dest)
                            if path or why != "не PDF":
                                break
        except (OSError, KadError):
            raise
        except Exception:
            raise KadError("Не удалось прочитать ответ окна браузера КАД.") from None
    if path is None:
        if why == "html":
            why = "КАД вернул страницу вместо PDF; пройдите проверку браузера самостоятельно."
        raise KadError(f"не удалось скачать акт «{act.name}» ({why})")
    from .kad_receipts import verified
    if not verified(path, identity, max_size=ACT_MAX):
        raise OSError("Не подтверждены контрольные данные сохранённого акта КАД")
    mark_downloaded(path, act.url)
    return path


def pdf_candidates(url):
    """Only the supplied, verified official URL; no inferred access route."""
    return [url] if _act_identity(url) else []


def _pdf_links_in_html(html, original=None):
    """At most two observed same-case/same-document viewer links."""
    if not isinstance(html, str) or not html or len(html) > 2_000_000:
        return []
    if re.search(r"pravocaptcha|captcha|проверка браузера|введите символы", html, re.I):
        return []
    identity = _act_identity(original)
    if not identity:
        return []
    links = re.findall(r"""(?:src|href|data)=["']([^"']*(?:/Document/Pdf/|\.pdf)[^"']*)["']""", html, re.I)
    out = []
    for h in links:
        h = h.replace("&amp;", "&")
        url = BASE + h if h.startswith("/") and not h.startswith("//") else h
        if _act_identity(url) == identity and url != original and url not in out:
            out.append(url)
            if len(out) >= 2:
                break
    return out


def _ready_on(base):
    import json
    return f"location.origin === {json.dumps(base.rstrip('/'))} && document.readyState === 'complete'"


def _not_pdf(head, ctype):
    return "html" if head[:200].lstrip().lower().startswith((b"<!doctype", b"<html")) or "html" in (ctype or "") \
        else "не PDF"


def _fetch_pdf_to(tab, url, dest, viewer=None):
    """Bounded same-document transfer; never write bytes before origin proof."""
    import base64
    import binascii
    import json
    import secrets
    import hashlib
    from . import mosgorsud as MG
    from .kad_receipts import write_verified
    identity = _act_identity(url)
    if not identity:
        return None, "недопустимый адрес акта КАД"
    k = secrets.token_hex(8)
    res = tab.eval(f"{FETCH_KEEP_JS}({json.dumps(url)}, {json.dumps(k)})", timeout=120) or {}
    if not isinstance(res, dict):
        return None, "не удалось получить ответ сайта"
    try:
        if res.get("error"):
            error = res["error"]
            if type(error) is int:
                return None, f"ответ сайта: {error}"
            if error == "incomplete":
                return None, "файл получен из окна браузера не полностью"
            return None, "не удалось получить безопасный ответ сайта"
        if res.get("redirected") is not False or _act_identity(res.get("url")) != identity:
            return None, "ответ сайта не соответствует судебному акту"
        try:
            head = base64.b64decode(res.get("head") or "", validate=True)
        except (ValueError, TypeError, binascii.Error):
            return None, "неверный ответ сайта"
        if head[:5] != b"%PDF-":
            ctype = res.get("type") if isinstance(res.get("type"), str) else ""
            why = _not_pdf(head, ctype)
            if viewer is not None and why == "html" and isinstance(res.get("viewer"), str):
                viewer["html"] = res["viewer"][:2_000_000]
            return None, why
        size = res.get("size")
        if type(size) is not int or size <= 0 or size > ACT_MAX:
            return None, "неверный размер файла"
        f, tmp = MG.tmp_beside(dest)
        done = 0
        digest = hashlib.sha256()
        try:
            with f:
                while done < size:
                    b64 = tab.eval(f"{CHUNK_JS}({json.dumps(k)}, {done}, {ACT_CHUNK})", timeout=60)
                    if not b64:
                        break
                    try:
                        chunk = base64.b64decode(b64, validate=True)
                    except (ValueError, TypeError, binascii.Error):
                        break
                    if len(chunk) != min(ACT_CHUNK, size-done):
                        break
                    f.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
            if done != size:
                MG._unlink(tmp)
                return None, f"файл получен из окна браузера не полностью: {done} из {size} байт"
            if not _complete_act_pdf(tmp):
                MG._unlink(tmp)
                return None, "PDF не завершён или имеет неверную рамку"
            path = _publish_new_pdf(tmp, dest)
            # The digest is computed from transferred bytes, not a local PDF
            # discovered at a predictable filename. Receipt failure preserves
            # the already published file but prevents its association.
            write_verified(path, identity, size, digest.hexdigest(), max_size=ACT_MAX)
            return path, ""
        except BaseException:
            MG._unlink(tmp)
            raise
    finally:
        if res.get("size") is not None:
            try:
                tab.eval(f"{DROP_JS}({json.dumps(k)})", timeout=20)
            except Exception:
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
        known_questions = getattr(h, "questions", [])
        known_act_ids = {q["ext_id"] for q in known_questions if q["has_pdf"] and q["ext_id"]}
        for ext_id, appt, analysis in act_appointments:
            # When the official chronology identifies appointment documents,
            # do not substitute another same-day act from a different instance.
            if known_questions and ext_id not in known_act_ids:
                continue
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
        elif not h.subject:
            h.subject = "предмет не установлен"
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
