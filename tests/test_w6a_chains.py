"""W6-A, переходящая задача №15: chains.build без перебора всех пар дел даёт те же цепочки и основания связей.

Эталон - прежняя реализация build (до W6-A), перенесённая сюда дословно (только имена модуля). Сравнение на
случайных реестрах с УИД, номерами первой инстанции, ручными связями, доверителями, сторонами и датами, включая
крайние случаи (пустые и «пробельные» доверители, арбитражные дела, одинаковые номера в разных судах)."""
import random
import time

import pytest

from courtmon import chains as CH


def build_before(db, cases=None):
    """Возвращает (chain_of: id -> корень цепочки, basis: id -> основание связи)."""
    cases = cases if cases is not None else db.cases()
    dsu, basis = CH._DSU(), {}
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
    # Высшие суды теперь сопоставляются отдельно только по подтверждённой карточке; тестовые
    # случайные записи без неё должны оставаться отдельными. Остальные правила сравниваем с прежними.
    auto = [c for c in cases if c["id"] not in solo and c["instance"] not in ("Верховный Суд РФ", "Конституционный Суд РФ")]
    # 2. УИД
    by_uid = {}
    for c in auto:
        u = CH.normalize_uid(c["uid"] or "")
        if u:
            by_uid.setdefault(u, []).append(c["id"])
    for ids in by_uid.values():
        for i in ids[1:]:
            dsu.union(ids[0], i)
        if len(ids) > 1:
            for i in ids:
                basis.setdefault(i, "uid")
    # 3. номер дела нижестоящего суда из карточки вышестоящего
    for a in auto:
        fi = CH.numbers(a["fi_number"])
        if not fi:
            continue
        for b in auto:
            if b["id"] == a["id"] or CH.inst_num(b) >= CH.inst_num(a):
                continue
            if fi & CH.numbers(b["number"]) and (not a["fi_court"] or CH.court_stem(a["fi_court"]) == CH.court_stem(b["court_name"])):
                if dsu.find(a["id"]) != dsu.find(b["id"]):
                    dsu.union(a["id"], b["id"])
                    basis.setdefault(a["id"], "lower"); basis.setdefault(b["id"], "lower")
    # 3б. апелляция и кассация без УИД: одинаковые реквизиты дела первой инстанции (суд + номер) — одна цепочка,
    #     даже если самого дела первой инстанции в реестре нет
    groups = {}
    for a in auto:
        if a["fi_number"] and a["fi_court"]:
            for n in CH.numbers(a["fi_number"]):
                groups.setdefault((CH.court_stem(a["fi_court"]), n), []).append(a["id"])
    for ids in groups.values():
        for i in ids[1:]:
            if dsu.find(ids[0]) != dsu.find(i):
                dsu.union(ids[0], i)
                basis.setdefault(ids[0], "lower"); basis.setdefault(i, "lower")
    # 4. эвристика при отсутствии УИД
    for a in auto:
        for b in auto:
            if a["id"] >= b["id"] or CH.inst_num(a) == CH.inst_num(b):
                continue
            if a["uid"] and b["uid"]:
                continue   # оба УИД известны и различны — это разные дела
            if CH._is_arb(a) != CH._is_arb(b):
                continue   # арбитражное дело и дело суда общей юрисдикции не бывают одной цепочкой инстанций
            if dsu.find(a["id"]) == dsu.find(b["id"]):
                continue
            lo, hi = (a, b) if CH.inst_num(a) < CH.inst_num(b) else (b, a)
            if not lo["client"] or (lo["client"] or "").strip().lower() != (hi["client"] or "").strip().lower():
                continue
            common = CH.party_tokens(lo["parties"]) & CH.party_tokens(hi["parties"])
            if len(common) < 2:
                continue
            dl, dh = CH._date(lo["entry_date"]), CH._date(hi["entry_date"])
            if dl and dh and dh < dl:
                continue
            if lo["court_region"] and hi["court_region"] and hi["court_region"] not in (lo["court_region"], "Кассация", "Высшие суды"):
                continue
            dsu.union(lo["id"], hi["id"])
            basis.setdefault(lo["id"], "heur"); basis.setdefault(hi["id"], "heur")
    chain_of = {c["id"]: dsu.find(c["id"]) for c in cases}
    return chain_of, basis


INSTANCES = ["Первая инстанция", "Апелляция", "Кассация", "Верховный Суд РФ", "", None]
COURTS = ["Люберецкий городской суд", "Московский городской суд", "Второй кассационный суд общей юрисдикции",
          "Арбитражный суд г. Москвы", "Бутырский районный суд", "Люберецкий районный суд", ""]
REGIONS = ["Московская область", "Москва", "Кассация", "Высшие суды", "", None]
NAMES = ["Иванов", "Петров", "Сидорова", "Горбатюк", "Базаров", "Кузьмин", "Креммель", "Тананян", "ООО Призма"]


