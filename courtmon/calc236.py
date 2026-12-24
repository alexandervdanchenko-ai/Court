"""Денежные требования по делам и расчёт компенсации по ст. 236 ТК РФ.

Ключевая ставка Банка России. Встроенная таблица изменений (13.09.2013 — 27.07.2026) сверена по двум независимым
публикациям (calcus.ru, megabonds.ru) и с сайтом Банка России (значение 14,00 % с 27.07.2026); программа дополняет её
с сайта cbr.ru (раздел «Ключевая ставка Банка России», ежедневные значения), когда есть связь.
До 01.01.2016 применяется ставка рефинансирования (8,25 % с 14.09.2012), с 01.01.2016 её значение приравнено к
ключевой ставке. Доля ставки: 1/300 — до 02.10.2016 включительно, 1/150 — с 03.10.2016 (в редакции Федерального
закона от 03.07.2016 № 272-ФЗ).

Компенсация по ст. 236 ТК РФ: сумма × ставка/доля × число дней просрочки; дни считаются со дня, следующего за
установленным сроком выплаты, по день фактического расчёта включительно (по каждому дню — ставка, действовавшая в
этот день). Для сумм, взысканных решением суда и не выплаченных, расчёт продолжается до даты фактической выплаты
(в карточке — «Выплачено» или по сегодняшний день).

Производственный календарь — prodcal_data (xmlcalendar.ru), годы после 2027 — загружаются с xmlcalendar.ru.
"""
import json
import re
from datetime import date, datetime, timedelta

# ---------------------------------------------------------------- ключевая ставка
KEY_RATES = [
    ("2013-09-13", 5.50), ("2014-03-03", 7.00), ("2014-04-28", 7.50), ("2014-07-28", 8.00), ("2014-11-05", 9.50),
    ("2014-12-12", 10.50), ("2014-12-16", 17.00), ("2015-02-02", 15.00), ("2015-03-16", 14.00), ("2015-05-05", 12.50),
    ("2015-06-16", 11.50), ("2015-08-03", 11.00), ("2016-06-14", 10.50), ("2016-09-19", 10.00), ("2017-03-27", 9.75),
    ("2017-05-02", 9.25), ("2017-06-19", 9.00), ("2017-09-18", 8.50), ("2017-10-30", 8.25), ("2017-12-18", 7.75),
    ("2018-02-12", 7.50), ("2018-03-26", 7.25), ("2018-09-17", 7.50), ("2018-12-17", 7.75), ("2019-06-17", 7.50),
    ("2019-07-29", 7.25), ("2019-09-09", 7.00), ("2019-10-28", 6.50), ("2019-12-16", 6.25), ("2020-02-10", 6.00),
    ("2020-04-27", 5.50), ("2020-06-22", 4.50), ("2020-07-27", 4.25), ("2021-03-22", 4.50), ("2021-04-26", 5.00),
    ("2021-06-15", 5.50), ("2021-07-26", 6.50), ("2021-09-13", 6.75), ("2021-10-25", 7.50), ("2021-12-20", 8.50),
    ("2022-02-14", 9.50), ("2022-02-28", 20.00), ("2022-04-11", 17.00), ("2022-05-04", 14.00), ("2022-05-27", 11.00),
    ("2022-06-14", 9.50), ("2022-07-25", 8.00), ("2022-09-19", 7.50), ("2023-07-24", 8.50), ("2023-08-15", 12.00),
    ("2023-09-18", 13.00), ("2023-10-30", 15.00), ("2023-12-18", 16.00), ("2024-07-29", 18.00), ("2024-09-16", 19.00),
    ("2024-10-28", 21.00), ("2025-06-09", 20.00), ("2025-07-28", 18.00), ("2025-09-15", 17.00), ("2025-10-27", 16.50),
    ("2025-12-22", 16.00), ("2026-02-16", 15.50), ("2026-03-23", 15.00), ("2026-04-27", 14.50), ("2026-06-22", 14.25),
    ("2026-07-27", 14.00),
]
REFINANCING_UNTIL = date(2015, 12, 31)       # ставка рефинансирования 8,25 % (с 14.09.2012 по 31.12.2015)
REFINANCING_RATE = 8.25
DIVISOR_150_FROM = date(2016, 10, 3)         # 1/150 вместо 1/300
CBR_URL = ("https://www.cbr.ru/hd_base/KeyRate/?UniDbQuery.Posted=True&UniDbQuery.From={frm}&UniDbQuery.To={to}")

