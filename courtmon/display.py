"""Краткие формы для реестра и бота: стороны (только фамилии истца и ответчика), вид дела, цвета УИД."""
import colorsys
import hashlib
import re
from collections import Counter

SHORT_CATEGORY = {
    "Гражданское дело (ГПК РФ)": "ГПК",
    "Административное дело (КАС РФ)": "КАС",
    "Уголовное дело (УПК РФ)": "УПК",
    "Материал по УПК РФ": "УПК",
    "Дело об административном правонарушении (КоАП РФ)": "КоАП",
}

FIRST_SIDE = ("ИСТЕЦ", "ЗАЯВИТЕЛЬ", "АДМИНИСТРАТИВНЫЙ ИСТЕЦ", "ЛИЦО", "Ф.И.О. ЛИЦА", "ПРИВЛЕКАЕМОЕ ЛИЦО", "ПОДСУДИМЫЙ", "ОСУЖДЕННЫЙ", "ОСУЖДЁННЫЙ",
              "ВЗЫСКАТЕЛЬ", "КРЕДИТОР")
SECOND_SIDE = ("ОТВЕТЧИК", "АДМИНИСТРАТИВНЫЙ ОТВЕТЧИК", "ДОЛЖНИК")
# лица, в отношении которых ведётся производство (уголовные дела, материалы, КоАП)
PERSON_ROLES = ("ЛИЦО", "Ф.И.О. ЛИЦА", "ПРИВЛЕКАЕМОЕ ЛИЦО", "ПОДСУДИМ", "ОСУЖД", "ОБВИНЯЕМ")
ORG_RE = re.compile(r"\b(ООО|АО|ПАО|ЗАО|ОАО|НАО|ГУП|МУП|ФГУП|ГБУ|ГКУ|МБУ|МКУ|ФГБУ|ФКУ|ГУ|АНО|НКО|ТСЖ|СНТ|ОСФР|ИФНС|УФНС|"
                    r"ГИТ|ФССП|МВД|УМВД|ОМВД|ГУ МВД|прокурат\w*|администрац\w*|департамент\w*|министерств\w*|"
                    r"управлени\w*|инспекци\w*|фонд\w*|банк\w*)\b", re.I)


def short_category(cat):
    return SHORT_CATEGORY.get(cat or "", cat or "")


def short_name(name):
    """«Иванов Иван Иванович» -> «Иванов»; «ИП Петров Пётр Петрович» -> «ИП Петров»;
    организации — наименование без кавычек-«ёлочек» и лишних слов."""
    n = re.sub(r"\s*\(.*?\)\s*", " ", name or "").strip(" ,.;")
    n = n.replace("«", "").replace("»", "").replace('"', "").strip()
    if not n:
        return ""
    if ORG_RE.search(n) or ORG_FORM_FULL.search(n):
        return short_org(re.sub(r"\s+", " ", n))[:40]
    words = n.split()
    if words[0].upper() in ("ИП", "ИНДИВИДУАЛЬНЫЙ"):
        if words[0].upper() == "ИНДИВИДУАЛЬНЫЙ" and len(words) > 2:
            return "ИП " + words[2]
        return "ИП " + (words[1] if len(words) > 1 else "")
    return words[0]


# сведения о лице скрыты на сайте суда («Информация скрыта», обезличивание)
HIDDEN_RE = re.compile(r"скрыт|обезлич|деперсонал|не\s+публику|^[\s*.\-–—_хХxX]*$", re.I)


def _split_roles(parties, keep_hidden=True):
    """«Истец: А; Ответчик: Б; Представитель: В» -> [(роль, наименование), ...]."""
    if not keep_hidden:
        return [(r, n) for r, n in _split_roles(parties) if not HIDDEN_RE.search(n)]
    out = []
    for part in re.split(r"\s*;\s*|\n", parties or ""):
        m = re.match(r"^\s*([А-ЯЁа-яё().,\s/\-]+?)\s*:\s*(.+)$", part)
        if m:
            out.append((m.group(1).upper().replace("Ё", "Е").strip(), m.group(2).strip()))
    return out


