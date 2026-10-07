"""Утреннее приветствие команде в Telegram: взысканные и планируемые к взысканию суммы, рост за сутки, заседания дня.

Отправляется перед утренней сводкой всем получателям уведомлений (личные чаты и группа команды; доверителям — нет).
Включается и выключается в настройках («Утреннее приветствие с суммами»).
"""
import json
from datetime import date, datetime, timedelta
from html import escape as e

WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября",
          "декабря"]
OPENINGS = [
    "Доброе утро, команда! Новая неделя — новые победы.",
    "Доброе утро, команда!",
    "Доброе утро! Середина недели — самое время для решающих шагов.",
    "Доброе утро, команда!",
    "Доброе утро! Пятница — доводим начатое до результата.",
    "Доброе утро! Даже в выходной работа на результат продолжается.",
    "Доброе утро! Воскресенье — время собраться с силами перед новой неделей.",
]
MOTTOS = [
    "Каждое восстановленное право — это чья-то сохранённая работа, зарплата и уверенность в завтрашнем дне.",
    "Работодатель рассчитывает, что работник устанет и отступит. Наша работа — сделать так, чтобы этого не произошло.",
    "Хорошо подготовленное заседание выигрывается ещё до его начала.",
    "Средний заработок за вынужденный прогул растёт каждый день — время работает на наших доверителей.",
    "Закон на стороне того, кто умеет его применить. Применяем.",
    "Сильная позиция складывается из точных расчётов, вовремя раскрытых доказательств и неукоснительных сроков.",
    "Каждый документ, поданный сегодня, приближает день, когда деньги поступят доверителю.",
    "Решение суда — не конец пути: доводим дело до исполнения.",
    "Мелочей в процессе нет: срок, протокол, ходатайство — всё работает на результат.",
    "За каждой цифрой в этой сводке — человек, который нам доверился.",
    "Трудовое право защищает слабую сторону, а мы делаем эту защиту реальной.",
    "Спокойствие, точность и настойчивость — три качества, которые выигрывают трудовые споры.",
    "Сегодняшняя аккуратность — завтрашний исполнительный лист.",
    "Компенсация по ст. 236 ТК РФ начисляется каждый день — задержка зарплаты обходится работодателю всё дороже.",
]


def _plural(n, forms):
    n = abs(int(n)) % 100
    if 11 <= n <= 19:
        return forms[2]
    return forms[0] if n % 10 == 1 else forms[1] if 2 <= n % 10 <= 4 else forms[2]


def _history(db):
    try:
        return json.loads(db.get_setting("money_daily", "{}") or "{}")
    except ValueError:
        return {}


def record_day(db, aw, pl, today=None):
    """Суммы на сегодня — для «рост за сутки / за месяц» (хранится 400 дней)."""
    today = today or date.today()
    h = _history(db)
    h[today.isoformat()] = [round(aw, 2), round(pl, 2)]
    keep = (today - timedelta(days=400)).isoformat()
    h = {k: v for k, v in h.items() if k >= keep}
    db.set_setting("money_daily", json.dumps(h, sort_keys=True))
    return h


def _before(h, today, days):
    """Последняя запись не позднее чем за days дней до сегодня."""
    lim = (today - timedelta(days=days)).isoformat()
    keys = [k for k in h if k <= lim]
    return h[max(keys)] if keys else None


def greeting_text(db, today=None):
    from . import calc236 as C
    today = today or date.today()
    t = C.totals(db, today)
    aw, pl = sum(t["awarded"].values()), sum(t["planned"].values())
    h = record_day(db, aw, pl, today)
    lines = [f"☀️ <b>{OPENINGS[today.weekday()]}</b>",
             f"Сегодня {WEEKDAYS[today.weekday()]}, {today.day} {MONTHS[today.month - 1]}."]
    if aw or pl:
        lines.append("")
        lines.append(f"🏆 Уже взыскано по решениям: <b>{C.money(aw)}</b>")
        if aw:
            lines.append(f"    {e(C.breakdown(t['awarded']))}")
        prev_m = _before(h, today, 30)
        if prev_m and aw > prev_m[0]:
            lines.append(f"    за последние 30 дней: +{C.money(aw - prev_m[0])} 💪")
        lines.append(f"🎯 В работе к взысканию: <b>{C.money(pl)}</b>")
        if pl:
            lines.append(f"    {e(C.breakdown(t['planned']))}")
        prev_d = _before(h, today, 1)
        if prev_d and pl > prev_d[1]:
            lines.append(f"    за сутки требования выросли на {C.money(pl - prev_d[1])} — средний заработок и проценты "
                         "начисляются каждый день")
        n_cases = len([1 for v in t["cases"].values() if v["planned"]])
        if n_cases:
            lines.append(f"    дел с требованиями к взысканию: {n_cases}")
    else:
        lines.append("")
        lines.append("Суммы по делам пока не внесены — заполните вкладку «Суммы» в карточках дел, и здесь появятся "
                     "взысканные и планируемые к взысканию суммы.")
    try:
        hearings = _hearings(db, today)
        if hearings:
            lines.append("")
            lines.append(f"⚖️ Сегодня {hearings} {_plural(hearings, ('заседание', 'заседания', 'заседаний'))} — удачи в процессе!")
    except Exception:  # noqa
        pass
    lines.append("")
    lines.append(f"<i>{e(MOTTOS[today.toordinal() % len(MOTTOS)])}</i>")
    return "\n".join(lines)


def _hearings(db, today):
    n = 0
    for c in db.cases():
        nh = c["next_hearing"] or ""
        if nh.startswith(today.isoformat()) and (c["state"] or "") != "Архив":
            n += 1
    return n


def broadcast(api, db, log=lambda t: None):
    if db.get_setting("tg_greeting", "1") != "1":
        return
    text = greeting_text(db)
    for chat_id in db.tg_recipients():
        try:
            api.send(chat_id, text)
        except Exception as ex:  # noqa
            log(f"Не удалось отправить приветствие в {chat_id}: {ex}")
