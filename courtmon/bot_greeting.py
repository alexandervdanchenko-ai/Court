"""Ежедневное сообщение команде в Telegram с суммами: «Осталось получить» (взыскано по решениям − получено) и
«Заявлено к взысканию», рост за сутки. Без приветствия и мотивационных фраз.

Отправляется перед утренней сводкой всем получателям уведомлений (личные чаты и группа команды; доверителям — нет),
по команде /money и по команде из программы. Включается и выключается в настройках.
"""
import json
from datetime import date, datetime, timedelta
from html import escape as e

MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября",
          "декабря"]


def _history(db):
    try:
        return json.loads(db.get_setting("money_daily", "{}") or "{}")
    except ValueError:
        return {}


def record_day(db, aw, pl, today=None, got=0.0):
    """Суммы на сегодня — для «рост за сутки / за месяц» (хранится 400 дней): [взыскано, заявлено, получено]."""
    today = today or date.today()
    h = _history(db)
    h[today.isoformat()] = [round(aw, 2), round(pl, 2), round(got, 2)]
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
    """Ежедневная сводка сумм (без приветствия и мотивационной фразы). Первая строка — «Осталось получить» и
    «Заявлено к взысканию»: она видна в уведомлении Telegram."""
    from . import calc236 as C
    today = today or date.today()
    t = C.totals(db, today)
    aw, pl = sum(t["awarded"].values()), sum(t["planned"].values())
    got = t.get("received") or 0.0
    left = t.get("remaining", max(aw - got, 0)) or 0.0
    h = record_day(db, aw, pl, today, got)
    prev_d = _before(h, today, 1)
    grow = pl - prev_d[1] if prev_d and pl > prev_d[1] else 0
    if not (aw or pl or got):
        return ("💰 <b>Суммы по делам не внесены</b>\n"
                "Заполните вкладку «Суммы» в карточках дел — здесь появятся суммы «Осталось получить» и "
                "«Заявлено к взысканию».")
    lines = [f"💰 <b>Осталось получить {C.money(left)} · заявлено к взысканию {C.money(pl)}</b>"
             + (f" (+{C.money(grow)} за сутки)" if grow else ""),
             f"на {today.day} {MONTHS[today.month - 1]} {today.year} г."]
    lines.append("")
    n_left = len([1 for v in t["cases"].values() if v.get("remaining")])
    lines.append(f"✅ Осталось получить по решениям: <b>{C.money(left)}</b>"
                 + (f" (дел: {n_left})" if n_left else ""))
    if aw or got:
        lines.append(f"    взыскано {C.money(aw)}, получено {C.money(got)}")
    lines.append(f"🎯 Заявлено к взысканию: <b>{C.money(pl)}</b>")
    if pl:
        lines.append(f"    {e(C.breakdown(t['planned']))}")
        n_cases = len([1 for v in t["cases"].values() if v.get("planned")])
        if n_cases:
            lines.append(f"    дел с заявленными требованиями: {n_cases}")
    if grow:
        lines.append(f"    за сутки +{C.money(grow)} — средний заработок и проценты по ст. 236 ТК РФ начисляются "
                     "каждый день")
    return "\n".join(lines)


def broadcast(api, db, log=lambda t: None, force=False):
    """Разослать сообщение с суммами получателям уведомлений. force — по команде из программы (даже если
    ежедневное сообщение выключено в настройках). Возвращает число чатов, куда сообщение доставлено."""
    if not force and db.get_setting("tg_greeting", "1") != "1":
        return 0
    text = greeting_text(db)
    n = 0
    for chat_id in db.tg_recipients():
        try:
            api.send(chat_id, text)
            n += 1
        except Exception as ex:  # noqa
            log(f"Не удалось отправить сообщение с суммами в {chat_id}: {ex}")
    return n
