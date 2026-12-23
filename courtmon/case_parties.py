"""Стороны спора: сведения об участниках дела для искового заявления (ст. 131 ГПК РФ) и для форм подачи документов
в электронном виде (личный кабинет mos-gorsud.ru, ГАС «Правосудие»).

Состав сведений по ст. 131 ГПК РФ (в ред. Федерального закона от 28.11.2018 № 451-ФЗ):
* об истце-гражданине — фамилия, имя, отчество (при наличии), дата и место рождения, место жительства или место
  пребывания, один из идентификаторов: СНИЛС, ИНН, серия и номер документа, удостоверяющего личность, ОГРНИП,
  серия и номер водительского удостоверения, серия и номер свидетельства о регистрации транспортного средства;
  об истце-организации — наименование, адрес, ИНН и ОГРН; если иск подаёт представитель — его наименование и адрес
  (п. 2 ч. 2);
* об ответчике-гражданине — ФИО, место жительства или место пребывания, а также дата и место рождения, место работы
  (если известны) и один из идентификаторов (если известен); об ответчике-организации — наименование, адрес,
  ИНН и ОГРН (если известны) (п. 3 ч. 2).
Для административного (ст. 125 КАС РФ) и арбитражного (ст. 125 АПК РФ) процессов состав сведений иной — программа
показывает перечень по ГПК РФ с соответствующей пометкой.

Шапка искового заявления (Word) оформляется по образцу пользователя: таблица без границ, левая графа (реквизит) —
по правому краю, правая (значение) — по ширине, Times New Roman 12 пт; обязательный реквизит выводится всегда,
неизвестное значение — «НЕТ СВЕДЕНИЙ»; необязательные строки — только при наличии значения.
"""
import hashlib
import json
import re
from collections import Counter
from datetime import datetime

NO_DATA = "НЕТ СВЕДЕНИЙ"
ROLES = ["Истец", "Ответчик", "Третье лицо", "Заявитель", "Заинтересованное лицо", "Административный истец",
         "Административный ответчик", "Истец/заявитель", "Кредитор (заявитель)", "Ответчик/должник", "Должник",
         "Представитель", "Прокурор", "Иное лицо", "Иное"]
PLAINTIFF = {"Истец", "Заявитель", "Административный истец", "Истец/заявитель", "Кредитор (заявитель)"}
DEFENDANT = {"Ответчик", "Административный ответчик", "Ответчик/должник", "Должник"}
THIRD = {"Третье лицо", "Заинтересованное лицо"}
KINDS = {"person": "Гражданин", "ip": "Индивидуальный предприниматель", "org": "Организация",
         "gov": "Орган власти / должностное лицо"}

# поле: (подпись, для каких видов лиц)
FIELDS = [
    ("last_name", "Фамилия", ("person", "ip")),
    ("first_name", "Имя", ("person", "ip")),
    ("middle_name", "Отчество", ("person", "ip")),
    ("org_name", "Наименование", ("org", "gov")),
    ("birth_date", "Дата рождения", ("person", "ip")),
    ("birth_place", "Место рождения", ("person", "ip")),
    ("reg_address", "Адрес места жительства (регистрации)", ("person", "ip")),
    ("legal_address", "Адрес (место нахождения)", ("org", "gov")),
    ("stay_address", "Фактический адрес (место пребывания)", ("person", "ip", "org", "gov")),
    ("post_address", "Адрес для извещений", ("person", "ip", "org", "gov")),
    ("work_place", "Место работы", ("person",)),
    ("inn", "ИНН", ("person", "ip", "org", "gov")),
    ("snils", "СНИЛС", ("person", "ip")),
    ("passport", "Паспорт: серия и номер", ("person", "ip")),
    ("passport_issued", "Паспорт: кем и когда выдан, код подразделения", ("person", "ip")),
    ("ogrnip", "ОГРНИП", ("ip",)),
    ("ogrn", "ОГРН", ("org", "gov")),
    ("kpp", "КПП", ("org", "gov")),
    ("driver_license", "Водительское удостоверение: серия и номер", ("person", "ip")),
    ("vehicle_cert", "Свидетельство о регистрации ТС: серия и номер", ("person", "ip")),
    ("phone", "Телефон", ("person", "ip", "org", "gov")),
    ("email", "Электронная почта", ("person", "ip", "org", "gov")),
    ("power_of_attorney", "Доверенность (номер, дата) / документ о полномочиях", ("person", "ip")),
    ("note", "Примечание", ("person", "ip", "org", "gov")),
]
FIELD_LABEL = {k: l for k, l, _ in FIELDS}
COLUMNS = ["role", "kind", "is_client"] + [k for k, _l, _ in FIELDS]
IDENTIFIERS = ("snils", "inn", "passport", "ogrnip", "driver_license", "vehicle_cert")

