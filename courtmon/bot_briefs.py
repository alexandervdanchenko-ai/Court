"""Сводки «Анализ дела.md» в Telegram-боте — для владельца и коллег (в личном чате).

/brief — дела, по которым подготовлена сводка (сначала с ближайшими заседаниями);
/brief текст — сводка по делу (номер, УИД, доверитель, суд); в карточке дела — кнопка «Анализ дела».
Сводка приходит текстом (без служебного реестра) и файлом .md. Доверителям сводки не показываются."""
import re
from datetime import datetime

from . import casebrief as CB
from .bot_views import e, fmt_dt, search_cases

TEXT_LIMIT = 11000       # дальше — только файлом (не более трёх сообщений)


def _num(c):
    return (c["number"] or c["uid"] or "без номера").split("~")[0].strip()


def with_briefs(db):
    out = []
    for c in db.cases():
        p = CB.existing_brief(c)
        if p is not None:
            out.append((c, p))
    far = "9999"
    out.sort(key=lambda x: ((x[0]["next_hearing"] or far) if (x[0]["next_hearing"] or "") >= datetime.now().strftime("%Y-%m-%d") else far,
                            -x[1].stat().st_mtime))
    return out


def md_to_html(md):
    """Markdown сводки → разметка Telegram (HTML): заголовки и **полужирный** — жирным, `код` — моноширинным,
    маркеры списков — «•»; таблицы остаются строками."""
    out = []
    for line in md.splitlines():
        h = re.match(r"^\s{0,3}#{1,6}\s+(.*)$", line)
        t = e(h.group(1) if h else line)
        t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
        t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", t)
        t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
        t = re.sub(r"^(\s*)[-*]\s+", r"\1• ", t)
        if re.fullmatch(r"\s*\|?[\s:|-]+\|?\s*", line) and "-" in line:
            continue                                   # разделитель таблицы
        out.append(f"<b>{t}</b>" if h else t)
    text = "\n".join(out)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def list_text(db):
    items = with_briefs(db)
    if not items:
        return ("Сводок пока нет. Сводка «Анализ дела.md» готовится в программе (меню дела → «Анализ дела (Markdown, ИИ)», "
                "кнопка помощника «Сводки к заседаниям») или в Claude Desktop."), None
    lines = [f"<b>Сводки по делам</b> ({len(items)})"]
    rows = []
    for c, p in items[:30]:
        when = f" · заседание {fmt_dt(c['next_hearing'])}" if c["next_hearing"] else ""
        upd = datetime.fromtimestamp(p.stat().st_mtime).strftime("%d.%m.%Y")
        lines.append(f"• № {e(_num(c))} — {e(c['client'] or '')}{e(when)} (сводка от {upd})")
        rows.append([{"text": f"{_num(c)[:24]} — {(c['client'] or '')[:24]}", "callback_data": f"br:{c['id']}"}])
    lines.append("\nПо делу: /brief номер или фамилия доверителя.")
    return "\n".join(lines), rows


def send(api, db, chat_id, c):
    p = CB.existing_brief(c)
    if p is None:
        return api.send(chat_id, f"По делу № {e(_num(c))} сводка ещё не подготовлена.")
    body, reg = CB.split(p.read_text(encoding="utf-8", errors="replace"))
    upd = datetime.fromtimestamp(p.stat().st_mtime).strftime("%d.%m.%Y %H:%M")
    head = (f"<b>Анализ дела № {e(_num(c))}</b>\n{e(c['client'] or '')} · {e(c['court_name'] or '')}\n"
            f"Сводка от {upd}; проанализировано файлов: {len(reg)}\n")
    html = md_to_html(body)
    if len(html) > TEXT_LIMIT:
        cut = html[:TEXT_LIMIT].rsplit("\n", 1)[0]
        html = re.sub(r"<(b|i|code)>[^<]*$", "", cut) + "\n\n… полный текст — в файле ниже."
    api.send(chat_id, head + "\n" + html)
    safe = re.sub(r'[\\/:*?"<>|]', "_", _num(c))
    fname = f"Анализ дела {safe}.md"
    api.document(chat_id, p.read_bytes(), fname, caption=f"Сводка по делу № {_num(c)} (Markdown)")


def plan_text(db, c):
    from . import plan as PL
    rows = PL.items(db, c["id"])
    head = (f"<b>План к заседанию — № {e(_num(c))}</b>\n{e(c['client'] or '')} · {e(c['court_name'] or '')}\n"
            f"Ближайшее заседание: <b>{e(PL.fmt(c['next_hearing'])) if c['next_hearing'] else 'не назначено'}</b>")
    if not rows:
        return head + "\n\nПлан пуст. Он заполняется при анализе материалов дела (ИИ-помощник, Claude Desktop) " \
                      "или вручную в программе: меню дела → «План к заседанию»."
    return head + "\n\n" + "\n".join(PL.text_lines(rows, e))


