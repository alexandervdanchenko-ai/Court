"""Подбор существующих папок дел (OneDrive и т. п.).

Папки дел обычно названы не по номеру дела, а по доверителю и предмету спора: «001 ДЕЛА\\МАЪРУФОВ\\15. Трудовой спор
РТК», «Саликов трудовые\\ИП Власов», «Авдоян Мария КАС\\Химкинский суд\\Апелляция». Поэтому папка ищется:
- там, где уже лежат привязанные к делам папки (корневые папки определяются по ним: часть пути до папки доверителя),
  а если привязанных папок ещё нет — в «Папке для дел» из настроек;
- по фамилии доверителя (обязательно), ответчику, номеру дела, суду и инстанции.
Уверенное совпадение (фамилия доверителя и, кроме того, ответчик или номер дела) может привязываться
автоматически; остальное предлагается на подтверждение.
"""
import os
import re
from pathlib import Path

MAX_DEPTH = 4
MAX_DIRS = 30000
STOP = {"ип", "ооо", "ао", "пао", "зао", "оао", "района", "города", "москвы", "москве", "россии", "российской",
        "федерации", "по", "и", "в", "на", "г", "суд", "суда", "районный", "городской", "отдел", "управление",
        "главное", "гу", "уфссп", "мвд", "фссп", "лицо", "лица"}
SKIP_DIRS = re.compile(r"^(\.|~\$|\$RECYCLE|System Volume)", re.I)


def norm(s):
    return re.sub(r"[^0-9a-zа-я]+", " ", (s or "").lower().replace("ё", "е").replace("ъ", "")).strip()


def stem(word):
    """Основа слова для сравнения с учётом падежей: «Власова» ~ «Власов», «Сычёва» ~ «сычева»."""
    w = norm(word)
    return w[:-2] if len(w) >= 7 else w[:-1] if len(w) >= 5 else w


def has_word(text, word):
    s = stem(word)
    return bool(s) and re.search(rf"(?<![0-9a-zа-я]){re.escape(s)}", text) is not None


def surname(client):
    w = re.split(r"[\s,]+", (client or "").strip())
    return w[0] if w and len(norm(w[0])) >= 3 else ""


def opponent_words(c):
    from .display import defendant, short_org
    keys = c.keys() if hasattr(c, "keys") else c
    opp = (c["opponent"] if "opponent" in keys else "") or defendant(c["parties"] if "parties" in keys else "")
    words = []
    for w in norm(short_org(opp)).split():
        if len(w) >= 3 and w not in STOP and not re.fullmatch(r"\d+", w):
            words.append(w)
    return list(dict.fromkeys(words))[:6]


def number_core(number):
    """«02-4855/2026» -> «4855»; «8Г-28237/2026 [88-25853/2026]» -> «28237»."""
    m = re.search(r"-(\d{2,6})/\d{2,4}", (number or "").split("~")[0])
    return m.group(1).lstrip("0") if m else ""


