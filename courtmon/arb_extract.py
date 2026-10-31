"""Разбор текста арбитражных судебных актов (картотека КАД, kad.arbitr.ru).

Два уровня разбора:

1. Извлечение назначенной заседанием даты, времени и зала - регулярными выражениями по типовым
   формулировкам определений («назначить судебное заседание на...», «отложить... на...»,
   «объявить перерыв до...»). Это проверяемо на образцах текстов и работает без сети.

2. Определение предмета и типа обособленного спора, заявителя, ответчика и суммы требования -
   функция analyze_act(). По умолчанию - эвристический разбор (ключевые слова, суммы), с точкой
   подключения ИИ-слоя программы (courtmon/ai.py) через параметр cfg: если он задан и эвристика
   не уверена, текст передаётся модели. Интерфейс неизменен независимо от источника ответа.

Длинное тире в тексте не используется - только дефис.
"""
import re
from dataclasses import dataclass, field

MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}
_MONTHS_RE = "|".join(MONTHS)

# «назначить... на», «отложить... на», «перерыв... до», «рассмотрение дела назначить на»
APPOINT_WORDS = {
    "назначено": r"назнач\w+",
    "отложено": r"отлож\w+",
    "перерыв": r"(?:объяв\w+\s+)?перерыв\w*",
}
# дата: «15 января 2026 года», ««15» января 2026 г.», «15.01.2026»
_DATE_TEXT = rf"«?\s*(\d{{1,2}})\s*»?\s+({_MONTHS_RE})\s+(\d{{4}})"
_DATE_NUM = r"(\d{1,2})\.(\d{2})\.(\d{4})"
# зал / помещение; номер зала начинается с цифры, иначе легко спутать с обычным словом («суда»)
_ROOM = r"\d[0-9A-Za-zА-Яа-я/\-]*"


@dataclass
class Appointment:
    """Назначенное актом заседание."""
    date: str = ""        # ДД.ММ.ГГГГ
    time: str = ""        # ЧЧ:ММ
    place: str = ""       # зал / помещение
    kind: str = ""        # назначено / отложено / перерыв

    def __bool__(self):
        return bool(self.date)


def _date_from_text(m) -> str:
    day, mon, year = m.group(1), m.group(2), m.group(3)
    return f"{int(day):02d}.{MONTHS[mon.lower()]:02d}.{year}"


def _find_date(chunk):
    m = re.search(_DATE_TEXT, chunk, re.I)
    if m:
        return _date_from_text(m), m.end()
    m = re.search(_DATE_NUM, chunk)
    if m:
        return f"{int(m.group(1)):02d}.{m.group(2)}.{m.group(3)}", m.end()
    return "", 0


def _find_time(chunk):
    # «10 час. 30 мин.», «10 ч 30»
    m = re.search(r"(\d{1,2})\s*(?:час\w*|ч)\.?\s*(\d{2})\s*(?:мин\w*|м\.?)?", chunk)
    if m:
        return f"{int(m.group(1)):02d}:{m.group(2)}"
    # «10:30», «10-30»
    m = re.search(r"(\d{1,2})\s*[:\-]\s*(\d{2})(?!\d)", chunk)
    if m:
        return f"{int(m.group(1)):02d}:{m.group(2)}"
    # «10 часов» без минут
    m = re.search(r"(\d{1,2})\s*час\w*(?!\W*\d)", chunk)
    if m:
        return f"{int(m.group(1)):02d}:00"
    return ""


def _find_place(chunk):
    m = re.search(rf"зал\w*(?:\s+судебных\s+заседаний)?\s*(?:№|N|#)?\s*({_ROOM})", chunk, re.I)
    if m:
        return f"зал {m.group(1).strip(' .,;')}"
    m = re.search(rf"каб\w*\.?\s*(?:№|N|#)?\s*({_ROOM})", chunk, re.I)
    if m:
        return f"каб. {m.group(1).strip(' .,;')}"
    m = re.search(rf"помещени\w*\s*(?:№|N|#)\s*({_ROOM})", chunk, re.I)
    if m:
        return f"помещение {m.group(1).strip(' .,;')}"
    return ""