def participant_count_summary(parties):
    """Краткий счётчик опубликованных строк, а не идентификаторов людей: без списка имён."""
    return _participant_count_rows(_split_roles(parties))


def _participant_count_rows(rows):
    if not rows:
        return ""
    counts = Counter()
    for role, _name in rows:
        if role.startswith(("ИСТЕЦ", "ЗАЯВИТЕЛЬ", "АДМИНИСТРАТИВНЫЙ ИСТЕЦ", "КРЕДИТОР", "ВЗЫСКАТЕЛЬ")):
            counts["Истцы/заявители"] += 1
        elif role.startswith(SECOND_SIDE):
            counts["Ответчики/должники"] += 1
        elif role.startswith(("ТРЕТЬ", "ЗАИНТЕРЕС")):
            counts["Третьи/заинтересованные"] += 1
        else:
            counts["Иные"] += 1
    return " · ".join(f"{r}: {counts[r]}" for r in ("Истцы/заявители", "Ответчики/должники",
                                                    "Третьи/заинтересованные", "Иные") if counts[r])


def short_parties(parties):
    """Только фамилии (наименования) истца и ответчика: «Иванов — ИП Петров».
    Представители, третьи лица, прокурор и т. п. не показываются."""
    if not parties:
        return ""
    raw_roles = _split_roles(parties)
    if len(raw_roles) > 6:
        return _participant_count_rows(raw_roles)
    roles = [(r, n) for r, n in raw_roles if not HIDDEN_RE.search(n)]
    if roles:
        first = [short_name(n) for r, n in roles if any(r.startswith(x.replace("Ё", "Е")) for x in FIRST_SIDE)]
        second = [short_name(n) for r, n in roles if any(r.startswith(x) for x in SECOND_SIDE)]
        # Два одноимённых лица не превращаются в одного участника даже в краткой строке реестра.
        if len(set(first)) != len(first) or len(set(second)) != len(second):
            return _participant_count_rows(raw_roles)
        first = list(dict.fromkeys(x for x in first if x))
        second = list(dict.fromkeys(x for x in second if x))
        if first or second:
            return ", ".join(first) + (" — " + ", ".join(second) if second else "")
    if not roles and raw_roles:
        return "стороны скрыты"
    # свободная запись вида «Иванов И.И. к ООО «Ромашка» о взыскании…»
    m = re.match(r"^(.+?)\s+к\s+(.+?)(?:\s+о\s+.*)?$", parties.strip())
    if m:
        return f"{short_name(m.group(1))} — {short_name(m.group(2))}"
    return parties.strip()[:60]


def uid_color(uid):
    """Пастельный цвет для УИД: одинаковый УИД — одинаковый цвет; оттенки распределены по кругу,
    насыщенность и яркость подобраны так, чтобы текст оставался хорошо читаемым."""
    h = int(hashlib.md5((uid or "").encode()).hexdigest()[:8], 16)
    hue = (h % 360) / 360.0
    light = 0.86 + ((h >> 9) % 5) * 0.015      # 0.86–0.92
    sat = 0.45 + ((h >> 13) % 4) * 0.08         # 0.45–0.69
    r, g, b = colorsys.hls_to_rgb(hue, light, sat)
    return "#{:02X}{:02X}{:02X}".format(int(r * 255), int(g * 255), int(b * 255))


def pastel(i):
    """i-й пастельный цвет: оттенки идут через «золотое сечение», поэтому соседние группы заметно различаются."""
    hue = (0.13 + i * 0.6180339887) % 1.0
    light = (0.88, 0.85, 0.91)[i % 3]
    r, g, b = colorsys.hls_to_rgb(hue, light, 0.62)
    return "#{:02X}{:02X}{:02X}".format(int(r * 255), int(g * 255), int(b * 255))