_extra_rates = []          # дополнения с сайта Банка России (загружаются из настроек)


def _d(s):
    if isinstance(s, date):
        return s
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s[:16] if fmt.endswith("%M") else s[:10], fmt).date()
        except ValueError:
            continue
    return None


def rates(db=None):
    """[(дата начала, ставка)] по возрастанию: встроенная таблица и загруженные с сайта Банка России изменения."""
    extra = list(_extra_rates)
    if db is not None:
        try:
            extra += [tuple(x) for x in json.loads(db.get_setting("key_rates_extra", "[]") or "[]")]
        except ValueError:
            pass
    allr = {d: r for d, r in KEY_RATES}
    for d, r in extra:
        allr[d] = float(r)
    out, last = [], None
    for d in sorted(allr):
        if allr[d] != last:
            out.append((_d(d), allr[d])); last = allr[d]
    return out


def rate_on(day, table=None):
    """Ставка для ст. 236 ТК РФ в этот день (%)."""
    day = _d(day)
    if day <= REFINANCING_UNTIL:
        return REFINANCING_RATE
    table = table or rates()
    r = table[0][1]
    for d, v in table:
        if d <= day:
            r = v
        else:
            break
    return r


def divisor_on(day):
    return 150 if _d(day) >= DIVISOR_150_FROM else 300


def parse_cbr(html):
    """Ежедневные значения с сайта Банка России -> [(ISO-дата, ставка)] (только дни изменения)."""
    rows = re.findall(r"(\d{2}\.\d{2}\.\d{4})\s*</td>\s*<td[^>]*>\s*([\d\s]+,\d+)", html or "")
    vals = sorted((datetime.strptime(d, "%d.%m.%Y").date(), float(v.replace(" ", "").replace(",", "."))) for d, v in rows)
    out, last = [], None
    for d, v in vals:
        if v != last:
            out.append((d.isoformat(), v)); last = v
    return out


def update_rates(db, session=None, today=None):
    """Дополнить таблицу ставок с сайта Банка России (с даты последнего изменения во встроенной таблице).
    Возвращает число новых изменений или None при ошибке связи."""
    import requests
    session = session or requests.Session()
    today = today or date.today()
    frm = date.fromisoformat(KEY_RATES[-1][0]) - timedelta(days=7)
    try:
        r = session.get(CBR_URL.format(frm=frm.strftime("%d.%m.%Y"), to=today.strftime("%d.%m.%Y")), timeout=30,
                        headers={"User-Agent": "Mozilla/5.0 CourtMonitor"})
        r.raise_for_status()
    except Exception:  # noqa — нет связи с сайтом: остаётся встроенная таблица
        return None
    got = parse_cbr(r.text)
    if not got:
        return None
    known = {d: v for d, v in rates(db)}
    new = [(d, v) for d, v in got if known.get(_d(d)) != v and rate_on(d, rates(db)) != v]
    old = json.loads(db.get_setting("key_rates_extra", "[]") or "[]")
    merged = {d: v for d, v in old}
    merged.update({d: v for d, v in got})
    db.set_setting("key_rates_extra", json.dumps(sorted(merged.items()), ensure_ascii=False))
    db.set_setting("key_rates_checked", today.isoformat())
    return len(new)


# ---------------------------------------------------------------- производственный календарь
_cal_extra = {}


def _special(year, db=None):
    from .prodcal_data import DAYS
    if year in DAYS:
        return DAYS[year]
    if year in _cal_extra:
        return _cal_extra[year]
    if db is not None:
        try:
            got = json.loads(db.get_setting(f"prodcal_{year}", "") or "{}")
            if got:
                _cal_extra[year] = {k: int(v) for k, v in got.items()}
                return _cal_extra[year]
        except ValueError:
            pass
    return None


def day_type(day, db=None):
    """'work' | 'short' (сокращённый) | 'off' (выходной/праздник); для года без календаря — по дням недели и ст. 112 ТК РФ."""
    day = _d(day)
    sp = _special(day.year, db)
    key = day.strftime("%m.%d")
    if sp is not None and key in sp:
        t = {1: "off", 2: "short", 3: "work", 4: "decree"}[sp[key]]
        return "off" if t == "decree" and day.weekday() >= 5 else t
    if day.weekday() >= 5:
        return "off"
    if sp is None and (day.month, day.day) in {(1, 1), (1, 2), (1, 3), (1, 4), (1, 5), (1, 6), (1, 7), (1, 8), (2, 23),
                                                (3, 8), (5, 1), (5, 9), (6, 12), (11, 4)}:
        return "off"
    return "work"