SCHEMA = """
CREATE TABLE IF NOT EXISTS case_parties (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    role TEXT, kind TEXT NOT NULL DEFAULT 'person', is_client INTEGER NOT NULL DEFAULT 0,
    last_name TEXT, first_name TEXT, middle_name TEXT, org_name TEXT, birth_date TEXT, birth_place TEXT,
    reg_address TEXT, legal_address TEXT, stay_address TEXT, post_address TEXT, work_place TEXT, inn TEXT, snils TEXT,
    passport TEXT, passport_issued TEXT, ogrnip TEXT, ogrn TEXT, kpp TEXT, driver_license TEXT, vehicle_cert TEXT,
    phone TEXT, email TEXT, power_of_attorney TEXT, note TEXT, source TEXT, created_at TEXT, updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_case_parties_case ON case_parties(case_id);
"""

ORG_RE = re.compile(r"^(ООО|АО|ПАО|ЗАО|ОАО|НАО|ГУП|МУП|ФГУП|ГБУ|ГКУ|ГАУ|МБУ|МКУ|ФГБУ|ФКУ|АНО|НКО|ТСЖ|СНТ|ЖСК|ФОНД)\b|"
                    r"«|общество|учреждени|предприяти|фонд\b|компани|банк\b", re.I)
GOV_RE = re.compile(r"министерств|департамент|управлени|инспекци|служб|прокуратур|администраци|отдел\b|мвд|фсб|"
                    r"фссп|фнс|комитет|префектур|суд\b|главн\w+ управлени|отделени", re.I)
IP_RE = re.compile(r"^(ИП|индивидуальный предприниматель)\s+", re.I)


# ---------------------------------------------------------------- хранение
def ensure(db):
    db.conn.executescript(SCHEMA)


def items(db, case_id):
    ensure(db)
    order = {r: i for i, r in enumerate(ROLES)}
    rows = db.conn.execute("SELECT * FROM case_parties WHERE case_id = ? ORDER BY id", (case_id,)).fetchall()
    return sorted(rows, key=lambda r: (order.get(r["role"] or "Иное", 99), r["id"]))


def get(db, pid):
    ensure(db)
    return db.conn.execute("SELECT * FROM case_parties WHERE id = ?", (pid,)).fetchone()