def natural_key(s):
    """Естественный порядок номеров: 2-240/2026 раньше 2-1370/2026."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s or "")]


def initials(name):
    """«Аникушина Мария Владимировна» -> «Аникушина М.В.»; организации и уже сокращённые — без изменений."""
    n = re.sub(r"\s+", " ", (name or "").replace("«", "").replace("»", "").replace('"', "")).strip()
    if not n or ORG_RE.search(n):
        return n
    w = n.split(" ")
    if len(w) >= 2 and all(x.isupper() and x.isalpha() for x in w[:3]):
        w = [x.capitalize() for x in w]      # «ИВАНОВ ИВАН ИВАНОВИЧ» (так пишут сайты ВС РФ и КС РФ)
    prefix = ""
    if w[0].upper() == "ИП":
        prefix, w = "ИП ", w[1:]
    if len(w) >= 2 and all(re.match(r"^[А-ЯЁA-Z][а-яёa-z\-]+$", x) for x in w[:3]):
        return prefix + w[0] + " " + "".join(x[0] + "." for x in w[1:3])
    return prefix + " ".join(w)


ORG_FORM_FULL = re.compile(r"(?i)(?<![а-яё])(?:общество с ограниченной ответственностью|непубличное акционерное общество|"
                           r"публичное акционерное общество|закрытое акционерное общество|открытое акционерное общество|"
                           r"акционерное общество)(?![а-яё])")
ORG_FORM_ABBR = re.compile(r"(?<![А-ЯЁA-Zа-яё])(?:ООО|ОАО|ЗАО|ПАО|НАО|АО)(?![А-ЯЁA-Zа-яё])")


def short_org(name):
    """Наименование без организационно-правовой формы коммерческих организаций (ООО, АО, ПАО, ЗАО, ОАО, НАО):
    «ООО «Ромашка»» -> «Ромашка». Только для показа в программе, боте и календаре — в документах наименование
    указывается полностью."""
    src = (name or "").strip()
    out = ORG_FORM_ABBR.sub(" ", ORG_FORM_FULL.sub(" ", src))
    parts = []
    for part in out.split(","):
        part = re.sub(r"\s+", " ", part).strip()
        m = re.fullmatch(r"[«\"“](.+)[»\"”]", part)
        if m and not re.search(r"[«»\"“”]", m.group(1)):
            part = m.group(1).strip()
        if part:
            parts.append(part)
    return ", ".join(parts) or src


def defendant(parties):
    """Ответчик (административный ответчик, должник) в краткой форме без ООО, АО и т. п.; для уголовных дел и
    материалов — лицо."""
    return short_org(_defendant(parties))


def _defendant(parties):
    roles = _split_roles(parties, keep_hidden=False)
    second = [initials(n) for r, n in roles if any(r.startswith(x) for x in SECOND_SIDE)]
    if second:
        return ", ".join(dict.fromkeys(second))
    persons = [initials(re.sub(r"\s*\(.*?\)", "", n)) for r, n in roles if r.startswith(PERSON_ROLES)]
    if persons:
        return ", ".join(dict.fromkeys(persons))
    m = re.match(r"^.+?\s+к\s+(.+?)(?:\s+о\s+.*)?$", (parties or "").strip())
    return initials(m.group(1)) if m else ""


def court_short(name):
    n = name or ""
    for a, b in (("Верховный Суд Российской Федерации", "ВС РФ"), ("Конституционный Суд Российской Федерации", "КС РФ"),
                 ("районный суд г. Москвы", "райсуд"), ("городской суд Московской области", "горсуд МО"),
                 ("районный суд Московской области", "райсуд МО"), ("Московский областной суд", "Мособлсуд"),
                 ("Московский городской суд", "Мосгорсуд"), ("кассационный суд общей юрисдикции", "КСОЮ"),
                 ("Первый ", "1-й "), ("Второй ", "2-й ")):
        n = n.replace(a, b)
    return n.strip()