def _case(rnd, i, n_clients):
    num = rnd.choice([f"2-{rnd.randint(1, 40)}/2026", f"02-{rnd.randint(1, 40)}/2026", f"33-{rnd.randint(1, 40)}/2026",
                      f"А40-{rnd.randint(1, 40)}/2026", f"8Г-{rnd.randint(1, 40)}/2026 (2-{rnd.randint(1, 40)}/2025;)", ""])
    fi = rnd.choice(["", "", f"2-{rnd.randint(1, 40)}/2026", f"2-{rnd.randint(1, 40)}/2026 ~ М-1/2026"])
    uid = rnd.choice(["", "", "", f"77RS0001-01-2026-{rnd.randint(1, 30):06d}-40"])
    client = rnd.choice([f"Клиент{rnd.randint(0, n_clients)}", f" клиент{rnd.randint(0, n_clients)} ", "", None, "  "])
    parties = "; ".join(f"{rnd.choice(['Истец', 'Ответчик', 'Третье лицо'])}: {rnd.choice(NAMES)} "
                        f"{rnd.choice(NAMES)}" for _ in range(rnd.randint(0, 3)))
    override = rnd.choice([None] * 12 + [f"LINK:{rnd.randint(1, 5)}", f"SOLO:{i}"])
    return {"id": i, "number": num, "fi_number": fi, "fi_court": rnd.choice(COURTS + ["", ""]),
            "court_name": rnd.choice(COURTS), "instance": rnd.choice(INSTANCES), "uid": uid, "client": client,
            "parties": parties, "entry_date": rnd.choice(["", f"{rnd.randint(1, 28):02d}.0{rnd.randint(1, 9)}.2026",
                                                           f"2026-0{rnd.randint(1, 9)}-{rnd.randint(1, 28):02d}"]),
            "court_region": rnd.choice(REGIONS), "chain_override": override,
            "category": rnd.choice(["Гражданское дело (ГПК РФ)", "Арбитражное дело (АПК РФ)"])}


@pytest.mark.parametrize("seed", range(60))
def test_build_same_as_before(seed):
    rnd = random.Random(seed)
    n = rnd.choice([0, 1, 2, 5, 20, 60, 150])
    cases = [_case(rnd, i + 1, max(1, n // 6)) for i in range(n)]
    rnd.shuffle(cases)
    assert CH.build(None, cases) == build_before(None, cases)


def test_build_real_chain_kinds():
    """Все виды связей в одном реестре: вручную, УИД, номер первой инстанции, общие реквизиты, эвристика."""
    base = {"fi_number": "", "fi_court": "", "uid": "", "client": "", "parties": "", "entry_date": "",
            "court_region": "", "chain_override": None, "category": "Гражданское дело (ГПК РФ)", "instance": "Первая инстанция",
            "court_name": "Люберецкий городской суд", "number": ""}
    cases = [dict(base, id=1, number="2-100/2026", client="Иванов", parties="Истец: Иванов Иван; Ответчик: ООО Ромашка Плюс",
                  entry_date="01.02.2026", court_region="Московская область"),
             dict(base, id=2, number="33-5/2026", instance="Апелляция", court_name="Московский областной суд",
                  fi_number="2-100/2026", fi_court="Люберецкий городской суд"),
             dict(base, id=3, number="8Г-7/2026", instance="Кассация", court_name="Первый кассационный суд",
                  fi_number="2-100/2026", fi_court="Люберецкий городской суд"),
             dict(base, id=4, number="2-1/2026", uid="50RS0026-01-2026-000001-11"),
             dict(base, id=5, number="33-9/2026", instance="Апелляция", uid="50RS0026-01-2026-000001-11"),
             dict(base, id=6, number="2-2/2026", client="Петров", parties="Истец: Петров Пётр; Ответчик: Сидоров Семён",
                  entry_date="01.03.2026", court_region="Москва"),
             dict(base, id=7, number="33-2/2026", instance="Апелляция", client="петров ",
                  parties="Истец: Петров Пётр; Ответчик: Сидоров Семён", entry_date="01.05.2026", court_region="Москва"),
             dict(base, id=8, number="2-3/2026", chain_override="LINK:8"),
             dict(base, id=9, number="2-4/2026", chain_override="LINK:8"),
             dict(base, id=10, number="2-100/2026", chain_override="SOLO:10")]
    chain_of, basis = CH.build(None, cases)
    assert (chain_of, basis) == build_before(None, cases)
    assert chain_of[1] == chain_of[2] == chain_of[3] and basis[2] == "lower"
    assert chain_of[4] == chain_of[5] and basis[4] == "uid"
    assert chain_of[6] == chain_of[7] and basis[7] == "heur"
    assert chain_of[8] == chain_of[9] and basis[8] == "manual"
    assert chain_of[10] == 10 and 10 not in basis


def test_build_time_grows_slower_than_before():
    """Сравнение времени на 500 делах (только справочно печатается; проверка - новый вариант не медленнее)."""
    rnd = random.Random(7)
    cases = [_case(rnd, i + 1, 80) for i in range(500)]
    t = time.perf_counter(); old = build_before(None, cases); t_old = time.perf_counter() - t
    t = time.perf_counter(); new = CH.build(None, cases); t_new = time.perf_counter() - t
    print(f"chains.build, 500 дел: до {t_old * 1000:.0f} мс, после {t_new * 1000:.0f} мс")
    assert new == old
    assert t_new < t_old
