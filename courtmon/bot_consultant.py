"""Команда бота /kp — поиск в СПС КонсультантПлюс (владелец и коллеги; доверителям недоступна)."""
import html

LIMIT = 5
QUOTE_LEN = 350


def _mark(text, marks):
    """Фрагмент с выделением найденных слов (HTML Telegram), не длиннее QUOTE_LEN знаков."""
    out, pos = [], 0
    for b, e in sorted(m for m in marks if 0 <= m[0] < m[1] <= len(text)):
        if b < pos:
            continue
        out.append(html.escape(text[pos:b])); out.append(f"<b>{html.escape(text[b:e])}</b>")
        pos = e
    out.append(html.escape(text[pos:]))
    s = "".join(out)
    if len(text) > QUOTE_LEN:                       # укорачиваем по исходному тексту, чтобы не разрезать разметку
        first = min((b for b, _e in marks), default=0)
        start = max(0, first - 120)
        cut = text[start:start + QUOTE_LEN]
        sub = [(b - start, e - start) for b, e in marks if b >= start and e <= start + QUOTE_LEN]
        s = ("…" if start else "") + _mark(cut, sub) + "…"
    return s


SECTION_WORDS = {"закон": "law", "законодательство": "law", "суд": "court", "практика": "court",
                 "адм": "admin", "консультации": "consult", "конс": "consult", "формы": "forms", "форма": "forms"}


def split_section(query):
    """«/kp практика сверхурочная работа» → ('court', 'сверхурочная работа')."""
    head, _, rest = (query or "").strip().partition(" ")
    sec = SECTION_WORDS.get(head.lower().rstrip(":"))
    return (sec, rest.strip()) if sec and rest.strip() else ("all", (query or "").strip())


def search_text(db, query):
    from . import consultant as C
    query = (query or "").strip()
    if not query:
        return ("Поиск в КонсультантПлюс: <code>/kp текст запроса</code>\nНапример: <code>/kp ст. 236 ТК РФ</code>. "
                "Раздел — первым словом: <code>/kp практика сверхурочная работа</code> (также закон, консультации, "
                "формы). Ответьте на это сообщение текстом запроса.")
    section, query = split_section(query)
    try:
        docs, source = C.search_any(db, query, section=section, limit=LIMIT)
    except C.ConsultantError as ex:
        return f"КонсультантПлюс: {html.escape(str(ex))}"
    if not docs:
        return f"КонсультантПлюс: по запросу «{html.escape(query)}» ничего не найдено."
    lines = [f"<b>КонсультантПлюс: «{html.escape(query)}»</b>"
             + (" <i>(флешка, без интернета)</i>" if source == "local" else "")]
    for i, d in enumerate(docs, 1):
        lines.append("")
        if d.kind:
            lines.append(f"<i>{html.escape(d.kind)}</i>")
        name = html.escape(d.name)
        lines.append(f"{i}. <a href=\"{html.escape(d.link)}\">{name}</a>" if d.link else f"{i}. {name}")
        if d.edition:
            lines.append(f"<i>{html.escape(d.edition)}</i>")
        if d.status:
            lines.append(f"⚠️ {html.escape(d.status)}")
        if d.annotation.get("Решение"):
            lines.append("Решение: " + html.escape(d.annotation["Решение"][:400]))
        if d.quotes:
            q = d.quotes[0]
            lines.append(_mark(q.text, q.marks))
    return "\n".join(lines)