def has_calendar(year, db=None):
    return _special(year, db) is not None


def workdays(d1, d2, db=None, decree_as_work=True):
    """Число рабочих дней с d1 по d2 включительно (пятидневная неделя по производственному календарю).
    Нерабочие дни с сохранением заработной платы по указам Президента РФ (2020–2021) по умолчанию считаются рабочими —
    как в норме рабочего времени."""
    d1, d2 = _d(d1), _d(d2)
    if not d1 or not d2 or d2 < d1:
        return 0
    n, d = 0, d1
    while d <= d2:
        t = day_type(d, db)
        if t in ("work", "short") or (t == "decree" and decree_as_work):
            n += 1
        d += timedelta(days=1)
    return n


def period_stats(d1, d2, db=None):
    """Календарные, рабочие (в т. ч. сокращённые), выходные и праздничные дни; рабочие часы при 40-часовой неделе."""
    d1, d2 = _d(d1), _d(d2)
    cal = (d2 - d1).days + 1 if d1 and d2 and d2 >= d1 else 0
    work = short = decree = 0
    d = d1
    for _ in range(cal):
        t = day_type(d, db)
        if t != "off":
            work += 1
            short += t == "short"
            decree += t == "decree"
        d += timedelta(days=1)
    years = sorted({d1.year, d2.year} | set(range(d1.year, d2.year + 1))) if cal else []
    return {"calendar": cal, "work": work, "short": short, "decree": decree, "off": cal - work,
            "hours40": work * 8 - short,
            "no_calendar": [y for y in years if not has_calendar(y, db)]}


def update_calendar(db, years, session=None):
    """Загрузить производственный календарь на годы, которых нет во встроенных данных (xmlcalendar.ru)."""
    import requests
    import xml.etree.ElementTree as ET
    session = session or requests.Session()
    done = []
    for y in years:
        if has_calendar(y, db):
            continue
        for url in (f"https://xmlcalendar.ru/data/ru/{y}/calendar.xml",
                    f"https://raw.githubusercontent.com/xmlcalendar/data/master/ru/{y}/calendar.xml"):
            try:
                r = session.get(url, timeout=30)
                if r.status_code != 200:
                    continue
                root = ET.fromstring(r.content)
                days = {d.get("d"): int(d.get("t")) for d in root.iter("day")}
            except Exception:  # noqa
                continue
            if days:
                db.set_setting(f"prodcal_{y}", json.dumps(days))
                _cal_extra[y] = days
                done.append(y)
                break
    return done


# ---------------------------------------------------------------- компенсация по ст. 236 ТК РФ
def interest236(amount, due, until, table=None):
    """Компенсация за задержку: amount, срок выплаты due (последний день срока), по until включительно.
    Возвращает (сумма, [(с, по, дней, ставка, доля, сумма)])."""
    due, until = _d(due), _d(until)
    if not amount or not due or not until or until <= due:
        return 0.0, []
    table = table or rates()
    start = due + timedelta(days=1)
    rows, total = [], 0.0
    d = start
    while d <= until:
        r, div = rate_on(d, table), divisor_on(d)
        e = d
        while e + timedelta(days=1) <= until and rate_on(e + timedelta(days=1), table) == r \
                and divisor_on(e + timedelta(days=1)) == div:
            e += timedelta(days=1)
        days = (e - d).days + 1
        s = amount * r / 100 / div * days
        rows.append((d, e, days, r, div, round(s, 2)))
        total += s
        d = e + timedelta(days=1)
    return round(total, 2), rows


# ---------------------------------------------------------------- суммы по делу
KINDS = {"average": "Вынужденный прогул (средний заработок)", "salary": "Задолженность по зарплате",
         "vacation": "Компенсация за отпуск", "comp236": "Проценты ст. 236 ТК РФ", "moral": "Моральный вред",
         "costs": "Судебные расходы", "duty": "Госпошлина", "other": "Иное"}
