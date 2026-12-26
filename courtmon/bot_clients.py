"""Доступ доверителей к сведениям о своих делах через Telegram-бот.

Владелец выдаёт доверителю одноразовый код (/invite_client Фамилия или кнопка в настройках программы); после
«/start КОД» доверитель видит только дела, где он указан доверителем: номер, суд, судья, состояние, ближайшее
заседание (время и зал), последние события движения дела, результат и ссылку на карточку на сайте суда.
Внутренние сведения (примечания, журнал программы, сроки, группы, сведения о других доверителях) не показываются.
Об изменениях по своим делам (новые события, заседания, судебные акты, результат) доверитель получает уведомления,
если их не отключил владелец (Настройки → «Уведомлять доверителей»)."""
from .bot_views import e, fmt_dt, msk_now, result_text, venue
from .groups import client_key

CLIENT_KINDS = {"Новое событие", "Назначено заседание", "Изменено событие", "Дата заседания", "Судебный акт",
                "Состояние дела", "Результат рассмотрения", "Судья", "Исполнительный лист", "Удалено событие"}

HELP = """<b>Сведения о ваших судебных делах</b>

/cases — ваши дела
/hearings — ближайшие судебные заседания
Можно просто написать номер дела или название суда.

Сведения берутся с официальных сайтов судов и обновляются несколько раз в день. По вопросам о деле обращайтесь
к вашему представителю."""


def matches(case_client, bound):
    a, b = client_key(case_client), client_key(bound)
    return bool(a and b) and (a == b or a.startswith(b + " ") or b.startswith(a + " "))


def cases_of(db, bound):
    return [c for c in db.cases() if (c["state"] or "") != "Архив" and matches(c["client"], bound)]


def case_line(c):
    when = f" · заседание {fmt_dt(c['next_hearing'])}" if c["next_hearing"] else ""
    return f"№ {e((c['number'] or c['uid'] or '').split('~')[0].strip())} — {e(c['court_name'] or '')}{e(when)}"


def case_text(db, c):
    """Карточка дела для доверителя — только сведения с сайта суда."""
    lines = [f"<b>Дело № {e((c['number'] or c['uid'] or 'без номера').split('~')[0].strip())}</b>",
             e(c["court_name"] or "")]
    if c["instance"]:
        lines.append(f"Инстанция: {e(c['instance'])}")
    if c["judge"]:
        lines.append(f"Судья: {e(c['judge'])}")
    lines.append(f"Состояние: {e(c['state'] or '—')}")
    if c["next_hearing"]:
        lines.append(f"Ближайшее заседание: <b>{e(fmt_dt(c['next_hearing']))}</b>")
        try:
            v = venue(db, c)
            if v:
                lines.append(v)
        except Exception:  # noqa
            pass
    r = result_text(c)
    if r:
        lines.append(r)
    try:                                     # только сведения сайта суда о выданном (направленном) листе
        from . import writs as WR
        site = [w for w in WR.site_writs(c) if w["kind"] == "main"]
        if site:
            w = site[-1]
            lines.append("Исполнительный лист: " + e(", ".join(x for x in (f"выдан {w['issued']}" if w["issued"] else "выдан",
                                                                          w["status"]) if x)))
    except Exception:  # noqa
        pass
    today = msk_now().strftime("%Y-%m-%d")
    evs = [x for x in db.events(c["id"]) if "-".join(reversed((x["event_date"] or "").split("."))) <= today]
    if evs:
        lines.append("\n<b>Последние события</b>")
        for x in evs[-6:]:
            lines.append(f"{e(x['event_date'] or '')} — {e(x['name'] or '')}" + (f": {e(x['result'])}" if x["result"] else ""))
    if c["url"]:
        lines.append(f'\n<a href="{e(c["url"])}">Карточка дела на сайте суда</a>')
    return "\n".join(lines)


def buttons(cases):
    return [[{"text": f"{(c['number'] or c['uid'] or 'дело').split('~')[0].strip()[:28]} — "
                      f"{(c['court_name'] or '')[:30]}", "callback_data": f"cl:{c['id']}"}] for c in cases[:30]]


def handle(bot, chat, user, cmd, arg, text):
    """Команды доверителя. Возвращает True, если сообщение обработано."""
    cid, bound = chat["id"], user["client"] or ""
    if chat["type"] != "private":
        return True
    mine = cases_of(bot.db, bound)
    if cmd in ("start", "help"):
        bot.api.send(cid, HELP)
        return True
    if cmd in ("cases", "case", "find") or (not cmd and not text.strip()):
        if not mine:
            bot.api.send(cid, "Дел пока нет. Если вы ожидаете сведения о деле, сообщите об этом представителю.")
        else:
            bot.api.send(cid, "<b>Ваши дела</b>\n" + "\n".join(case_line(c) for c in mine), buttons=buttons(mine))
        return True
    if cmd == "hearings":
        hs = sorted([c for c in mine if c["next_hearing"]], key=lambda c: c["next_hearing"])
        bot.api.send(cid, "<b>Ближайшие заседания</b>\n" + "\n".join(case_line(c) for c in hs) if hs
                     else "Назначенных заседаний по вашим делам нет.", buttons=buttons(hs) if hs else None)
        return True
    if cmd:
        bot.api.send(cid, "Доступны команды /cases и /hearings.")
        return True
    q = text.lower().replace(" ", "")
    hits = [c for c in mine if q in (c["number"] or "").lower().replace(" ", "") or q in (c["uid"] or "").lower()
            or q in (c["court_name"] or "").lower().replace(" ", "")]
    if len(hits) == 1:
        bot.api.send(cid, case_text(bot.db, hits[0]))
    else:
        rows = hits or mine
        bot.api.send(cid, ("Найдено дел: %d" % len(hits)) if hits else "Выберите дело:", buttons=buttons(rows) or None)
    return True


def on_callback(bot, chat, user, kind, val):
    if kind != "cl":
        return
    c = bot.db.case(int(val))
    if c is None or not matches(c["client"], user["client"] or ""):
        return bot.api.send(chat["id"], "Дело не найдено.")
    bot.api.send(chat["id"], case_text(bot.db, c))


def notify(api, db, items, log=lambda t: None, *, send_one=None):
    """Уведомления доверителям об изменениях по их делам. items — [(case_id, вид, текст)]."""
    if db.get_setting("tg_client_notify", "1") != "1":
        return
    clients = [u for u in db.tg_clients() if not u["muted"] and u["client"]]
    if not clients:
        return
    by_case = {}
    for cid, kind, text in items:
        if cid and kind in CLIENT_KINDS:
            by_case.setdefault(cid, []).append(text)
    for u in clients:
        lines = []
        for cid, texts in by_case.items():
            c = db.case(cid)
            if c and matches(c["client"], u["client"]):
                lines.append(f"<b>{case_line(c)}</b>")
                lines += [f"– {e(t)}" for t in texts[:8]]
        if lines:
            try:
                text = "<b>Изменения по вашим делам</b>\n" + "\n".join(lines)
                if send_one is None:
                    api.send(u["user_id"], text)
                elif not send_one(u["user_id"], text):
                    return
            except Exception as ex:  # noqa
                log(f"Не удалось отправить уведомление доверителю {u['user_id']}: {ex}")
