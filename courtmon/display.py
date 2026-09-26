"""Краткие формы для реестра и бота: стороны (только фамилии истца и ответчика), вид дела, цвета УИД."""
import colorsys
import hashlib
import re

SHORT_CATEGORY = {
    "Гражданское дело (ГПК РФ)": "ГПК",
    "Административное дело (КАС РФ)": "КАС",
    "Уголовное дело (УПК РФ)": "УПК",
    "Материал по УПК РФ": "УПК",
    "Дело об административном правонарушении (КоАП РФ)": "КоАП",
}

FIRST_SIDE = ("ИСТЕЦ", "ЗАЯВИТЕЛЬ", "АДМИНИСТРАТИВНЫЙ ИСТЕЦ", "ЛИЦО", "ПОДСУДИМЫЙ", "ОСУЖДЕННЫЙ", "ОСУЖДЁННЫЙ",
              "ВЗЫСКАТЕЛЬ", "КРЕДИТОР")
SECOND_SIDE = ("ОТВЕТЧИК", "АДМИНИСТРАТИВНЫЙ ОТВЕТЧИК", "ДОЛЖНИК")
ORG_RE = re.compile(r"\b(ООО|АО|ПАО|ЗАО|ОАО|НАО|ГУП|МУП|ФГУП|ГБУ|ГКУ|МБУ|МКУ|ФГБУ|ФКУ|ГУ|АНО|НКО|ТСЖ|СНТ|ОСФР|ИФНС|УФНС|"
                    r"ГИТ|ФССП|МВД|УМВД|ОМВД|ГУ МВД|прокурат\w*|администрац\w*|департамент\w*|министерств\w*|"
                    r"управлени\w*|инспекци\w*|фонд\w*|банк\w*)\b", re.I)


def short_category(cat):
    return SHORT_CATEGORY.get(cat or "", cat or "")


def short_name(name):
    """«Маъруфов Саидрахмон Сулаймонович» -> «Маъруфов»; «ИП Глухов Антон Михайлович» -> «ИП Глухов»;
    организации — наименование без кавычек-«ёлочек» и лишних слов."""
    n = re.sub(r"\s*\(.*?\)\s*", " ", name or "").strip(" ,.;")
    n = n.replace("«", "").replace("»", "").replace('"', "").strip()
    if not n:
        return ""
    if ORG_RE.search(n):
        return re.sub(r"\s+", " ", n)[:40]
    words = n.split()
    if words[0].upper() in ("ИП", "ИНДИВИДУАЛЬНЫЙ"):
        if words[0].upper() == "ИНДИВИДУАЛЬНЫЙ" and len(words) > 2:
            return "ИП " + words[2]
        return "ИП " + (words[1] if len(words) > 1 else "")
    return words[0]


def _split_roles(parties):
    """«Истец: А; Ответчик: Б; Представитель: В» -> [(роль, наименование), ...]."""
    out = []
    for part in re.split(r"\s*;\s*|\n", parties or ""):
        m = re.match(r"^\s*([А-ЯЁа-яё()\s\-]+?)\s*:\s*(.+)$", part)
        if m:
            out.append((m.group(1).upper().replace("Ё", "Е").strip(), m.group(2).strip()))
    return out


def short_parties(parties):
    """Только фамилии (наименования) истца и ответчика: «Маъруфов — ИП Глухов».
    Представители, третьи лица, прокурор и т. п. не показываются."""
    if not parties:
        return ""
    roles = _split_roles(parties)
    if roles:
        first = [short_name(n) for r, n in roles if any(r.startswith(x.replace("Ё", "Е")) for x in FIRST_SIDE)]
        second = [short_name(n) for r, n in roles if any(r.startswith(x) for x in SECOND_SIDE)]
        first = list(dict.fromkeys(x for x in first if x))
        second = list(dict.fromkeys(x for x in second if x))
        if first or second:
            return ", ".join(first) + (" — " + ", ".join(second) if second else "")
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