# названия видов, которые принимаются при вводе (в том числе из инструментов ИИ)
KIND_ALIASES = {"вынужденный прогул": "average", "средний заработок": "average", "задолженность по зарплате": "salary",
                "заработная плата": "salary", "зарплата": "salary", "компенсация за отпуск": "vacation",
                "проценты ст. 236 тк рф": "comp236", "проценты по ст. 236 тк рф": "comp236",
                "компенсация по ст. 236 тк рф": "comp236", "ст. 236": "comp236", "моральный вред": "moral",
                "судебные расходы": "costs", "госпошлина": "duty", "государственная пошлина": "duty", "иное": "other",
                "другие выплаты": "other"}
STATUSES = {"awarded": "Взыскано", "planned": "Заявлено к взысканию"}   # заявленное — по исковым требованиям
MODES = {"fixed": "Фиксированная сумма",
         "workdays": "Средний дневной заработок × рабочие дни периода",
         "monthly": "Средний месячный заработок (оклад) × месяцы периода",
         "days": "Сумма за календарный день × календарные дни"}
# подпись поля rate и пояснение к расчёту по способу расчёта
RATE_LABELS = {"workdays": "Средний дневной заработок, ₽:", "monthly": "Средний месячный заработок, ₽:",
               "days": "Сумма за календарный день, ₽:", "fixed": "—"}
MODE_HELP = {
    "fixed": "Сумма указывается готовой (например, из искового заявления или решения суда).",
    "workdays": "Сумма = средний дневной заработок × число рабочих дней в периоде по производственному календарю "
                "(пятидневная рабочая неделя). Конец периода не указан — по сегодняшний день, сумма растёт каждый "
                "рабочий день.",
    "monthly": "Сумма = средний месячный заработок × число полных месяцев; за неполный месяц — пропорционально "
               "рабочим дням: месячный заработок ÷ рабочие дни месяца × отработанные (пропущенные) рабочие дни. "
               "Так же считаются сроки выплаты для процентов по ст. 236 ТК РФ.",
    "days": "Сумма = сумма за день × число календарных дней в периоде (включая выходные и праздники).",
}
RECEIPT_WAYS = ("исполнительное производство (ФССП)", "банк по исполнительному листу", "добровольно работодателем",
                "иное")
SUMMARY_KINDS = ("salary", "average", "vacation", "moral", "costs", "duty", "other", "comp236")
INCREMENT_UNITS = {"workday": "рабочий день", "day": "календарный день", "month": "месяц"}


def kind_key(v):
    """Вид требования по ключу или названию («Вынужденный прогул» -> average)."""
    k = (v or "").strip()
    if k in KINDS:
        return k
    low = k.lower().replace("ё", "е")
    if low in KIND_ALIASES:
        return KIND_ALIASES[low]
    for name, key in KIND_ALIASES.items():
        if low.startswith(name):
            return key
    for key, name in KINDS.items():
        if low == name.lower():
            return key
    raise ValueError(f"неизвестный вид требования «{v}»; допустимые: " + ", ".join(KINDS.values()))


def unit_key(v):
    low = (v or "").strip().lower()
    if not low:
        return ""
    if low in INCREMENT_UNITS:
        return low
    if "раб" in low:
        return "workday"
    if "мес" in low:
        return "month"
    if "дн" in low or "день" in low or "календ" in low:
        return "day"
    raise ValueError("единица прироста: рабочий день, календарный день или месяц")


def _num(v):
    try:
        return float(str(v).replace(" ", "").replace(",", ".")) if v not in (None, "") else None
    except ValueError:
        return None


def _months(d1, d2):
    """[(первый день месяца, последний день месяца, доля месяца)] — для начисления по месяцам."""
    out = []
    y, m = d1.year, d1.month
    while date(y, m, 1) <= d2:
        first = date(y, m, 1)
        last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))
        a, b = max(first, d1), min(last, d2)
        out.append((a, b, ((b - a).days + 1) / ((last - first).days + 1), first, last))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def shift_back(d, db=None):
    """День выплаты, совпавший с выходным или нерабочим праздничным днём, переносится накануне
    (ч. 8 ст. 136 ТК РФ): ближайший предшествующий рабочий день."""
    for _ in range(15):
        if day_type(d, db) in ("work", "short"):
            return d
        d -= timedelta(days=1)
    return d


def _day_in(y, m, day):
    last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
    return date(y, m, min(max(int(day), 1), last))