def save(db, case_id, data, pid=None, source="вручную", confirmed_client=False):
    """Создать или изменить запись. data — {поле: значение}; возвращает id."""
    ensure(db)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    vals = {k: (v.strip() if isinstance(v, str) else v) for k, v in data.items() if k in COLUMNS}
    if "kind" in vals and vals["kind"] not in KINDS:
        vals["kind"] = "person"
    if pid is None:
        vals.setdefault("kind", "person")
        cols = ["case_id", *vals, "source", "created_at", "updated_at"]
        cur = db.conn.execute(f"INSERT INTO case_parties({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                              (case_id, *vals.values(), source, now, now))
        pid = cur.lastrowid
    elif vals:
        if confirmed_client and source == "вручную" and vals.get("is_client"):
            old = db.conn.execute("SELECT source FROM case_parties WHERE id = ? AND case_id = ?", (pid, case_id)).fetchone()
            if old and old["source"] == "сайт суда":
                vals["source"] = "сайт суда (доверитель подтверждён)"
        cur = db.conn.execute(f"UPDATE case_parties SET {', '.join(k + ' = ?' for k in vals)}, updated_at = ? WHERE id = ? AND case_id = ?",
                              (*vals.values(), now, pid, case_id))
        if cur.rowcount != 1:
            db.conn.rollback()
            raise ValueError("Участник не относится к выбранному делу.")
    db.conn.commit()
    return pid


def delete(db, pid):
    db.conn.execute("DELETE FROM case_parties WHERE id = ?", (pid,))
    db.conn.commit()


# ---------------------------------------------------------------- наименования и разбор
def display_name(p):
    p = dict(p)
    if p.get("kind") in ("org", "gov"):
        return p.get("org_name") or ""
    fio = " ".join(x for x in (p.get("last_name"), p.get("first_name"), p.get("middle_name")) if x)
    return ("ИП " + fio) if p.get("kind") == "ip" and fio else fio


def guess_kind(name):
    n = (name or "").strip()
    if IP_RE.match(n):
        return "ip"
    if GOV_RE.search(n) and not ORG_RE.match(n):
        return "gov"
    if ORG_RE.search(n):
        return "org"
    return "person"


def split_fio(name):
    w = IP_RE.sub("", (name or "").strip()).replace(",", " ").split()
    return {"last_name": w[0] if w else "", "first_name": w[1] if len(w) > 1 else "",
            "middle_name": " ".join(w[2:]) if len(w) > 2 else ""}


def _norm_role(role):
    r = (role or "").strip().lower()
    for x in ROLES:
        if r == x.lower():
            return x
    if r.startswith("адм") and "истец" in r:
        return "Административный истец"
    if r.startswith("адм") and "ответ" in r:
        return "Административный ответчик"
    if "истец" in r or "взыскател" in r:
        return "Истец"
    if "ответчик" in r or "должник" in r:
        return "Ответчик"
    if "заинтерес" in r:
        return "Заинтересованное лицо"
    if "треть" in r:
        return "Третье лицо"
    if "заявител" in r:
        return "Заявитель"
    if "представ" in r:
        return "Представитель"
    if "прокур" in r:
        return "Прокурор"
    return "Иное"


def _key(name):
    return re.sub(r"[^a-zа-я0-9]", "", (name or "").lower().replace("ё", "е"))


def site_rows(c):
    """Точные опубликованные строки (роль, наименование, ИНН), включая совпадающие имена."""
    from . import arb_participants as AP
    raw = AP.snapshot_rows(c)
    if raw is not None:
        return raw
    snap = AP.snapshot(c)
    if isinstance(snap.get("parties"), list):
        return [(p[0], p[1], "") for p in snap["parties"] if isinstance(p, list) and len(p) == 2
                and all(isinstance(v, str) for v in p) and p[0].strip() and p[1].strip()]
    # Наследуемые карточки: данные ещё хранятся строкой. В ролях КАД встречается '/'.
    out = []
    is_arb = ("url" in c.keys() and "kad.arbitr.ru" in (c["url"] or "")) or ("category" in c.keys() and "арбитраж" in (c["category"] or "").lower())
    for part in re.split(r"\s*;\s*|\n", c["parties"] or ""):
        m = re.match(r"^\s*([А-ЯЁа-яё().,\s/\-]+?)\s*:\s*(.+)$", part)
        if not m:
            continue
        role, name = m.group(1).strip(), m.group(2).strip()
        names = [name] if is_arb or guess_kind(name) != "person" else [x.strip() for x in name.split(",")]
        out.extend((role, n, "") for n in names if n)
    return out


def _occurrence_key(role, name, inn):
    from .arb_participants import identity_text
    # Это ключ строки источника, не идентификатор лица. Не склеиваем по фамилии/наименованию.
    raw = json.dumps([identity_text(role), identity_text(name), inn or ""], ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def import_from_case(db, c):
    """Импортируем каждое опубликованное вхождение отдельно, не меняем локальные сведения.
    Повторный импорт той же строки идемпотентен; одинаковые имена или даже полностью одинаковые
    строки сохраняются с разными порядковыми номерами. Доверителя всегда отмечает пользователь.
    Старые ручные записи и ранее импортированные без идентификатора источника не объединяются.
    """
    from .display import HIDDEN_RE
    if c is None:
        return 0
    ensure(db)
    db.conn.execute("BEGIN IMMEDIATE")
    try:
        existing = {r["source"] for r in db.conn.execute("SELECT source FROM case_parties WHERE case_id = ?",
                                                         (c["id"],)).fetchall() if r["source"]}
        occurrences = Counter()
        to_add = []
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        for role, name, inn in site_rows(c):
            name = name.strip()
            if not name or HIDDEN_RE.search(name):
                continue
            key = _occurrence_key(role, name, inn)
            occurrences[key] += 1
            source = f"сайт суда:{key}:{occurrences[key]}"
            if source in existing:
                continue
            kind = guess_kind(name)
            role_n = _norm_role(role)
            data = {"role": role_n, "kind": kind, "is_client": 0, "inn": inn or None}
            if kind in ("org", "gov"):
                data["org_name"] = name
            else:
                data.update(split_fio(name))
            to_add.append((c["id"], *(data.get(k) for k in ("role", "kind", "is_client", "inn", "org_name", "last_name",
                                                           "first_name", "middle_name")), source, now, now))
        if to_add:
            db.conn.executemany("INSERT INTO case_parties(case_id,role,kind,is_client,inn,org_name,last_name,first_name,middle_name,"
                                "source,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", to_add)
        db.conn.commit()
        return len(to_add)
    except Exception:
        db.conn.rollback()
        raise


def marked_clients(db, case_id):
    """Только явно отмеченные пользователем доверители, не совпадения имени."""
    # Таблица создаётся основной миграцией Database; фоновому чтению не нужен DDL/commit.
    return db.conn.execute("SELECT * FROM case_parties WHERE case_id = ? AND is_client = 1 "
                           "AND COALESCE(source, '') NOT IN ('сайт суда', 'ИИ') ORDER BY id", (case_id,)).fetchall()


def matches_filter(row, query="", role=""):
    """Поиск локального участника: роль, наименование, ИНН и ID записи; не обращаемся к сети."""
    from .arb_participants import identity_text
    if role and (row["role"] or "Иное") != role:
        return False
    q = identity_text(query)
    return not q or q in identity_text(" ".join((row["role"] or "", display_name(row), row["inn"] or "", str(row["id"]))))


# ---------------------------------------------------------------- проверка полноты
def _digits(s):
    return re.sub(r"\D", "", s or "")


def check_inn(s):
    d = [int(x) for x in _digits(s)]
    if len(d) == 10:
        k = [2, 4, 10, 3, 5, 9, 4, 6, 8]
        return sum(a * b for a, b in zip(k, d)) % 11 % 10 == d[9]
    if len(d) == 12:
        k1 = [7, 2, 4, 10, 3, 5, 9, 4, 6, 8]
        k2 = [3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8]
        return sum(a * b for a, b in zip(k1, d)) % 11 % 10 == d[10] and sum(a * b for a, b in zip(k2, d)) % 11 % 10 == d[11]
    return False


def check_snils(s):
    d = _digits(s)
    if len(d) != 11:
        return False
    num, ctrl = d[:9], int(d[9:])
    total = sum(int(x) * (9 - i) for i, x in enumerate(num))
    if total > 101:
        total %= 101
    return (0 if total in (100, 101) else total) == ctrl


def check_ogrn(s):
    d = _digits(s)
    if len(d) == 13:
        return int(d[:12]) % 11 % 10 == int(d[12])
    if len(d) == 15:
        return int(d[:14]) % 13 % 10 == int(d[14])
    return False


def problems(p):
    """Ошибки в значениях: контрольные суммы ИНН, СНИЛС, ОГРН/ОГРНИП, формат даты."""
    p = dict(p)
    out = []
    if p.get("inn") and not check_inn(p["inn"]):
        out.append("ИНН: неверное число цифр или контрольная сумма")
    if p.get("snils") and not check_snils(p["snils"]):
        out.append("СНИЛС: неверное число цифр или контрольная сумма")
    for k, name in (("ogrn", "ОГРН"), ("ogrnip", "ОГРНИП")):
        if p.get(k) and not check_ogrn(p[k]):
            out.append(f"{name}: неверное число цифр или контрольная сумма")
    if p.get("birth_date") and not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", p["birth_date"].strip()):
        out.append("Дата рождения: укажите в виде ДД.ММ.ГГГГ")
    if p.get("email") and "@" not in p["email"]:
        out.append("Электронная почта: адрес без «@»")
    return out


def _has(p, *keys):
    return any((p.get(k) or "").strip() for k in keys)


def requirements(p, category=""):
    """Перечень сведений с отметкой наличия: [(текст, есть ли, уровень)], уровень — 'закон' (обязательно по
    ст. 131 ГПК РФ), 'если известно' (ст. 131 ГПК РФ — при наличии сведений), 'формы' (формы подачи в электронном
    виде и извещение)."""
    p = dict(p)
    role, kind = p.get("role") or "", p.get("kind") or "person"
    citizen = kind in ("person", "ip")
    out = []

    def add(text, ok, level):
        out.append((text, bool(ok), level))
    if role in PLAINTIFF:
        if citizen:
            add("Фамилия, имя (отчество — при наличии)", _has(p, "last_name") and _has(p, "first_name"), "закон")
            add("Дата рождения", _has(p, "birth_date"), "закон")
            add("Место рождения", _has(p, "birth_place"), "закон")
            add("Место жительства или место пребывания", _has(p, "reg_address", "stay_address"), "закон")
            add("Один из идентификаторов (СНИЛС, ИНН, паспорт, ОГРНИП, водительское удостоверение, СТС)",
                _has(p, *IDENTIFIERS), "закон")
        else:
            add("Наименование", _has(p, "org_name"), "закон")
            add("Адрес", _has(p, "legal_address"), "закон")
            add("ИНН", _has(p, "inn"), "закон")
            add("ОГРН", _has(p, "ogrn"), "закон")
    elif role in DEFENDANT:
        if citizen:
            add("Фамилия, имя (отчество — при наличии)", _has(p, "last_name") and _has(p, "first_name"), "закон")
            add("Место жительства или место пребывания", _has(p, "reg_address", "stay_address"), "закон")
            add("Дата и место рождения", _has(p, "birth_date") and _has(p, "birth_place"), "если известно")
            add("Место работы", _has(p, "work_place"), "если известно")
            add("Один из идентификаторов", _has(p, *IDENTIFIERS), "если известно")
        else:
            add("Наименование", _has(p, "org_name"), "закон")
            add("Адрес", _has(p, "legal_address"), "закон")
            add("ИНН", _has(p, "inn"), "если известно")
            add("ОГРН", _has(p, "ogrn"), "если известно")
    elif role == "Представитель":
        add("ФИО (наименование) представителя", _has(p, "last_name", "org_name"), "закон")
        add("Адрес представителя", _has(p, "post_address", "reg_address", "legal_address"), "закон")
        add("Документ о полномочиях (доверенность)", _has(p, "power_of_attorney"), "формы")
    else:
        add("ФИО или наименование", _has(p, "last_name", "org_name"), "закон" if role in THIRD else "формы")
        add("Адрес для извещения", _has(p, "reg_address", "legal_address", "post_address", "stay_address"), "формы")
    if p.get("is_client") and citizen:
        add("Паспорт: серия, номер, кем и когда выдан (формы подачи, доверенность)", _has(p, "passport") and _has(p, "passport_issued"), "формы")
        add("Телефон", _has(p, "phone"), "формы")
        add("Электронная почта", _has(p, "email"), "формы")
    elif role in PLAINTIFF | DEFENDANT:
        add("Телефон / электронная почта (для извещения)", _has(p, "phone", "email"), "формы")
    if category and not category.startswith("Гражданское"):
        out.append(("Вид производства — не ГПК РФ: проверьте состав сведений по ст. 125 КАС РФ / ст. 125 АПК РФ "
                    "или иному применимому закону", False, "примечание"))
    return out


def missing(p, category=""):
    return [t for t, ok, level in requirements(p, category) if not ok and level == "закон"]


# ---------------------------------------------------------------- текст для форм
def form_text(p):
    """Сведения об участнике — для переноса в формы подачи (ГАС «Правосудие», mos-gorsud.ru) и в документы."""
    p = dict(p)
    lines = [f"{p.get('role') or 'Участник'} — {KINDS.get(p.get('kind') or 'person', '')}"]
    kind = p.get("kind") or "person"
    for k, label, kinds in FIELDS:
        if kind in kinds and (p.get(k) or "").strip():
            lines.append(f"{label}: {p[k].strip()}")
    return "\n".join(lines)


def case_text(db, c):
    return "\n\n".join(form_text(p) for p in items(db, c["id"]))


# ---------------------------------------------------------------- шапка искового заявления (Word)
def _person_rows(p, rep=False):
    p = dict(p)
    rows = []
    if not rep:
        rows += [("Дата рождения:", p.get("birth_date")), ("Место рождения:", p.get("birth_place"))]
    rows += [("ИНН:", p.get("inn")), ("СНИЛС:", p.get("snils")),
             ("Паспорт:", ", ".join(x for x in (p.get("passport"), p.get("passport_issued")) if x))]
    addr = p.get("post_address") if rep else (p.get("reg_address") or p.get("stay_address"))
    rows.append(("Адрес для извещений:" if rep else "Адрес:", addr))
    out = [(l, v if (v or "").strip() else NO_DATA) for l, v in rows]
    if not rep:
        for label, key in (("ОГРНИП:", "ogrnip"), ("Место работы:", "work_place"),
                           ("Водительское удостоверение:", "driver_license")):
            if (p.get(key) or "").strip():
                out.append((label, p[key].strip()))
        if (p.get("stay_address") or "").strip() and p.get("reg_address"):
            out.append(("Место пребывания:", p["stay_address"].strip()))
    for label, key in (("Телефон:", "phone"), ("Эл. почта:", "email")):
        if (p.get(key) or "").strip():
            out.append((label, p[key].strip()))
    return out


def _org_rows(p):
    p = dict(p)
    out = [(l, (p.get(k) or "").strip() or NO_DATA) for l, k in (("Адрес:", "legal_address"), ("ИНН:", "inn"), ("ОГРН:", "ogrn"))]
    for label, key in (("КПП:", "kpp"), ("Телефон:", "phone"), ("Эл. почта:", "email")):
        if (p.get(key) or "").strip():
            out.append((label, p[key].strip()))
    return out


def shapka_blocks(db, c, rep_from_settings=True):
    """Блоки шапки: [(заголовок графы, наименование, [(реквизит, значение)])]."""
    parties = [dict(p) for p in items(db, c["id"])]
    blocks = [("", c["court_name"] or NO_DATA, [])]

    def group(roles, title):
        ps = [p for p in parties if p.get("role") in roles]
        for i, p in enumerate(ps, 1):
            label = f"{title}{f' № {i}' if len(ps) > 1 else ''}:"
            rows = _org_rows(p) if p.get("kind") in ("org", "gov") else _person_rows(p)
            blocks.append((label, display_name(p) or NO_DATA, rows))
    group(PLAINTIFF, "Истец" if any(p.get("role") == "Истец" for p in parties) else "Заявитель")
    reps = [p for p in parties if p.get("role") == "Представитель"]
    if reps:
        for p in reps:
            blocks.append(("Представитель истца:", display_name(p) or NO_DATA, _person_rows(p, rep=True)))
    elif rep_from_settings and db.get_setting("rep_name", ""):
        rp = {"last_name": db.get_setting("rep_name", ""), "post_address": db.get_setting("rep_address", ""),
              "phone": db.get_setting("rep_phone", ""), "email": db.get_setting("rep_email", "")}
        blocks.append(("Представитель истца:", rp["last_name"], _person_rows(rp, rep=True)))
    group(DEFENDANT, "Ответчик")
    group(THIRD, "Третье лицо")
    return blocks


def save_shapka(db, c, path):
    """Шапка искового заявления в Word (таблица без границ; 3922 / 5325 твипов; Times New Roman 12 пт)."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, Twips
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin, sec.right_margin, sec.top_margin, sec.bottom_margin = Mm(20), Mm(10), Mm(20), Mm(20)
    st = doc.styles["Normal"]
    st.font.name = "Times New Roman"; st.font.size = Pt(12)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
    blocks = shapka_blocks(db, c)
    rows = []
    for i, (label, name, items_) in enumerate(blocks):
        if i:
            rows.append(("", ""))                         # разделитель блоков
        rows.append((label, name))
        rows += items_
    table = doc.add_table(rows=len(rows), cols=2)
    tbl = table._tbl
    pr = tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}"); el.set(qn("w:val"), "none"); borders.append(el)
    pr.append(borders)
    ind = OxmlElement("w:tblInd"); ind.set(qn("w:w"), "108"); ind.set(qn("w:type"), "dxa"); pr.append(ind)
    layout = OxmlElement("w:tblLayout"); layout.set(qn("w:type"), "fixed"); pr.append(layout)
    for r, (label, value) in enumerate(rows):
        for col, (text, width, align) in enumerate(((label, 3922, WD_ALIGN_PARAGRAPH.RIGHT),
                                                    (value, 5325, WD_ALIGN_PARAGRAPH.JUSTIFY))):
            cell = table.cell(r, col)
            cell.width = Twips(width)
            para = cell.paragraphs[0]
            para.alignment = align
            para.paragraph_format.space_after = Pt(0)
            run = para.add_run(text or "")
            run.font.name = "Times New Roman"; run.font.size = Pt(12); run.bold = False
    doc.add_paragraph("")
    title = doc.add_paragraph("ИСКОВОЕ ЗАЯВЛЕНИЕ")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in title.runs:
        run.bold = True; run.font.size = Pt(14)
    doc.save(str(path))
    return path


def mos_applicant(db, c, party_id=None):
    """Сведения о выбранном заявителе. Не выбираем первого истца или одного из нескольких доверителей."""
    if party_id is not None:
        row = get(db, party_id)
        p = dict(row) if row is not None and row["case_id"] == c["id"] else None
    else:
        marked = marked_clients(db, c["id"])
        p = dict(marked[0]) if len(marked) == 1 else None
    if p is None:
        return None
    kind = p.get("kind") or "person"
    return {"applicant_type": {"person": "Физическое лицо", "ip": "Индивидуальный предприниматель",
                               "org": "Юридическое лицо", "gov": "Юридическое лицо"}[kind],
            "last": p.get("last_name") or "", "first": p.get("first_name") or "", "middle": p.get("middle_name") or "",
            "org_name": p.get("org_name") or "", "birth_date": p.get("birth_date") or "",
            "birth_place": p.get("birth_place") or "", "reg_address": p.get("reg_address") or p.get("legal_address") or "",
            "stay_address": p.get("stay_address") or "", "phone": p.get("phone") or "", "email": p.get("email") or "",
            "inn": p.get("inn") or "", "snils": p.get("snils") or "", "ogrn": p.get("ogrn") or p.get("ogrnip") or "",
            "passport": p.get("passport") or ""}