def plan_buttons(db, c):
    from . import plan as PL
    rows = [[{"text": ("↩ " if r["done"] else "✅ ") + r["text"][:40], "callback_data": f"pd:{r['id']}"}]
            for r in PL.items(db, c["id"])[:20]]
    if CB.existing_brief(c) is not None:
        rows.append([{"text": "Анализ дела (сводка)", "callback_data": f"br:{c['id']}"}])
    return rows or None


def plan_all_text(db, days=7):
    from . import plan as PL
    up = PL.upcoming(db, days)
    if not up:
        return f"Невыполненных пунктов плана по заседаниям ближайших {days} дней нет.", None
    lines = [f"<b>Подготовка к заседаниям ({days} дн.)</b>"]
    rows = []
    for c, items in up:
        lines.append(f"\n<b>{e(fmt_dt(c['next_hearing']))} — № {e(_num(c))}</b> ({e(c['client'] or '')})")
        lines += PL.text_lines(items, e)
        rows.append([{"text": f"{_num(c)[:24]} — {(c['client'] or '')[:24]}", "callback_data": f"pl:{c['id']}"}])
    return "\n".join(lines), rows


def summary_lines(db, days=2):
    """Для утренней сводки: невыполненные пункты плана по заседаниям сегодня и завтра."""
    from . import plan as PL
    out = []
    for c, items in PL.upcoming(db, days - 1):
        out.append(f"<b>{e(fmt_dt(c['next_hearing']))} — № {e(_num(c))}</b>")
        out += PL.text_lines(items[:8], e)
        if len(items) > 8:
            out.append(f"… ещё {len(items) - 8} — /plan")
    return out


def handle_plan(bot, chat, cid, arg):
    if chat.get("type") != "private":
        return bot.api.send(cid, "План к заседанию показывается только в личном чате с ботом.")
    if not arg:
        text, rows = plan_all_text(bot.db)
        return bot.api.send(cid, text, buttons=rows)
    found = search_cases(bot.db, arg)
    if len(found) == 1:
        return bot.api.send(cid, plan_text(bot.db, found[0]), buttons=plan_buttons(bot.db, found[0]))
    if not found:
        return bot.api.send(cid, f"Дел по запросу «{e(arg)}» не найдено.")
    rows = [[{"text": f"{_num(c)[:24]} — {(c['client'] or '')[:24]}", "callback_data": f"pl:{c['id']}"}] for c in found[:20]]
    bot.api.send(cid, "Выберите дело:", buttons=rows)


def handle(bot, chat, cid, arg):
    if chat.get("type") != "private":
        return bot.api.send(cid, "Сводки по делам показываются только в личном чате с ботом.")
    if not arg:
        text, rows = list_text(bot.db)
        return bot.api.send(cid, text, buttons=rows)
    found = search_cases(bot.db, arg)
    with_b = [c for c in found if CB.existing_brief(c) is not None]
    if len(with_b) == 1:
        return send(bot.api, bot.db, cid, with_b[0])
    if not with_b:
        return bot.api.send(cid, f"Сводок по запросу «{e(arg)}» нет" + (f" (дел найдено: {len(found)})." if found else "."))
    rows = [[{"text": f"{_num(c)[:24]} — {(c['client'] or '')[:24]}", "callback_data": f"br:{c['id']}"}] for c in with_b[:20]]
    bot.api.send(cid, f"Найдено сводок: {len(with_b)}. Выберите дело:", buttons=rows)


def writs_text(db):
    """/writs — исполнительные листы, требующие внимания."""
    from . import writs as WR
    items = WR.overview(db)
    if not items:
        return "Исполнительных листов, требующих внимания, нет.", None
    titles = {"delayed": "Задержка выдачи (можно писать обращение)", "need_request": "Акт вступил в силу — лист не запрошен",
              "requested": "Запрошены, ждём выдачи"}
    lines, rows = ["<b>Исполнительные листы</b>"], []
    for st_key in ("delayed", "need_request", "requested"):
        part = [(c, st) for c, st in items if st["state"] == st_key]
        if not part:
            continue
        lines.append(f"\n<b>{titles[st_key]}</b> ({len(part)})")
        for c, st in part[:15]:
            lines.append(f"• № {e(_num(c))} — {e(c['client'] or '')}: {e(st['detail'])}")
            rows.append([{"text": f"{_num(c)[:24]} — {(c['client'] or '')[:24]}", "callback_data": f"cs:{c['id']}"}])
    return "\n".join(lines), rows[:20]