def schedule(monthly, d1, d2, due_day=15, advance_day=None, db=None, shift=True):
    """Начисления по нарастающей: [(с, по, сумма, срок выплаты)].
    Ежемесячно — за месяц, срок — due_day числа следующего месяца. Дважды в месяц (advance_day указан) — за первую
    половину месяца (1–15 число) со сроком advance_day числа текущего месяца и за вторую половину со сроком due_day
    числа следующего месяца (ч. 6 ст. 136 ТК РФ — не реже чем каждые полмесяца). Сумма за неполный месяц или половину
    месяца — пропорционально рабочим дням по производственному календарю. Если день выплаты — выходной или
    праздничный, срок — накануне (ч. 8 ст. 136 ТК РФ)."""
    d1, d2 = _d(d1), _d(d2)
    out = []
    if not d1 or not d2 or d2 < d1 or not monthly:
        return out
    y, m = d1.year, d1.month
    while date(y, m, 1) <= d2:
        first = date(y, m, 1)
        last = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        wd_month = workdays(first, last, db) or 1
        if advance_day:
            parts = [(first, date(y, m, 15), _day_in(y, m, advance_day)), (date(y, m, 16), last, _day_in(ny, nm, due_day or 15))]
        else:
            parts = [(first, last, _day_in(ny, nm, due_day or 15))]
        for a, b, due in parts:
            a2, b2 = max(a, d1), min(b, d2)
            if a2 > b2:
                continue
            share = workdays(a2, b2, db) / wd_month
            if share <= 0:
                continue
            out.append((a2, b2, round(monthly * share, 2), shift_back(due, db) if shift else due))
        y, m = ny, nm
    return out


def accrual_interest(rows, until, db=None, paid=None):
    """Проценты по ст. 236 ТК РФ по каждому начислению графика: [(с, по, сумма, срок, дней, проценты)], итого."""
    until = _d(until)
    table = rates(db)
    out, total = [], 0.0
    for a, b, s, due in rows:
        v, rr = interest236(s, due, until, table)
        days = sum(x[2] for x in rr)
        out.append((a, b, s, due, days, v))
        total += v
    return out, round(total, 2)


def _due_for_month(last, due_day):
    """Срок выплаты зарплаты за месяц: due_day числа следующего месяца (не позднее 15 числа — ч. 6 ст. 136 ТК РФ)."""
    nxt = last + timedelta(days=1)
    try:
        return nxt.replace(day=min(max(int(due_day or 15), 1), 28))
    except ValueError:
        return nxt.replace(day=15)