def extract_appointments(text: str):
    """Все назначенные заседания из текста акта. Для каждой формулировки («назначить на...»,
    «отложить на...», «перерыв до...») ищем следующую за ней дату, рядом - время и зал."""
    if not text:
        return []
    t = re.sub(r"\s+", " ", text)
    out = []
    seen = set()
    for kind, word in APPOINT_WORDS.items():
        # «на»/«до» после слова-триггера, затем дата; окно до 120 символов - в нём ищем дату
        for m in re.finditer(rf"{word}[^.]*?\b(?:на|до)\b", t, re.I):
            tail = t[m.end():m.end() + 200]
            date, pos = _find_date(tail)
            if not date:
                continue
            # время и зал ищем в окрестности назначенной даты (в пределах формулировки, до 200 символов)
            window = tail
            appt = Appointment(date=date, time=_find_time(window), place=_find_place(window), kind=kind)
            key = (appt.date, appt.time, appt.place, appt.kind)
            if key not in seen:
                seen.add(key)
                out.append(appt)
    return out


def extract_appointment(text: str) -> Appointment:
    """Основное (первое) назначенное заседание из текста акта, либо пустое Appointment."""
    found = extract_appointments(text)
    return found[0] if found else Appointment()


# ---------------------------------------------------------------- тип обособленного спора
# Порядок важен: более частные формулировки проверяются раньше общих.
SUBTYPE_RULES = [
    ("жалоба на АУ", r"жалоб\w+\s+на\s+(?:действи|бездействи|арбитражн\w+\s+управляющ)"),
    ("субсидиарная ответственность", r"субсидиарн\w+\s+ответственност"),
    ("оспаривание сделки", r"(?:признани\w+\s+сделк\w+\s+недействительн|оспаривани\w+\s+сделк|"
                           r"применени\w+\s+последствий\s+недействительност)"),
    ("включение в реестр", r"включени\w+\s+в\s+реестр\s+требований\s+кредиторов|"
                           r"установлени\w+\s+(?:размера\s+)?требовани\w+\s+кредитор"),
    ("отчёт АУ", r"отчет\w*\s+(?:конкурсн\w+|финансов\w+|арбитражн\w+|внешн\w+)\s+управляющ|"
                 r"о\s+продлении\s+(?:срока\s+)?(?:процедуры|конкурсн\w+\s+производств|реализац)|"
                 r"о\s+завершении\s+(?:процедуры|конкурсн\w+\s+производств|реализац)"),
    ("исключение из реестра", r"исключени\w+\s+из\s+реестра\s+требований"),
    ("банкротство", r"о\s+(?:признании\s+)?(?:несостоятельн\w+|банкрот)"),
]


def classify_subtype(text: str) -> str:
    """Тип обособленного спора по ключевым формулировкам, либо пустая строка. Буква ё приводится к е,
    чтобы «отчёт» и «отчет» распознавались одинаково."""
    low = (text or "").lower().replace("ё", "е")
    for name, pat in SUBTYPE_RULES:
        if re.search(pat, low):
            return name
    return ""


# ---------------------------------------------------------------- сумма требования
def extract_amount_kop(text: str):
    """Сумма требования в копейках из формулировок «в размере 1 234 567 руб. 89 коп.»,
    «на сумму 5 000 000 рублей». Возвращает int (копейки) или None."""
    if not text:
        return None
    low = text.lower()
    m = re.search(r"(?:в\s+размере|на\s+сумму|сумм\w+\s+требовани\w+[^0-9]{0,40}?)\s*"
                  r"([\d\s.,]+?)\s*(?:руб|р\.)", low)
    if not m:
        m = re.search(r"([\d][\d\s]{3,})\s*(?:руб|р\.)", low)
    if not m:
        return None
    raw = m.group(1)
    rub = re.sub(r"[\s]", "", raw)
    kop = "0"
    km = re.search(r"руб\w*\.?\s*([\d]{1,2})\s*коп", low[m.start():m.start() + 120])
    if km:
        kop = km.group(1)
    rub = rub.replace(".", "").replace(",", "")
    if not rub.isdigit():
        return None
    return int(rub) * 100 + int(kop)


# ---------------------------------------------------------------- заявитель / ответчик
def extract_parties(text: str):
    """(заявитель, ответчик) по типовым формулировкам определения, либо ('', '')."""
    low = text or ""
    applicant = respondent = ""
    ma = re.search(r"(?:заявлени\w+|ходатайств\w+|жалоб\w+)\s+(?:конкурсного\s+управляющего|"
                   r"финансового\s+управляющего|кредитора|уполномоченного\s+органа|"
                   r"(?:ООО|АО|ПАО|ЗАО|ИП)\s*«?[^»,.\n]{2,80}»?)", low, re.I)
    if ma:
        applicant = re.sub(r"^(?:заявлени\w+|ходатайств\w+|жалоб\w+)\s+", "", ma.group(0).strip(), flags=re.I)
    mr = re.search(r"(?:в\s+отношении|к\s+)\s*(?:ответчик\w*\s*)?((?:ООО|АО|ПАО|ЗАО|ИП)\s*«?[^»,.\n]{2,80}»?)", low, re.I)
    if mr:
        respondent = mr.group(1).strip()
    return applicant, respondent


