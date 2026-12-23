"""Цепочки дел: одно и то же дело в первой инстанции, апелляции и кассации.

Связь устанавливается (в порядке надёжности):
  1) вручную пользователем;
  2) по совпадению нормализованного УИД (УИД при переходе в вышестоящую инстанцию не меняется);
  3) по сведениям карточки вышестоящего суда о рассмотрении в нижестоящем суде (номер дела и суд первой инстанции);
  4) эвристически — при отсутствии УИД: тот же доверитель, совпадение сторон, суд вышестоящей инстанции
     соответствует региону, дата поступления в вышестоящую инстанцию не раньше, чем в нижестоящую.
     Такая связь помечается как предположительная; её можно подтвердить или разорвать вручную.
"""
import json
import re
from datetime import datetime
from functools import lru_cache

from .kartoteki import INSTANCE_NUM, normalize_uid

BASIS = {"manual": "вручную", "uid": "по УИД", "lower": "по суду и номеру дела первой инстанции", "heur": "предположительно (стороны, суд, даты)"}
ROLE_WORDS = {"истец", "ответчик", "заявитель", "третье", "лицо", "представитель", "истца", "ответчика", "ооо", "ао", "пао",
              "зао", "оао", "ип", "гу", "фгуп", "мку", "гбу", "лица", "(заявитель)", "административный", "заинтересованное"}


def numbers(n: str):
    """Номер дела и его варианты: «2-1370/2026 (2-11641/2025;) ~ М-8305/2025» -> {2-1370/2026, 2-11641/2025}.
    Номер материала (М-…) в сопоставлении не участвует."""
    if not n:
        return set()
    n = n.lower().replace(" ", "")
    main = n.split("~")[0]
    out = set()
    for part in re.findall(r"[0-9а-яa-z]{1,4}[-/][0-9/\-]+/\d{4}", main):
        # «02-4855/2026» и «2-4855/2026», «3/12-0168/2025» (mos-gorsud.ru) и «3/12-168/2025» (sudrf.ru) — один номер
        head, _sl, year = part.rpartition("/")
        head = re.sub(r"(?<!\d)0+(?=\d)", "", head)
        out.add(f"{head}/{year}" if head else part)
    return out


def court_stem(name: str) -> str:
    w = (name or "").lower().replace("ё", "е").split()
    return w[0][:6] if w else ""


def party_tokens(text: str):
    toks = set()
    for w in re.findall(r"[А-ЯЁA-Z][а-яёa-z\-]{2,}|[А-ЯЁA-Z]{3,}", text or ""):
        wl = w.lower().replace("ё", "е")
        if wl not in ROLE_WORDS:
            toks.add(wl)
    return toks


def inst_num(c):
    return INSTANCE_NUM.get(c["instance"] or "", 1)


_ARB_NUM = re.compile(r"^\s*[АA]\d{1,3}\s*-\s*\d+", re.I)


def _is_arb(c):
    """Арбитражное дело (номер А40-.../ГГГГ, категория АПК РФ или суд «Арбитражный суд ...»)."""
    keys = c.keys() if hasattr(c, "keys") else []
    def g(k):
        return (c[k] or "") if k in keys else ""
    return bool(_ARB_NUM.match(g("number")) or "АПК" in g("category") or g("court_name").lower().startswith("арбитражный"))


def _date(s):
    for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime((s or "")[:10], fmt)
        except ValueError:
            pass
    return None


# Кеш разбора строк для build (вызывается на каждом деле проверки по всему реестру): значения неизменяемые
# (frozenset), публичные numbers/court_stem/party_tokens возвращают новые объекты, как прежде. Размер кеша ограничен
# (около 1-2 МБ в худшем случае; на 100-300 делах - сотни записей).
# Если numbers/court_stem/party_tokens/normalize_uid начнут зависеть от настроек, кеш нужно сбрасывать (рецензия W6-A, Р1).
@lru_cache(maxsize=2048)
def _numbers_c(n):
    return frozenset(numbers(n))


@lru_cache(maxsize=2048)
def _uid_c(uid):
    return normalize_uid(uid)


@lru_cache(maxsize=2048)
def _stem_c(name):
    return court_stem(name)


@lru_cache(maxsize=1024)
def _tokens_c(text):
    return frozenset(party_tokens(text))


def _client_key(c):
    """Доверитель для отбора пар шага 4 (то же сравнение, что в самом условии: без пробелов по краям, без регистра)."""
    try:
        return (c["client"] or "").strip().lower()
    except (KeyError, IndexError):
        return ""