def compute(item, today=None, db=None):
    """Расчёт по записи: {'principal', 'interest', 'units', 'unit', 'lines', 'installments'}.
    Ручные значения (manual_amount, manual_interest) имеют приоритет перед расчётом."""
    today = _d(today) or date.today()
    it = dict(item)
    mode = it.get("mode") or "fixed"
    rate = _num(it.get("rate")) or 0.0
    d1 = _d(it.get("date_from"))
    paid = _d(it.get("paid_on"))
    d2 = _d(it.get("date_to")) or (min(paid, today) if paid else today)
    units_manual = _num(it.get("units"))
    lines, inst = [], []
    base_amount = it.get("amount_kop") / 100 if it.get("amount_kop") is not None else (_num(it.get("amount")) or 0.0)
    principal, units, unit = base_amount, None, ""
    if mode == "workdays" and d1:
        units = units_manual if units_manual is not None else workdays(d1, d2, db)
        principal, unit = rate * units, "раб. дн."
        lines.append(f"Средний дневной заработок {rub(rate)} × {num(units)} раб. дн. ({d1:%d.%m.%Y}–{d2:%d.%m.%Y}"
                     f"{', по сегодня' if not _d(it.get('date_to')) and not paid else ''}) = {rub(principal)}")
    elif mode == "days" and d1:
        units = units_manual if units_manual is not None else max(0, (d2 - d1).days + 1)
        principal, unit = rate * units, "дн."
        lines.append(f"{rub(rate)} за день × {num(units)} кал. дн. ({d1:%d.%m.%Y}–{d2:%d.%m.%Y}) = {rub(principal)}")
    elif mode == "monthly" and d1:
        adv = int(it.get("advance_day")) if str(it.get("advance_day") or "").isdigit() else None
        inst = schedule(rate, d1, d2, it.get("due_day") or 15, adv, db)
        principal = round(sum(x[2] for x in inst), 2)
        units, unit = round(principal / rate, 4) if rate else 0, "мес."
        if units_manual is not None:
            principal, units, inst = rate * units_manual, units_manual, []
        lines.append(f"Средний месячный заработок {rub(rate)} × {num(units)} мес. ({d1:%d.%m.%Y}–{d2:%d.%m.%Y}) = "
                     f"{rub(principal)}"
                     + (f"; выплата дважды в месяц: аванс {adv} числа, зарплата {int(it.get('due_day') or 15)} числа "
                        f"следующего месяца" if adv else ""))
        for a, b, s2, _due in inst:
            m1 = a.replace(day=1)
            m2 = (m1.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            wd, wm = workdays(a, b, db), workdays(m1, m2, db)
            share = "полный месяц" if (a == m1 and b == m2) else f"{wd} из {wm} раб. дн. месяца"
            lines.append(f"   {a:%d.%m.%Y}–{b:%d.%m.%Y}: {rub(rate)} × {share} = {rub(s2)}")
    inc = it.get("increment_kop")
    inc = inc / 100 if inc is not None else None
    if inc and mode == "fixed":
        # сумма на дату расчёта и прирост после неё (средний заработок за каждый рабочий день, проценты за каждый день)
        start = max(x for x in (_d(it.get("base_date")), _d(it.get("date_to"))) if x) \
            if (_d(it.get("base_date")) or _d(it.get("date_to"))) else None
        end = min(paid, today) if paid else today
        if start and end > start:
            u = it.get("increment_unit") or "day"
            if u == "workday":
                n = workdays(start + timedelta(days=1), end, db)
            elif u == "month":
                n = max(0, (end.year - start.year) * 12 + end.month - start.month - (1 if end.day < start.day else 0))
            else:
                n = (end - start).days
            if n:
                principal = base_amount + inc * n
                lines.append(f"{rub(base_amount)} на {start:%d.%m.%Y} + {rub(inc)} × {n} "
                             f"({INCREMENT_UNITS.get(u, u)}) по {end:%d.%m.%Y} = {rub(principal)}")
    manual = _num(it.get("manual_amount"))
    if manual is not None:
        lines.append(f"Сумма указана вручную: {rub(manual)} (расчёт: {rub(principal)})")
        principal = manual
    interest = 0.0
    if it.get("interest236") and it.get("kind") not in ("moral", "comp236"):
        until = min(paid, today) if paid else today
        table = rates(db)
        if inst and manual is None and units_manual is None:
            rows_i, interest = accrual_interest(inst, until, db)
            lines.append(f"Ст. 236 ТК РФ по каждой выплате по {until:%d.%m.%Y}: {rub(interest)}")
            lines += [f"   {a:%d.%m.%Y}–{b:%d.%m.%Y}: {rub(s2)}, срок {due:%d.%m.%Y}, {n} дн. просрочки — {rub(v)}"
                      for a, b, s2, due, n, v in rows_i]
        else:
            due = _d(it.get("interest_from")) or d2 or d1
            if due:
                interest, rows = interest236(principal, due, until, table)
                lines.append(f"Ст. 236 ТК РФ: {rub(principal)} с {due + timedelta(days=1):%d.%m.%Y} по {until:%d.%m.%Y}: "
                             f"{rub(interest)}")
                lines += [f"   {a:%d.%m.%Y}–{b:%d.%m.%Y}: {n} дн. × {num(r)}% × 1/{dv} = {rub(s)}" for a, b, n, r, dv, s in rows]
        mi = _num(it.get("manual_interest"))
        if mi is not None:
            lines.append(f"Компенсация указана вручную: {rub(mi)} (расчёт: {rub(interest)})")
            interest = mi
    return {"principal": round(principal, 2), "interest": round(interest, 2), "units": units, "unit": unit,
            "lines": lines, "installments": inst}


def items(db, case_id=None):
    q = "SELECT * FROM case_money" + (" WHERE case_id = ?" if case_id is not None else "") + " ORDER BY status DESC, id"
    return db.conn.execute(q, (case_id,) if case_id is not None else ()).fetchall()


FIELDS = ("status", "kind", "title", "mode", "amount", "rate", "units", "date_from", "date_to", "due_day",
          "interest236", "interest_from", "paid_on", "manual_amount", "manual_interest", "decision_date", "note",
          "amount_kop", "increment_kop", "increment_unit", "base_date", "basis", "formula", "included", "source",
          "advance_day")


def save(db, case_id, data, mid=None):
    vals = {k: data.get(k) for k in FIELDS if k in data}
    for k in ("amount", "rate", "units", "manual_amount", "manual_interest"):
        if k in vals:
            vals[k] = _num(vals[k])
    if "interest236" in vals:
        vals["interest236"] = 1 if vals["interest236"] else 0
    if "included" in vals:
        vals["included"] = 0 if vals["included"] in (0, False, "0", "нет", "false") else 1
    if "amount" in vals and "amount_kop" not in vals:
        vals["amount_kop"] = kop(vals["amount"]) if vals["amount"] is not None else None
    if vals.get("kind"):
        vals["kind"] = kind_key(vals["kind"])
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if mid is None:
        vals.setdefault("status", "planned"); vals.setdefault("kind", "salary"); vals.setdefault("mode", "fixed")
        cols = ["case_id", "created_at", "updated_at"] + list(vals)
        cur = db.conn.execute(f"INSERT INTO case_money({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                              (case_id, now, now, *vals.values()))
        mid = cur.lastrowid
    elif vals:
        db.conn.execute(f"UPDATE case_money SET {', '.join(k + ' = ?' for k in vals)}, updated_at = ? WHERE id = ?",
                        (*vals.values(), now, mid))
    db.conn.commit()
    return mid


def delete(db, mid):
    db.conn.execute("DELETE FROM case_money WHERE id = ?", (mid,))
    db.conn.commit()


def _empty():
    return {k: 0.0 for k in SUMMARY_KINDS}


def _case_totals_rows(db, rows, today=None):
    """Same legal calculation and row order for single or streamed case."""
    out = {"awarded": _empty(), "planned": _empty()}
    for it in rows:
        if "included" in it.keys() and not it["included"]:
            continue
        r = compute(it, today, db)
        g = out.get(it["status"] or "planned", out["planned"])
        g[it["kind"] if it["kind"] in g else "other"] += r["principal"]
        g["comp236"] += r["interest"]
    return out


def case_totals(db, case_id, today=None):
    """{'awarded': {вид: сумма}, 'planned': {...}} — проценты по ст. 236 входят в «comp236» той же группы."""
    return _case_totals_rows(db, items(db, case_id), today)


def _all_case_totals(db, ids, today=None):
    """Stream money rows once, preserving each case's status/id ordering.

    Only calculated per-case totals are retained, not source rows or notes.
    Caller folds results in the original DISTINCT id order to preserve exact
    aggregation/rounding behavior. No persistent cache or case limit.
    """
    if not ids:
        return {}
    from itertools import groupby
    wanted = set(ids)
    out = {}
    rows = db.conn.execute("SELECT * FROM case_money ORDER BY case_id, status DESC, id")
    for cid, group in groupby(rows, key=lambda row: row["case_id"]):
        if cid in wanted:
            out[cid] = _case_totals_rows(db, group, today)
    return out


def totals(db, today=None, active_only=False):
    """Итоги по всем делам: {'awarded': {...}, 'planned': {...}, 'cases': {case_id: {'awarded': x, 'planned': y}}}."""
    out = {"awarded": _empty(), "planned": _empty(), "cases": {}}
    ids = [r[0] for r in db.conn.execute("SELECT DISTINCT case_id FROM case_money")]
    # Registry default path used to issue one item SELECT per money case.
    # Keep active_only's separate legacy DB.case admission semantics intact.
    batch = None if active_only else _all_case_totals(db, ids, today)
    for cid in ids:
        if active_only:
            c = db.case(cid)
            if c is None or (c["state"] or "") == "Архив":
                continue
        t = case_totals(db, cid, today) if batch is None else batch.get(cid)
        if t is None:
            t = {"awarded": _empty(), "planned": _empty()}
        for g in ("awarded", "planned"):
            for k, v in t[g].items():
                out[g][k] += v
        out["cases"][cid] = {g: round(sum(t[g].values()), 2) for g in ("awarded", "planned")}
    for g in ("awarded", "planned"):
        out[g] = {k: round(v, 2) for k, v in out[g].items()}
    # полученное (без разбивки по видам) и остаток к получению по решениям
    rec = received_by_case(db)
    total_rec = 0.0
    for cid, v in rec.items():
        if active_only:
            c = db.case(cid)
            if c is None or (c["state"] or "") == "Архив":
                continue
        out["cases"].setdefault(cid, {"awarded": 0.0, "planned": 0.0})["received"] = round(v, 2)
        total_rec += v
    out["received"] = round(total_rec, 2)
    # осталось получить по решениям (взыскано − получено) — по делу и всего
    rem_total = 0.0
    for cid, v in out["cases"].items():
        v.setdefault("received", 0.0)
        v["remaining"] = round(max((v.get("awarded") or 0) - v["received"], 0), 2)
        rem_total += v["remaining"]
    out["remaining"] = round(rem_total, 2)
    return out


def receipts(db, case_id=None):
    """Полученные суммы (без разбивки по видам): исполнительное производство гасит долг в целом."""
    q = "SELECT * FROM case_money_received" + (" WHERE case_id = ?" if case_id is not None else "") + \
        " ORDER BY paid_date, id"
    return db.conn.execute(q, (case_id,) if case_id is not None else ()).fetchall()


def received_total(db, case_id=None, active_only=False):
    """Сумма полученного (₽) — по делу или по всем делам."""
    if case_id is not None:
        v = db.conn.execute("SELECT COALESCE(SUM(amount_kop), 0) FROM case_money_received WHERE case_id = ?",
                            (case_id,)).fetchone()[0]
        return v / 100
    q = "SELECT COALESCE(SUM(r.amount_kop), 0) FROM case_money_received r"
    if active_only:
        q += " JOIN cases c ON c.id = r.case_id WHERE COALESCE(c.state, '') != 'Архив'"
    return db.conn.execute(q).fetchone()[0] / 100


def received_by_case(db):
    return {r[0]: r[1] / 100 for r in db.conn.execute(
        "SELECT case_id, SUM(amount_kop) FROM case_money_received GROUP BY case_id")}


RECEIPT_FIELDS = ("paid_date", "amount_kop", "way", "document", "note", "source")


def save_receipt(db, case_id, data, rid=None):
    vals = {k: data.get(k) for k in RECEIPT_FIELDS if k in data}
    if "amount" in data and "amount_kop" not in vals:
        vals["amount_kop"] = kop(data["amount"])
    if "paid_date" in vals:
        d = _d(vals["paid_date"])
        vals["paid_date"] = d.isoformat() if d else None
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if rid is None:
        if not vals.get("amount_kop"):
            raise ValueError("укажите полученную сумму")
        vals.setdefault("paid_date", date.today().isoformat())
        vals.setdefault("source", "пользователь")
        cols = ["case_id", "created_at", "updated_at"] + list(vals)
        cur = db.conn.execute(f"INSERT INTO case_money_received({', '.join(cols)}) VALUES "
                              f"({', '.join('?' * len(cols))})", (case_id, now, now, *vals.values()))
        rid = cur.lastrowid
    elif vals:
        sets = ", ".join(f"{k} = ?" for k in vals)
        db.conn.execute(f"UPDATE case_money_received SET {sets}, updated_at = ? WHERE id = ?",
                        (*vals.values(), now, rid))
    db.conn.commit()
    return rid


def delete_receipt(db, rid):
    db.conn.execute("DELETE FROM case_money_received WHERE id = ?", (rid,))
    db.conn.commit()


def rub(v):
    """4850.37 -> «4 850,37 ₽»."""
    return f"{v:,.2f}".replace(",", " ").replace(".", ",") + " ₽"


def num(v):
    """2.51613 -> «2,52»; 144.0 -> «144»."""
    return f"{v:g}" if float(v).is_integer() else f"{v:.2f}".replace(".", ",")


def money(v):
    """1234567.8 -> «1 234 568 ₽»."""
    return f"{v:,.0f}".replace(",", " ") + " ₽"


def kop(v):
    """Сумма в копейках (целое) без ошибок округления: «638 602,35» -> 63860235."""
    from decimal import Decimal, ROUND_HALF_UP
    if v is None or v == "":
        return None
    s = str(v).replace("\u00a0", "").replace(" ", "").replace("₽", "").replace(",", ".")
    return int((Decimal(s) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def rub_kop(k):
    """63860235 -> «638 602,35»."""
    neg = k < 0
    k = abs(int(k))
    return ("−" if neg else "") + f"{k // 100:,}".replace(",", " ") + f",{k % 100:02d}"


def breakdown(group):
    names = {"salary": "зарплата", "average": "средний заработок", "vacation": "компенсация за отпуск",
             "moral": "моральный вред", "costs": "судебные расходы", "duty": "госпошлина", "other": "иное",
             "comp236": "ст. 236"}
    return ", ".join(f"{names[k]} {money(v)}" for k, v in group.items() if v)