def _in(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (ValueError, OSError):
        return False


def roots(db):
    """Корневые папки, в которых лежат папки дел (по уже привязанным папкам)."""
    out = []
    for r in db.conn.execute("SELECT folder, client FROM cases WHERE COALESCE(folder, '') != ''"):
        parts = Path(r["folder"]).parts
        sn = surname(r["client"])
        idx = next((i for i, p in enumerate(parts) if sn and has_word(norm(p), sn)), None)
        root = Path(*parts[:idx]) if idx else Path(r["folder"]).parent.parent
        if str(root) and str(root) not in out:
            out.append(str(root))
    if not out:
        from .paths import cases_root
        out.append(str(cases_root()))
    # вложенные корни не нужны: достаточно внешнего
    out = [r for r in out if not any(o != r and _in(r, o) and len(Path(r).parts) - len(Path(o).parts) < MAX_DEPTH
                                      for o in out)]
    return [r for r in out if Path(r).is_dir()]


def scan(root_list):
    """Все папки до MAX_DEPTH уровней: [(корень, относительные части пути)]."""
    out = []
    for root in root_list:
        base = len(Path(root).parts)
        for cur, dirs, _files in os.walk(root):
            dirs[:] = [d for d in dirs if not SKIP_DIRS.match(d)]
            depth = len(Path(cur).parts) - base
            if depth >= MAX_DEPTH:
                dirs[:] = []
            if depth >= 1:
                out.append((root, Path(cur).parts[base:]))
            if len(out) >= MAX_DIRS:
                return out
    return out


def score(c, rel):
    """Оценка папки для дела: (баллы, уверенно ли, пояснение) или None, если не папка доверителя."""
    keys = c.keys() if hasattr(c, "keys") else c
    segs = [norm(p) for p in rel]
    sn = surname(c["client"])
    k = next((i for i, s in enumerate(segs) if sn and has_word(s, sn)), None)
    if k is None:
        return None
    deeper = " ".join(segs[k:])
    pts, why, strong = 1, ["доверитель"], False
    core = number_core(c["number"])
    if core and re.search(rf"(?<!\d)0*{core}(?!\d)", deeper):
        pts += 6; why.append("номер дела"); strong = True
    opp = [w for w in opponent_words(c) if has_word(deeper, w) and not has_word(norm(sn), w)]
    if opp:
        pts += 3 * len(opp); why.append("ответчик"); strong = True
    year = re.search(r"/(\d{4})", (c["number"] or "").split("~")[0])
    if year:
        years = set(re.findall(r"(?<!\d)(20\d{2})(?!\d)", deeper))
        if year.group(1) in years:
            pts += 1; why.append("год")
        elif years:
            pts -= 1                              # папка другого года — другое дело того же доверителя
    inst = (c["instance"] if "instance" in keys else "") or ""
    stage = {"Апелляция": "апелляц", "Кассация": "кассац"}.get(inst)
    sub = " ".join(segs[k + 1:])
    if stage and stage in sub:
        pts += 2; why.append(inst.lower())
    elif not stage and re.search(r"апелляц|кассац", sub):
        pts -= 2
    court = norm((c["court_name"] if "court_name" in keys else "") or "").split()
    if court and len(court[0]) >= 5 and has_word(sub, court[0]):
        pts += 1; why.append("суд")
    extra = len(segs) - 1 - k                    # без дополнительных совпадений лучше папка доверителя, а не вложенная
    if pts == 1 and extra:
        pts -= 0.1 * extra
    return pts, strong, ", ".join(why)


def suggest(db, c, found=None):
    """Лучшая папка для дела: {'path', 'score', 'strong', 'why'} или None."""
    found = found if found is not None else scan(roots(db))
    cid = c["id"] if "id" in (c.keys() if hasattr(c, "keys") else c) else None
    used = {os.path.normcase(os.path.normpath(r[0])) for r in db.conn.execute(
        "SELECT folder FROM cases WHERE COALESCE(folder, '') != '' AND id IS NOT ?", (cid,))}
    cands = []
    for root, rel in found:
        s = score(c, rel)
        if s is not None:
            path = str(Path(root, *rel))
            busy = os.path.normcase(os.path.normpath(path)) in used and s[1]
            # папка с тем же ответчиком уже привязана к другому делу — вероятно, это папка того дела
            cands.append((s[0] - (3 if busy else 0), -len(rel), path, s[1] and not busy,
                          s[2] + ("; папка другого дела" if busy else "")))
    if not cands:
        return None
    cands.sort(reverse=True)
    best = cands[0]
    # равноценный вариант в другой ветке — не уверенно (подтверждает пользователь)
    tie = any(x[0] == best[0] and not _in(x[2], best[2]) and not _in(best[2], x[2]) for x in cands[1:])
    return {"path": best[2], "score": best[0], "strong": best[3] and not tie, "why": best[4] + ("; есть равный вариант" if tie else "")}


def missing(db):
    """Дела без папки (или с несуществующей папкой) — с предложением: [(дело, предложение|None)]."""
    found = scan(roots(db))
    out = []
    for c in db.cases():
        own = (c["folder"] if "folder" in c.keys() else "") or ""
        if own and Path(own).exists():
            continue
        out.append((c, suggest(db, c, found)))
    return out


def auto_link(db, case_id):
    """Новое дело: уверенно найденная папка привязывается сразу. Возвращает путь или None."""
    c = db.case(case_id)
    if c is None or ((c["folder"] if "folder" in c.keys() else "") or ""):
        return None
    s = suggest(db, c)
    if s and s["strong"]:
        db.update_case_fields(case_id, folder=s["path"])
        return s["path"]
    return None
