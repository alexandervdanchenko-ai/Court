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


def case_roots(db):
    """«Корни папок дел» из настроек (например, OneDrive\\001 ДЕЛА) — существующие папки. Указываются пользователем
    в окне настроек; внутри них Claude может привязывать папки к делам (update_case → folder)."""
    raw = (db.get_setting("case_roots", "") or "") if db is not None else ""
    out = []
    for line in re.split(r"[\r\n;]+", raw):
        line = line.strip().strip('"')
        if line and Path(line).is_dir() and line not in out:
            out.append(line)
    return out


def allowed_root(db, path):
    """Папка лежит в «Папке для дел» или в одном из «Корней папок дел»."""
    from .paths import cases_root
    p = Path(str(path))
    return any(_in(p, r) for r in [str(cases_root())] + case_roots(db))


def is_service(path):
    """Папка — служебная папка программы («Папка для дел\\Доверитель\\Номер»), а не папка материалов дела."""
    from .paths import cases_root
    return bool(path) and _in(path, cases_root())


def roots(db):
    """Корневые папки, в которых лежат папки дел (по уже привязанным папкам и «Корням папок дел» из настроек)."""
    out = list(case_roots(db))
    # все папки дел: и из case_folders (несколько папок у дела), и из cases.folder (на случай старых данных без миграции)
    for r in db.conn.execute("""SELECT cf.path AS folder, c.client AS client FROM case_folders cf
                                   JOIN cases c ON c.id = cf.case_id WHERE COALESCE(cf.path, '') != ''
                                UNION
                                SELECT folder AS folder, client AS client FROM cases
                                   WHERE COALESCE(folder, '') != ''"""):
        parts = Path(r["folder"]).parts
        sn = surname(r["client"])
        idx = next((i for i, p in enumerate(parts) if sn and has_word(norm(p), sn)), None)
        root = Path(*parts[:idx]) if idx else Path(r["folder"]).parent.parent
        if str(root) and str(root) not in out:
            out.append(str(root))
    if not out:
        from .paths import cases_root
        out.append(str(cases_root()))
    if case_roots(db):            # заданы «Корни папок дел» — служебная папка программы не место для материалов
        out = [r for r in out if not is_service(r)] or out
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
        "SELECT path FROM case_folders WHERE COALESCE(path, '') != '' AND case_id IS NOT ? "
        "UNION SELECT folder FROM cases WHERE COALESCE(folder, '') != '' AND id IS NOT ?", (cid, cid))}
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


ACTIVE_STATES = ("", "В производстве", "Приостановлено", "Обжалуется")


def status(c, roots_=None):
    """Состояние привязки папки: ok — папка в «Корнях папок дел» (или иная выбранная пользователем); service —
    служебная папка программы при заданных «Корнях папок дел»; missing — папки нет или она не существует."""
    own = (c["folder"] if "folder" in c.keys() else "") or ""
    if not own or not Path(own).exists():
        return "missing"
    if roots_ and is_service(own) and not any(_in(own, r) for r in roots_):
        return "service"
    return "ok"


def missing(db, include_service=True, active_only=False):
    """Дела без папки (или с несуществующей папкой), а при заданных «Корнях папок дел» — и привязанные лишь к
    служебной папке программы, — с предложением: [(дело, предложение|None)]."""
    found = scan(roots(db))
    cr = case_roots(db)
    out = []
    for c in db.cases():
        if active_only and (c["state"] or "") not in ACTIVE_STATES:
            continue
        st = status(c, cr if include_service else None)
        if st == "ok":
            continue
        s = suggest(db, c, found)
        if s:
            s = dict(s, current=st)
        out.append((c, s))
    return out


def check(db, active_only=True):
    """Проверка привязки папок (для Claude и окна «Папки дел»): по каждому делу — состояние и предложение."""
    found = scan(roots(db))
    cr = case_roots(db)
    rows = []
    for c in db.cases():
        if active_only and (c["state"] or "") not in ACTIVE_STATES:
            continue
        st = status(c, cr)
        row = {"case_id": c["id"], "number": (c["number"] or c["uid"] or "").split("~")[0].strip(),
               "client": c["client"], "state": c["state"], "folder": c["folder"] or "", "status": st}
        if st != "ok":
            s = suggest(db, c, found)
            if s:
                row["suggest"] = s["path"]; row["confidence"] = "уверенно" if s["strong"] else "проверить"
                row["why"] = s["why"]
        rows.append(row)
    return {"case_roots": cr, "total": len(rows), "ok": sum(r["status"] == "ok" for r in rows),
            "service": sum(r["status"] == "service" for r in rows),
            "missing": sum(r["status"] == "missing" for r in rows),
            "cases": [r for r in rows if r["status"] != "ok"]}


def relocate(db):
    """Папки, перенесённые пользователем (например, из одной папки OneDrive в другую): если привязанной папки
    больше нет, она ищется по последним частям пути в «Корнях папок дел» и привязывается заново, только если
    найдена ровно одна такая папка. Проверяются все папки каждого дела (их может быть несколько).
    Возвращает [(case_id, было, стало)]."""
    cr = case_roots(db)
    if not cr:
        return []
    out = []
    lost = []                            # (дело, исчезнувшая папка)
    for c in db.cases():
        for fp in db.case_folder_paths(c["id"]):
            if fp and not Path(fp).exists():
                lost.append((c, fp))
    if not lost:
        return out
    found = scan(cr)
    by_tail = {}
    for root, rel in found:
        for k in (1, 2, 3):
            if len(rel) >= k:
                by_tail.setdefault((k, tuple(norm(x) for x in rel[-k:])), set()).add(str(Path(root, *rel)))
    for c, old in lost:
        parts = Path(old).parts
        hit = None
        sn = surname(c["client"])
        for k in (3, 2, 1):              # чем длиннее совпадающий хвост пути, тем надёжнее
            if len(parts) < k + 1:
                continue
            if k == 1 and not (sn and has_word(norm(parts[-1]), sn)):
                break                    # по одному имени папки — только если в нём фамилия доверителя
            cands = by_tail.get((k, tuple(norm(x) for x in parts[-k:])), set())
            if len(cands) == 1:
                hit = next(iter(cands)); break
            if len(cands) > 1:
                break
        if hit:
            db.move_case_folder(c["id"], old, hit)
            db.add_change(c["id"], f"Папка дела перенесена: «{old}» → «{hit}» (найдена автоматически)",
                          "Изменено вручную")
            out.append((c["id"], old, hit))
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
