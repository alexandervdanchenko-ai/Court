"""Группировка дел в реестре: по доверителю и по группам, заданным пользователем."""
import re
from collections import Counter

NO_CLIENT = "Доверитель не указан"
NO_GROUP = "Без группы"


ORG_WORDS_RE = re.compile(r"\b(ооо|ао|пао|зао|оао|ип|гбу|гку|гуп|муп|нко|ано|фгуп|фгбу|администрац|прокуратур|"
                          r"управлени|министерств|департамент|инспекц|служб|отдел|банк|компан|общество)", re.I)


def client_key(name):
    """Ключ доверителя: фамилия и инициалы; регистр, «ё» и знаки препинания не учитываются, полное имя и отчество
    сводятся к инициалам — «Данченко Александр Васильевич», «Данченко А.В.» и «данченко а. в.» — один доверитель.
    Организации — по наименованию без кавычек и знаков препинания."""
    n = (name or "").lower().replace("ё", "е")
    if ORG_WORDS_RE.search(n):
        n = re.sub(r"[«»\"'.,;:()]+", " ", n)
        return re.sub(r"\s+", " ", n).strip()
    words = [w for w in re.split(r"[\s.,;:«»\"'()]+", n) if w]
    if not words:
        return ""
    return " ".join([words[0]] + [w[0] for w in words[1:3]])


def _merge_surname_only(groups):
    """Ключ из одной фамилии («маъруфов») присоединяется к единственному ключу с той же фамилией и инициалами
    («маъруфов с с»); при нескольких однофамильцах («брудно м г», «брудно к а») — остаётся отдельным."""
    full = {}
    for k in groups:
        if " " in k:
            full.setdefault(k.split(" ")[0], []).append(k)
    out = {}
    for k, items in groups.items():
        target = k
        if k and " " not in k and len(full.get(k, [])) == 1:
            target = full[k][0]
        out.setdefault(target, []).extend(items)
    return out


def variants(cases):
    """Разные написания одного доверителя: [{key, names: {написание: число дел}}] — для приведения к одному виду."""
    groups = {}
    for c in cases:
        if (c["client"] or "").strip():
            groups.setdefault(client_key(c["client"]), []).append(c)
    out = []
    for k, items in _merge_surname_only(groups).items():
        names = Counter(c["client"].strip() for c in items)
        if len(names) > 1:
            out.append({"key": k, "names": dict(names.most_common())})
    return out


def by_client(cases):
    """[(ключ, заголовок, [дела…])] — доверители по алфавиту, без доверителя — в конце.
    Заголовок — самое частое написание доверителя в его делах."""
    groups, names = {}, {}
    raw = {}
    for c in cases:
        raw.setdefault(client_key(c["client"]), []).append(c)
    remap = {}
    for target, items in _merge_surname_only(raw).items():
        for c in items:
            remap[c["id"]] = target
    for c in cases:
        k = remap.get(c["id"], client_key(c["client"]))
        groups.setdefault(k, []).append(c)
        if (c["client"] or "").strip():
            names.setdefault(k, Counter())[c["client"].strip()] += 1
    out = []
    for k, items in groups.items():
        title = names[k].most_common(1)[0][0] if k in names else NO_CLIENT
        out.append((("client", k), title, items))
    out.sort(key=lambda g: (g[0][1] == "", g[1].lower().replace("ё", "е")))
    return out


def by_group(cases, groups_of, all_groups=()):
    """[(ключ, заголовок, [дела…])] по группам пользователя; дело из нескольких групп показывается в каждой;
    дела вне групп — в разделе «Без группы» в конце. Пустые группы тоже показываются (в них можно добавить дела)."""
    out, idx = [], {}
    for gid, name in all_groups:
        idx[gid] = len(out)
        out.append((("group", gid), name, []))
    rest = []
    for c in cases:
        gs = groups_of.get(c["id"]) or []
        if not gs:
            rest.append(c)
        for gid, name in gs:
            if gid not in idx:
                idx[gid] = len(out)
                out.append((("group", gid), name, []))
            out[idx[gid]][2].append(c)
    out.sort(key=lambda g: g[1].lower().replace("ё", "е"))
    if rest:
        out.append((("group", None), NO_GROUP, rest))
    return out
