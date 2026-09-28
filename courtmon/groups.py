"""Группировка дел в реестре: по доверителю и по группам, заданным пользователем."""
import re
from collections import Counter

NO_CLIENT = "Доверитель не указан"
NO_GROUP = "Без группы"


def client_key(name):
    """Ключ доверителя: регистр, «ё», инициалы и знаки препинания не учитываются —
    «Маъруфов», «Маъруфов С.С.» и «маъруфов с. с.» — один доверитель."""
    n = (name or "").lower().replace("ё", "е")
    n = re.sub(r"\b[а-яa-z]\.\s*", " ", n)            # инициалы «С.», «С.С.»
    n = re.sub(r"[«»\"'.,;:()]+", " ", n)
    return re.sub(r"\s+", " ", n).strip()


def by_client(cases):
    """[(ключ, заголовок, [дела…])] — доверители по алфавиту, без доверителя — в конце.
    Заголовок — самое частое написание доверителя в его делах."""
    groups, names = {}, {}
    for c in cases:
        k = client_key(c["client"])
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
