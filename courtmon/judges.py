"""Судья по делу, когда сайт суда его не указывает.

Карточки апелляционных дел Мосгорсуда содержат только номер судебного состава, а карточки уголовных дел кассационных
судов указывают судью не в поле «Судья». Поэтому судья берётся:
1) из других полей карточки: «Судья-докладчик», «Докладчик», «Председательствующий», столбец «Судья» во вкладке жалоб;
2) из текста сохранённых судебных актов по делу: «по докладу судьи …», «… (докладчик)», «председательствующего судьи …».
Фамилия в родительном падеже («Сидоровой А.А.») по возможности приводится к именительному; сопоставление со
справочником судов учитывает падеж (phonebook.same_judge).
"""
import re
from pathlib import Path

FIO = r"[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?\s+[А-ЯЁ]\.\s*[А-ЯЁ]\."
RAPPORTEUR = [re.compile(r"по\s+докладу\s+(?:судьи|судья)\s+(?:[А-Яа-яЁё\s]{0,60}?суда\s+)?(" + FIO + ")"),
              re.compile(r"(" + FIO + r")\s*\(?\s*докладчик"),
              re.compile(r"судья[\s-]+докладчик\s*[:\-–—]?\s*(" + FIO + ")", re.I)]
CHAIR = re.compile(r"председательствующ\w*\s+(?:судьи\s+|судья\s+)?(" + FIO + ")", re.I)
INFO_KEYS = re.compile(r"^(?:судья[\s-]*докладчик|судья\s*\(докладчик\)|докладчик|председательствующий(?:\s+судья)?|"
                       r"судья\s+кассационной\s+инстанции|судья\s+апелляционной\s+инстанции)$", re.I)


def nominative(name):
    """«Сидоровой А.А.» -> «Сидорова А.А.»; «Островского А.В.» -> «Островский А.В.»; остальное — без изменений."""
    m = re.match(r"([А-ЯЁ][а-яё\-]+)(\s+.+)$", (name or "").strip())
    if not m:
        return (name or "").strip()
    sur, rest = m.groups()
    for a, b in (("ской", "ская"), ("цкой", "цкая"), ("ского", "ский"), ("цкого", "цкий"), ("ой", "а")):
        if sur.endswith(a) and len(sur) > len(a) + 2:
            sur = sur[:-len(a)] + b
            break
    return sur + " " + re.sub(r"\s+", "", rest)


def from_info(info):
    """Судья из полей карточки, кроме «Судья» (его разбирает основной код)."""
    for k, v in (info or {}).items():
        if INFO_KEYS.match((k or "").strip()) and re.search(FIO, v or ""):
            return nominative(re.search(FIO, v).group(0))
    return ""


def from_text(text):
    """(ФИО, как найдено) из текста судебного акта или ('', '')."""
    t = re.sub(r"\s+", " ", text or "")
    for rx in RAPPORTEUR:
        m = rx.search(t)
        if m:
            return nominative(m.group(1)), "докладчик"
    m = CHAIR.search(t)
    if m:
        return nominative(m.group(1)), "председательствующий"
    return "", ""


def from_acts(db, case_id):
    """Судья по актам этой инстанции: в апелляционном (кассационном) деле — только из актов апелляции (кассации),
    а не из решения суда первой инстанции, сохранённого в том же деле."""
    from .mcp_server import _text_of
    c = db.case(case_id)
    inst = (c["instance"] if c is not None else "") or ""
    rows = db.conn.execute("SELECT name, saved_path FROM acts WHERE case_id = ? AND COALESCE(saved_path, '') != '' "
                           "ORDER BY id DESC", (case_id,)).fetchall()
    want = {"Апелляция": "апелляц", "Кассация": "кассац", "Верховный Суд РФ": "кассац"}.get(inst)
    for r in rows:
        name = (r["name"] or "").lower()
        if want and want not in name:
            continue
        if not want and re.search(r"апелляц|кассац", name):
            continue
        p = Path(r["saved_path"])
        if not p.exists():
            continue
        try:
            name, how = from_text(_text_of(p)[:60000])
        except Exception:  # noqa — нечитаемый файл
            continue
        if name:
            return name, how
    return "", ""


def fill_missing(db, case_ids=None):
    """Судья для дел, у которых он не указан, — по сохранённым актам. Возвращает [(дело, ФИО, как найдено)]."""
    q = "SELECT id FROM cases WHERE COALESCE(judge, '') = ''"
    ids = [r[0] for r in db.conn.execute(q)]
    if case_ids is not None:
        ids = [i for i in ids if i in set(case_ids)]
    out = []
    for cid in ids:
        name, how = from_acts(db, cid)
        if name:
            db.update_case_fields(cid, judge=name)
            db.add_change(cid, f"Судья указан по тексту судебного акта ({how}): {name}", "Судья")
            out.append((cid, name, how))
    return out