class _DSU:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


def build(db, cases=None):
    """Возвращает (chain_of: id -> корень цепочки, basis: id -> основание связи)."""
    cases = cases if cases is not None else db.cases()
    dsu, basis = _DSU(), {}
    solo = {c["id"] for c in cases if (c["chain_override"] or "").startswith("SOLO")}
    for c in cases:
        dsu.find(c["id"])
    # 1. вручную
    groups = {}
    for c in cases:
        o = c["chain_override"] or ""
        if o.startswith("LINK:"):
            groups.setdefault(o, []).append(c["id"])
    for ids in groups.values():
        for i in ids[1:]:
            dsu.union(ids[0], i)
        for i in ids:
            basis[i] = "manual"
    # КС РФ не является следующей инстанцией; ВС РФ без подтверждённых реквизитов
    # тоже нельзя автоматически связывать по УИД, обрывку названия суда или общим сторонам.
    high = [c for c in cases if c["instance"] in ("Верховный Суд РФ", "Конституционный Суд РФ")]
    auto = [c for c in cases if c["id"] not in solo and c["instance"] not in ("Верховный Суд РФ", "Конституционный Суд РФ")]
    # 2. УИД
    by_uid = {}
    for c in auto:
        u = _uid_c(c["uid"] or "")
        if u:
            by_uid.setdefault(u, []).append(c["id"])
    for ids in by_uid.values():
        for i in ids[1:]:
            dsu.union(ids[0], i)
        if len(ids) > 1:
            for i in ids:
                basis.setdefault(i, "uid")
    # Сведения каждого дела вычисляются один раз на построение (W6-A, переходящая задача №15): раньше шаги 3 и 4
    # перебирали все пары дел и для каждой пары заново разбирали номера и стороны - время проверки росло с числом
    # дел квадратично на каждое дело. Пары перебираются в прежнем порядке (a, затем b - по порядку реестра), из
    # перебора исключаются только пары, которые прежнее условие заведомо отбрасывало (номер, доверитель), поэтому
    # связи и основания связей те же.
    pos = {c["id"]: i for i, c in enumerate(auto)}
    # инстанция нужна шагам 3 и 4 для каждого дела, как только дел два и больше (прежний перебор пар её вычислял)
    inst_of = {c["id"]: inst_num(c) for c in auto} if len(auto) > 1 else {}

    def inst(c):
        v = inst_of.get(c["id"])
        return inst_num(c) if v is None else v

    arb_of = {}

    # 3. номер дела нижестоящего суда из карточки вышестоящего
    by_number = None
    for a in auto:
        fi = _numbers_c(a["fi_number"])
        if not fi:
            continue
        if by_number is None:
            by_number = {}
            for b in auto:
                for n in _numbers_c(b["number"]):
                    by_number.setdefault(n, []).append(b)
        cand = {}
        for n in fi:
            for b in by_number.get(n, ()):
                cand[b["id"]] = b
        for b in sorted(cand.values(), key=lambda x: pos[x["id"]]):
            if b["id"] == a["id"] or inst(b) >= inst(a):
                continue
            if not a["fi_court"] or _stem_c(a["fi_court"]) == _stem_c(b["court_name"]):
                if dsu.find(a["id"]) != dsu.find(b["id"]):
                    dsu.union(a["id"], b["id"])
                    basis.setdefault(a["id"], "lower"); basis.setdefault(b["id"], "lower")
    # 3б. апелляция и кассация без УИД: одинаковые реквизиты дела первой инстанции (суд + номер) — одна цепочка,
    #     даже если самого дела первой инстанции в реестре нет
    groups = {}
    for a in auto:
        if a["fi_number"] and a["fi_court"]:
            for n in numbers(a["fi_number"]):
                groups.setdefault((court_stem(a["fi_court"]), n), []).append(a["id"])
    for ids in groups.values():
        for i in ids[1:]:
            if dsu.find(ids[0]) != dsu.find(i):
                dsu.union(ids[0], i)
                basis.setdefault(ids[0], "lower"); basis.setdefault(i, "lower")
    # 4. эвристика при отсутствии УИД: пара возможна только при одном доверителе (прежнее условие ниже), поэтому
    #    вторая сторона пары ищется среди дел с тем же доверителем
    by_client, key_of = {}, {}
    for b in auto:
        key_of[b["id"]] = k = _client_key(b)
        by_client.setdefault(k, []).append(b)
    for a in auto:
        ia = inst_of[a["id"]] if len(auto) > 1 else None
        for b in by_client[key_of[a["id"]]]:
            if a["id"] >= b["id"] or ia == inst_of[b["id"]]:
                continue
            if a["uid"] and b["uid"]:
                continue   # оба УИД известны и различны — это разные дела
            for x in (a, b):
                if x["id"] not in arb_of:
                    arb_of[x["id"]] = _is_arb(x)
            if arb_of[a["id"]] != arb_of[b["id"]]:
                continue   # арбитражное дело и дело суда общей юрисдикции не бывают одной цепочкой инстанций
            if dsu.find(a["id"]) == dsu.find(b["id"]):
                continue
            lo, hi = (a, b) if ia < inst_of[b["id"]] else (b, a)
            if not lo["client"] or (lo["client"] or "").strip().lower() != (hi["client"] or "").strip().lower():
                continue
            common = _tokens_c(lo["parties"]) & _tokens_c(hi["parties"])
            if len(common) < 2:
                continue
            dl, dh = _date(lo["entry_date"]), _date(hi["entry_date"])
            if dl and dh and dh < dl:
                continue
            if lo["court_region"] and hi["court_region"] and hi["court_region"] not in (lo["court_region"], "Кассация", "Высшие суды"):
                continue
            dsu.union(lo["id"], hi["id"])
            basis.setdefault(lo["id"], "heur"); basis.setdefault(hi["id"], "heur")
    # ВС РФ: отдельное строгое сопоставление по фактам из загруженной карточки.
    # КС РФ оставляем отдельным обращением, даже если фамилии и стороны совпадают.
    supreme = [c for c in high if c["instance"] == "Верховный Суд РФ"
               and c["id"] not in solo and c["id"] not in basis
               and c["fi_number"] and c["fi_court"] and c["client"]]
    if supreme:
        from . import highcourts as HC
        from .sudrf import CaseCard
        by_identity = {}
        for b in auto:
            lower_court, lower_number = ((b["court_name"], b["number"]) if inst(b) == 1
                                         else (b["fi_court"], b["fi_number"]))
            key = (HC._identity_text(lower_court), HC._identity_text(b["client"]))
            if all(key):
                for n in HC._lower_numbers(lower_number):
                    by_identity.setdefault((key, n), []).append(b)
        for a in supreme:
            try:
                snap = json.loads(a["site_snapshot"] or "{}")
                if (not isinstance(snap, dict) or snap.get("highcourt_partial") or not isinstance(snap.get("info"), dict)
                        or not all(isinstance(k, str) and isinstance(v, str) for k, v in snap["info"].items())):
                    continue
                parties = snap.get("parties")
                if not isinstance(parties, list) or not all(isinstance(p, list) and len(p) == 2
                                                            and all(isinstance(v, str) for v in p) for p in parties):
                    continue
                card = CaseCard(url="", info=snap["info"], parties=parties)
                if not HC.vsrf_matches_lower(card, a["client"], a["fi_court"], a["fi_number"]):
                    continue
            except (KeyError, IndexError, TypeError, ValueError):
                continue  # нет подтверждённой загруженной карточки
            key = (HC._identity_text(a["fi_court"]), HC._identity_text(a["client"]))
            roots = {}
            for n in HC._lower_numbers(a["fi_number"]):
                for b in by_identity.get((key, n), ()):
                    dl, dh = _date(b["entry_date"]), _date(a["entry_date"])
                    if dl and dh and dh < dl:
                        continue
                    roots.setdefault(dsu.find(b["id"]), b["id"])
            if len(roots) == 1:
                b = next(iter(roots.values()))
                dsu.union(a["id"], b)
                basis.setdefault(a["id"], "lower")
                basis.setdefault(b, "lower")
    chain_of = {c["id"]: dsu.find(c["id"]) for c in cases}
    return chain_of, basis


def members(db, case_id):
    """Дела цепочки, упорядоченные по инстанциям, и основание связи для каждого."""
    cases = db.cases()
    chain_of, basis = build(db, cases)
    root = chain_of.get(case_id)
    ms = [c for c in cases if chain_of.get(c["id"]) == root]
    ms.sort(key=lambda c: (inst_num(c), c["entry_date"] or "", c["id"]))
    return ms, basis


def link(db, ids):
    key = f"LINK:{min(ids)}"
    for i in ids:
        db.update_case_fields(i, chain_override=key)


def unlink(db, case_id):
    db.update_case_fields(case_id, chain_override=f"SOLO:{case_id}")


def reset(db, case_id):
    db.update_case_fields(case_id, chain_override=None)
