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
    instances: list = field(default_factory=list)  # перечень инстанций в одной карточке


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
    ch = Chrome(profile_dir(), port)
    if not port or not ch.running():
        return None
    with ch.background_tab() as tab:
        tab.navigate(url, timeout=timeout)
        ok = tab.wait(READY_JS, 30)
        html = tab.eval("document.documentElement.outerHTML", timeout=30) or ""
        if ok and "kad.arbitr.ru" in (html or "") and not tab.eval(CAPTCHA_JS):
            return html
        captcha = tab.eval(CAPTCHA_JS)
    if not captcha:
        return html
    with ch.tab(url, url) as t:                 # проверку браузера/капчу проходит только человек
        t.call("Page.bringToFront")
        if t.wait(READY_JS, visible_wait):
            return t.eval("document.documentElement.outerHTML", timeout=30) or ""
    raise KadError("kad.arbitr.ru запросил проверку браузера - пройдите её в окне браузера программы и повторите")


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


def parse_card(html: str, url: str) -> ArbCard:
    """Разбор HTML карточки дела КАД (kad.arbitr.ru/Card/<id>). Разметка сверена на сохранённых
    страницах карточек: номер дела - в .js-case-header-case_num; признак банкротства - по тексту
    шапки .b-case-header; стороны - в таблице участников (классы столбцов plaintiffs/defendants/
    third/others; ИНН в КАД часто скрыт - «Данные скрыты»); опубликованные акты - в элементах
    .b-chrono-item-header (инстанция в .l-col strong, дата публикации в .b-reg-date, результат и
    ссылка на PDF в h2.b-case-result a). Даты будущих заседаний сайт в карточке не показывает - они
    берутся из текста определений при их разборе."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html or "", "html.parser")
    card = ArbCard(url=url, card_id=card_id_from_url(url))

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
    card.court = court_name(card.number)
    card.is_bankruptcy = looks_bankruptcy(card.number, htext)

    # стороны (роль, наименование, ИНН); имя берём из ссылки участника, адрес/«Данные скрыты» отбрасываем
    seen = set()
    for role_cls, label in _PARTY_ROLES.items():
        for td in soup.select(f"td.{role_cls}"):
            for a in td.select("li a"):
                name = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
                if name and (label, name) not in seen:
                    seen.add((label, name))
                    card.parties.append((label, name, ""))

    # опубликованные судебные акты (хронология)
    for item in soup.select(".b-chrono-item-header"):
        inst_el = item.select_one(".l-col strong")
        instance = inst_el.get_text(strip=True) if inst_el else ""
        date = ""
        de = item.select_one(".b-reg-date")
        if de:
            md = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", de.get_text(" ", strip=True))
            if md:
                date = md.group(0)
        link = item.select_one("h2.b-case-result a[href]")
        href = link["href"] if link and link.has_attr("href") else ""
        if href.startswith("/"):
            href = BASE + href
        result = link.get_text(" ", strip=True) if link else ""
        kind = _act_type_from_url(href)
        name = f"{kind}: {result}" if (result and kind != "Судебный акт") else (result or kind)
        ext = _doc_id(href) or (date + "|" + result)[:60]
        if href or result:
            card.acts.append(ArbAct(ext_id=ext, name=name, date=date, url=href, instance=instance))

    card.calendar = parse_calendar(soup)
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
def download_act(session, act: "ArbAct", folder, port=None):
    """Скачивает PDF акта в папку (во «_ВХОДЯЩИЕ»). Повторяет приём mosgorsud.download_doc: сначала
    обычный запрос, затем - загрузка через окно браузера программы (fetch с credentials).

    TODO(сверка на живом сайте): ссылки на PDF в КАД отдаются только с валидной сессией браузера -
    проверить, что загрузка через окно браузера работает на живых документах."""
    from pathlib import Path
    from datetime import datetime
    from .monitor import safe_name, mark_downloaded, safe_ext
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    data, ext = None, ".pdf"
    if port:
        import base64
        import json
        from .cdp import Chrome
        from .gas import profile_dir
        ch = Chrome(profile_dir(), port)
        if ch.running():
            js = ("(async () => { const r = await fetch(%s, {credentials: 'include'}); if (!r.ok) return {error: r.status};"
                  " const b = new Uint8Array(await r.arrayBuffer()); let s = '';"
                  " for (let i = 0; i < b.length; i += 32768) s += String.fromCharCode.apply(null, b.subarray(i, i + 32768));"
                  " return {data: btoa(s), type: r.headers.get('content-type') || ''}; })()") % json.dumps(act.url)
            with ch.background_tab(BASE + "/") as tab:
                tab.wait("document.readyState === 'complete'", 20)
                res = tab.eval(js, timeout=120) or {}
            if res.get("data") and "text/html" not in res.get("type", ""):
                data = base64.b64decode(res["data"])
                if "pdf" not in res.get("type", "").lower() and act.url.lower().endswith(tuple(AX.MONTHS)):
                    ext = ".pdf"
    if data is None:
        raise KadError(f"не удалось скачать акт «{act.name}» (нужно окно браузера программы)")
    path = folder / (safe_name(f"{datetime.now():%Y-%m-%d} {act.name} {act.date}") + ext)
    path.write_bytes(data)
    mark_downloaded(path, act.url)
    return path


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
            h.subject = analysis.subject or "предмет не установлен"
            h.subtype = analysis.subtype
        else:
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