# ---------------------------------------------------------------- единый разбор акта
@dataclass
class ActAnalysis:
    subject: str = ""         # предмет заседания (краткая формулировка)
    subtype: str = ""         # тип обособленного спора
    applicant: str = ""       # заявитель
    respondent: str = ""      # ответчик / лицо, в отношении которого
    amount_kop: int = None    # сумма требования, копейки
    appointment: Appointment = field(default_factory=Appointment)
    source: str = "эвристика"  # «эвристика» или «ИИ»

    def as_dict(self):
        return {
            "предмет": self.subject, "тип спора": self.subtype, "заявитель": self.applicant,
            "ответчик": self.respondent, "сумма": self.amount_kop,
        }


def _heuristic(text: str) -> ActAnalysis:
    subtype = classify_subtype(text)
    applicant, respondent = extract_parties(text)
    amount = extract_amount_kop(text)
    appt = extract_appointment(text)
    subject = _subject_phrase(text, subtype)
    return ActAnalysis(subject=subject, subtype=subtype, applicant=applicant, respondent=respondent,
                       amount_kop=amount, appointment=appt, source="эвристика")


def _subject_phrase(text, subtype):
    """Краткая формулировка предмета: берём фразу с «заявление/ходатайство/жалоба о...», иначе - тип спора."""
    low = text or ""
    m = re.search(r"(заявлени\w+|ходатайств\w+|жалоб\w+)\s+[^.]{5,140}", low, re.I)
    if m:
        return re.sub(r"\s+", " ", m.group(0)).strip(" .,;")[:200]
    return subtype


# Схема ответа ИИ-слоя - тот же интерфейс, что у эвристики.
AI_SYSTEM = (
    "Ты помощник юриста. Тебе дан текст определения арбитражного суда по делу (в том числе банкротному). "
    "Верни строго JSON с полями: предмет (что рассматривается в заседании), тип_спора (одно из: "
    "«включение в реестр», «оспаривание сделки», «субсидиарная ответственность», «жалоба на АУ», "
    "«отчёт АУ», «исковое производство», «иной»), заявитель, ответчик, сумма_руб (число или null). "
    "Не добавляй пояснений, только JSON."
)


def analyze_act(text: str, cfg=None, ai_chat=None) -> ActAnalysis:
    """Единая точка разбора текста акта.

    Возвращает ActAnalysis с предметом, типом спора, заявителем, ответчиком, суммой и назначенным
    заседанием. По умолчанию - эвристический разбор. Если задан cfg (настройки ИИ из ai.settings(db))
    и эвристике не хватило данных (нет типа спора или сторон), текст передаётся ИИ-слою через ai_chat
    (по умолчанию courtmon.ai.chat); при любой ошибке ИИ возвращается эвристический результат.

    Параметр ai_chat вынесен ради проверок (можно подставить заглушку), сигнатура: ai_chat(cfg, messages)."""
    base = _heuristic(text)
    enough = bool(base.subtype) and (bool(base.applicant) or bool(base.respondent))
    if cfg is None or enough:
        return base
    try:
        if ai_chat is None:
            from .ai import chat as ai_chat
        reply, _usage = ai_chat(cfg, [
            {"role": "system", "content": AI_SYSTEM},
            {"role": "user", "content": (text or "")[:12000]},
        ])
        data = _parse_ai_json(reply)
    except Exception:  # noqa - сбой ИИ не должен мешать работе: остаётся эвристика
        return base
    if not data:
        return base
    amt = data.get("сумма_руб")
    return ActAnalysis(
        subject=data.get("предмет") or base.subject,
        subtype=data.get("тип_спора") or base.subtype,
        applicant=data.get("заявитель") or base.applicant,
        respondent=data.get("ответчик") or base.respondent,
        amount_kop=int(round(float(amt) * 100)) if isinstance(amt, (int, float)) else base.amount_kop,
        appointment=base.appointment,
        source="ИИ",
    )


def _parse_ai_json(reply):
    import json
    if not reply:
        return None
    m = re.search(r"\{.*\}", reply, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except ValueError:
        return None
