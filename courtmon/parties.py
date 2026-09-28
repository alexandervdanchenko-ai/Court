"""Стороны дела по делам с тем же УИД.

УИД присваивается делу при поступлении в суд первой инстанции и сохраняется при рассмотрении в вышестоящих
инстанциях, поэтому все производства с одним УИД — это одно дело с теми же сторонами. На сайтах судов сведения
о сторонах в отдельных производствах скрываются («Информация скрыта», обезличивание), тогда как в других
производствах того же дела (другая инстанция, портал mos-gorsud.ru, более ранняя загрузка карточки) они
опубликованы. Программа восполняет скрытые сведения по делу с тем же УИД, а также переносит доверителя
и ответчика, указанные пользователем в одном из производств.

В группу объединяются дела с одинаковым нормализованным УИД, а также связанные вручную или по номеру дела
первой инстанции (кассация без УИД); предположительные (эвристические) связи не используются.
"""
import re

from .display import HIDDEN_RE, _split_roles, defendant

RELIABLE = ("manual", "uid", "lower")
ORG_FORMS = {"ооо", "ао", "пао", "зао", "оао", "ип", "гу", "гбу", "гку", "мку", "фгуп", "муп", "нко", "ано", "уфссп", "гуп"}


def hidden(name) -> bool:
    return bool(HIDDEN_RE.search((name or "").strip()))


def _pairs(parties):
    pairs = _split_roles(parties)
    if not pairs and (parties or "").strip():
        pairs = [("", parties.strip())]
    return pairs


def score(parties) -> int:
    """Полнота сведений о сторонах: число слов в опубликованных (не скрытых) наименованиях."""
    return sum(len(n.split()) for _r, n in _pairs(parties) if not hidden(n))


def has_hidden(parties) -> bool:
    """Сведений о сторонах нет либо часть из них скрыта."""
    pairs = _pairs(parties)
    return not pairs or any(hidden(n) for _r, n in pairs)


def _key(name):
    return re.sub(r"[\s«»\"'.,]+", " ", (name or "").lower().replace("ё", "е")).strip()


def _surname(name):
    w = _key(name).split()
    return w[0] if w else ""


def merge(own, donor):
    """Сведения донора (дела с тем же УИД) и опубликованные сведения самого дела, которых у донора нет.
    Скрытые записи отбрасываются; запись «Горбатюк» уступает записи «Горбатюк Иван Петрович»."""
    out = [(r, n) for r, n in _pairs(donor) if not hidden(n)]
    names = [_key(n) for _r, n in out]
    for r, n in _pairs(own):
        if hidden(n):
            continue
        k = _key(n)
        if any(k == x or x.startswith(k + " ") or k.startswith(x + " ") for x in names) \
                or (_surname(n) not in ORG_FORMS and _surname(n) in {_surname(x) for x in names}):
            continue
        out.append((r, n))
        names.append(k)
    return "; ".join(f"{r.capitalize()}: {n}" if r else n for r, n in out)


def groups(db, cases=None):
    """Группы дел одного производства (один УИД, ручная связь, номер дела первой инстанции)."""
    from .chains import build
    cases = cases if cases is not None else db.cases()
    chain_of, basis = build(db, cases)
    out = {}
    for c in cases:
        if basis.get(c["id"]) in RELIABLE:
            out.setdefault(chain_of[c["id"]], []).append(c)
    return [g for g in out.values() if len(g) > 1]


def share(db, case_ids=None):
    """Восполняет скрытые сведения о сторонах, доверителя и ответчика по делам той же группы.
    case_ids — ограничить группами, в которые входят эти дела. Возвращает число изменённых дел."""
    want = set(case_ids or ())
    changed = 0
    for g in groups(db):
        if want and not want & {c["id"] for c in g}:
            continue
        donor = max(g, key=lambda c: (score(c["parties"]), -has_hidden(c["parties"])))
        clients = [c["client"] for c in g if (c["client"] or "").strip()]
        opps = [c["opponent"] for c in g if "opponent" in c.keys() and (c["opponent"] or "").strip()]
        for c in g:
            fields = {}
            if c["id"] != donor["id"] and has_hidden(c["parties"]) and score(donor["parties"]):
                new = merge(c["parties"], donor["parties"])
                if new and new != (c["parties"] or "") and score(new) >= score(c["parties"]):
                    fields["parties"] = new
            if not (c["client"] or "").strip() and clients:
                fields["client"] = clients[0]
            if "opponent" in c.keys() and not (c["opponent"] or "").strip() and opps \
                    and not defendant(fields.get("parties", c["parties"])):   # ответчик по сторонам не определяется
                fields["opponent"] = opps[0]
            if fields:
                db.update_case_fields(c["id"], **fields)
                if "parties" in fields:
                    db.add_change(c["id"], f"Сведения о сторонах, скрытые на сайте суда, восполнены по делу с тем же УИД "
                                           f"№ {donor['number'] or donor['uid']} ({donor['court_name'] or 'суд не указан'})",
                                  "Участники")
                changed += 1
    return changed
