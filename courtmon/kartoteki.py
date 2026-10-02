"""Картотеки (виды производства) сайтов судов на платформе sudrf.ru и нормализация УИД.

Проверенные картотеки (поля и порядок параметров сверены с запросами, сформированными самими сайтами):
  civil1 — гражданские дела, первая инстанция (Красногорский городской суд МО);
  civil2 — гражданские дела, апелляция (Московский областной суд);
  civil3 — гражданские дела, кассация (Второй КСОЮ);
  crim3  — уголовные дела, кассация (Второй КСОЮ).
Прочие картотеки (административные дела по КАС РФ, уголовные дела первой инстанции и апелляции,
производство по материалам) распознаются по заголовку карточки; их коды программа запоминает,
как только в реестре появляется карточка такой картотеки, и после этого может искать и в ней.
"""
import json
import re

KINDS = {
    "civil": "Гражданское дело (ГПК РФ)",
    "admin": "Административное дело (КАС РФ)",
    "criminal": "Уголовное дело (УПК РФ)",
    "material": "Материал по УПК РФ",
    "offense": "Дело об административном правонарушении (КоАП РФ)",
}
CATEGORY_KIND = {v: k for k, v in KINDS.items()}
INSTANCES = {1: "Первая инстанция", 2: "Апелляция", 3: "Кассация", 4: "Верховный Суд РФ", 5: "Конституционный Суд РФ"}
INSTANCE_NUM = {v: k for k, v in INSTANCES.items()}

_G1 = ["G1_PARTS__NAMESS", "g1_case__CASE_NUMBERSS", "g1_case__JUDICIAL_UIDSS", "captcha", "captchaid",
       "delo_table", "g1_case__ENTRY_DATE1D", "g1_case__ENTRY_DATE2D", "G1_CASE__JUDGE",
       "g1_case__RESULT_DATE1D", "g1_case__RESULT_DATE2D", "G1_CASE__RESULT", "G1_CASE__BUILDING_ID",
       "G1_CASE__COURT_STRUCT", "G1_EVENT__EVENT_NAME", "G1_EVENT__EVENT_DATEDD", "G1_PARTS__PARTS_TYPE",
       "G1_PARTS__INN_STRSS", "G1_PARTS__KPP_STRSS", "G1_PARTS__OGRN_STRSS", "G1_PARTS__OGRNIP_STRSS",
       "G1_RKN_ACCESS_RESTRICTION__RKN_REASON", "g1_rkn_access_restriction__RKN_RESTRICT_URLSS",
       "g1_requirement__ACCESSION_DATE1D", "g1_requirement__ACCESSION_DATE2D", "G1_REQUIREMENT__CATEGORY",
       "g1_requirement__ESSENCESS", "g1_requirement__JOIN_END_DATE1D", "g1_requirement__JOIN_END_DATE2D",
       "G1_REQUIREMENT__PUBLICATION_ID", "G1_DOCUMENT__PUBL_DATE1D", "G1_DOCUMENT__PUBL_DATE2D",
       "G1_CASE__VALIDITY_DATE1D", "G1_CASE__VALIDITY_DATE2D", "G1_ORDER_INFO__ORDER_DATE1D",
       "G1_ORDER_INFO__ORDER_DATE2D", "G1_ORDER_INFO__ORDER_NUMSS", "G1_ORDER_INFO__EXTERNALKEYSS",
       "G1_ORDER_INFO__STATE_ID", "G1_ORDER_INFO__RECIP_ID"]
_G2 = ["G2_PARTS__NAMESS", "g2_case__CASE_NUMBERSS", "g2_case__JUDICIAL_UIDSS", "captcha", "captchaid",
       "delo_table", "g2_case__ENTRY_DATE1D", "g2_case__ENTRY_DATE2D", "G2_CASE__COURT_I_REGION_ID",
       "G2_CASE__COURT_I", "G2_CASE__CASE_NUMBER_ISS", "G2_CASE__M_SUB_TYPE", "G2_CASE__JUDGE",
       "g2_case__RESULT_DATE1D", "g2_case__RESULT_DATE2D", "G2_CASE__RESULT", "G2_CASE__BUILDING_ID",
       "G2_CASE__JUDGE_I", "G2_CASE__COURT_STRUCT", "G2_EVENT__EVENT_NAME", "G2_EVENT__EVENT_DATEDD",
       "G2_PARTS__PARTS_TYPE", "G2_PARTS__INN_STRSS", "G2_PARTS__KPP_STRSS", "G2_PARTS__OGRN_STRSS",
       "G2_PARTS__OGRNIP_STRSS", "G2_DOCUMENT__PUBL_DATE1D", "G2_DOCUMENT__PUBL_DATE2D",
       "G2_DOCUMENT__VALIDITY_DATE1D", "G2_DOCUMENT__VALIDITY_DATE2D", "G2_RKN_ACCESS_RESTRICTION__RKN_REASON",
       "g2_rkn_access_restriction__RKN_RESTRICT_URLSS", "G2_ORDER_INFO__ORDER_DATE1D",
       "G2_ORDER_INFO__ORDER_DATE2D", "G2_ORDER_INFO__ORDER_NUMSS", "G2_ORDER_INFO__EXTERNALKEYSS",
       "G2_ORDER_INFO__STATE_ID", "G2_ORDER_INFO__RECIP_ID"]
_G33 = ["G33_PARTS__NAMESS", "g33_case__CASE_NUMBERSS", "g33_case__JUDICIAL_UIDSS", "delo_table",
        "g33_case__ENTRY_DATE1D", "g33_case__ENTRY_DATE2D", "G33_CASE__COURT_I_REGION_ID", "G33_CASE__COURT_I",
        "G33_CASE__CASE_NUMBER_ISS", "g33_case__RESULT_DATE_I1D", "g33_case__RESULT_DATE_I2D",
        "G33_CASE__M_SUB_TYPE", "G33_CASE__WRIT_TYPE", "G33_CASE__VSRFID_NOTPOST", "G33_CASE__JUDGE",
        "g33_case__RESULT_DATE1D", "g33_case__RESULT_DATE2D", "G33_CASE__RESULT",
        "G33_CASE__RESULT_FOR_I_VERDICT_ID", "G33_CASE__RESULT_FOR_A_VERDICT_ID", "G33_CASE__BUILDING_ID",
        "G33_CASE__COURT_STRUCT", "G33_CASE__JUDGE_I", "G33_EVENT__EVENT_NAME", "G33_EVENT__EVENT_DATEDD",
        "G33_PARTS__PARTS_TYPE", "G33_PARTS__INN_STRSS", "G33_PARTS__KPP_STRSS", "G33_PARTS__OGRN_STRSS",
        "G33_PARTS__OGRNIP_STRSS", "G33_RKN_ACCESS_RESTRICTION__RKN_REASON",
        "g33_rkn_access_restriction__RKN_RESTRICT_URLSS", "G3_DOCUMENT__PUBL_DATE1D", "G3_DOCUMENT__PUBL_DATE2D",
        "G3_DOCUMENT__VALIDITY_DATE1D", "G3_DOCUMENT__VALIDITY_DATE2D"]
_U33 = ["U33_DEFENDANT__NAMESS", "u33_case__CASE_NUMBERSS", "u33_case__JUDICIAL_UIDSS", "delo_table",
        "u33_case__ENTRY_DATE1D", "u33_case__ENTRY_DATE2D", "U33_CASE__COURT_I_REGION_ID", "U33_CASE__COURT_I",
        "U33_CASE__CASE_NUMBER_ISS", "u33_case__RESULT_DATE_I1D", "u33_case__RESULT_DATE_I2D",
        "U33_CASE__WRIT_TYPE", "U33_CASE__VSRFID_NOTPOST", "U33_CASE__JUDGE", "u33_case__RESULT_DATE1D",
        "u33_case__RESULT_DATE2D", "U33_CASE__RESULT", "U33_CASE__BUILDING_ID", "U33_CASE__COURT_STRUCT",
        "U33_CASE__JUDGE_I", "U33_EVENT__EVENT_NAME", "U33_EVENT__EVENT_DATEDD", "U33_DEFENDANT__LAW_ARTICLESS",
        "U33_DEFENDANT__M_SUB_TYPE", "U33_DEFENDANT__RESULT", "U33_PARTS__PARTS_TYPE", "U33_PARTS__INN_STRSS",
        "U33_PARTS__KPP_STRSS", "U33_PARTS__OGRN_STRSS", "U33_PARTS__OGRNIP_STRSS", "U3_DOCUMENT__PUBL_DATE1D",
        "U3_DOCUMENT__PUBL_DATE2D", "U3_DOCUMENT__VALIDITY_DATE1D", "U3_DOCUMENT__VALIDITY_DATE2D"]

VERIFIED = {
    "civil1": {"kind": "civil", "inst": 1, "delo_id": "1540005", "new": "0", "table": "g1_case", "fields": _G1},
    "civil2": {"kind": "civil", "inst": 2, "delo_id": "5", "new": "5", "table": "g2_case", "fields": _G2},
    "civil3": {"kind": "civil", "inst": 3, "delo_id": "2800001", "new": "2800001", "table": "g33_case", "fields": _G33},
    "criminal3": {"kind": "criminal", "inst": 3, "delo_id": "2450001", "new": "2450001", "table": "u33_case", "fields": _U33},
}


def title_of(k):
    kd = {"civil": "Гражданские дела", "admin": "Административные дела (КАС РФ)", "criminal": "Уголовные дела",
          "material": "Производство по материалам", "offense": "Дела об АП"}[k["kind"]]
    return kd + ("" if k["kind"] == "material" else " — " + INSTANCES[k["inst"]].lower())


def fix_category(c, url=None, number=None):
    """Вид дела, если в карточке указан вид по умолчанию (гражданское дело), а адрес или номер указывают на другой.
    Возвращает новое значение или None."""
    if (c["category"] or KINDS["civil"]) != KINDS["civil"]:
        return None
    k = kind_hint(url if url is not None else c["url"], number if number is not None else c["number"])
    return KINDS[k] if k and k != "civil" else None


def kind_hint(url="", number=""):
    """Вид дела по адресу карточки и номеру дела, когда заголовок карточки его не называет (портал mos-gorsud.ru:
    разделы /kas/, appeal-admin, cassation-admin; номера 2а-, 02а-, 33а-, 8а-, Ма-). None — признаков нет."""
    u = (url or "").lower()
    n = (number or "").strip().lower().replace(" ", "")
    if re.search(r"/(kas|admin)[/-]|-admin/|appeal-admin|cassation-admin", u) or re.match(r"^(0?2а|33а|8а|ма|3а|88а)-", n):
        return "admin"
    if re.match(r"^3/\d+-", n):
        return "material"
    if re.search(r"/(uk|criminal)[/-]|-criminal/|appeal-criminal|cassation-criminal", u) or re.match(r"^(0?1-|7у-|22-|10-)", n):
        return "criminal"
    if re.search(r"/(koap|adm-offense|administrative-offense)[/-]", u):
        return "offense"
    return None


def classify_title(title: str):
    """Заголовок карточки/картотеки -> (вид, инстанция). Например: «Уголовные дела - кассация» -> ('criminal', 3)."""
    t = (title or "").lower()
    if "материал" in t:
        kind = "material"
    elif "административн" in t and ("кас" in t or "административные дела" in t) and "правонаруш" not in t:
        kind = "admin"
    elif "правонаруш" in t or "коап" in t:
        kind = "offense"
    elif "уголовн" in t:
        kind = "criminal"
    elif "гражданск" in t:
        kind = "civil"
    else:
        kind = None
    if "кассац" in t or "вступивш" in t:
        inst = 3
    elif "апелляц" in t:
        inst = 2
    elif "первая инстанция" in t or kind == "material":
        inst = 1
    else:
        inst = None
    return kind, inst


def key_of(kind, inst):
    return f"{kind}{inst if kind != 'material' else 1}"


def learned(db):
    try:
        return json.loads(db.get_setting("kartoteki_learned", "{}") or "{}")
    except ValueError:
        return {}


def learn(db, title, delo_id, new=None):
    """Запоминает код картотеки, увиденный в карточке дела."""
    kind, inst = classify_title(title)
    if not kind or not inst or not delo_id:
        return
    key = key_of(kind, inst)
    if key in VERIFIED:
        return
    data = learned(db)
    rec = data.get(key, {})
    if rec.get("delo_id") == delo_id and (new is None or rec.get("new") == new):
        return
    data[key] = {"kind": kind, "inst": inst, "delo_id": delo_id, "new": new or rec.get("new") or delo_id}
    db.set_setting("kartoteki_learned", json.dumps(data, ensure_ascii=False))


def get(db, key):
    if key in VERIFIED:
        return dict(VERIFIED[key], key=key, verified=True)
    rec = learned(db).get(key)
    return dict(rec, key=key, verified=False) if rec else None


def for_case(db, category, level):
    """Картотека поиска для вида дела и уровня суда."""
    kind = CATEGORY_KIND.get(category, "civil")
    inst = {"district": 1, "regional": 2, "cassation": 3}.get(level, 1)
    if kind == "material" and inst > 1:
        kind = "criminal"   # жалобы на материалы (например, по ст. 125 УПК РФ) рассматриваются в уголовной картотеке
    return get(db, key_of(kind, inst))


def for_case_any(court, category):
    """Картотека для суда (без базы данных — только проверенные): для загрузки карточки по УИД."""
    kind = CATEGORY_KIND.get(category, "civil")
    inst = {"district": 1, "regional": 2, "cassation": 3}.get(court["level"], 1)
    if kind == "material" and inst > 1:
        kind = "criminal"
    k = VERIFIED.get(key_of(kind, inst))
    return dict(k, key=key_of(kind, inst)) if k else None


def available(db, level=None):
    """Картотеки, в которых можно искать (проверенные и запомненные), с учётом уровня суда."""
    keys = list(VERIFIED) + [k for k in learned(db) if k not in VERIFIED]
    out = [get(db, k) for k in keys]
    if level:
        need = {"district": 1, "regional": 2, "cassation": 3}[level]
        out = [k for k in out if k["inst"] == need]
    return out


# ---------- УИД ----------
_LOOKALIKE = str.maketrans("АВЕКМНОРСТХУавекмнорстху", "ABEKMHOPCTXYABEKMHOPCTXY")
UID_FULL = re.compile(r"^\d{2}[A-Z]{2}\d{4}-\d{2}-\d{4}-\d{6}-\d{2}$")


# коды вида суда в УИД (по маске поля УИД на сайтах судов)
UID_CODES = {"VS", "KJ", "AJ", "OS", "RS", "KV", "AV", "OV", "GV", "AO", "AA", "AS", "UD", "KS", "US", "GU", "MS", "IC"}
_KEYBOARD = str.maketrans("ЙЦУКЕНГШЩЗФЫВАПРОЛДЯЧСМИТЬйцукенгшщзфывапролдячсмить",
                          "QWERTYUIOPASDFGHJKLZXCVBNMQWERTYUIOPASDFGHJKLZXCVBNM")
_RUS_ABBR = {"РС": "RS", "ОС": "OS", "МС": "MS", "КС": "KS"}   # «районный суд», «областной суд» и т. п.


def normalize_uid(s: str) -> str:
    """Приводит УИД к виду 50RS0021-01-2025-011157-08: заглавные латинские буквы, любые тире — дефисы,
    пробелы удаляются, при вводе без дефисов они расставляются. Кириллические буквы в коде вида суда
    распознаются как сокращение («РС» — RS), как буквы-«двойники» либо как набор в русской раскладке."""
    if not s:
        return ""
    t = s.strip().upper()
    t = re.sub(r"[‐‑‒–—―−]", "-", t)
    m = re.match(r"^(\s*\d{2})([А-ЯЁA-Z]{2})", t)
    if m and not m.group(2).isascii():
        letters = m.group(2)
        cands = [_RUS_ABBR.get(letters), letters.translate(_LOOKALIKE), letters.translate(_KEYBOARD)]
        good = next((c for c in cands if c and c in UID_CODES), None)
        t = m.group(1) + (good or letters.translate(_LOOKALIKE)) + t[m.end():]
    t = re.sub(r"\s+", "", t)
    if UID_FULL.match(t):
        return t
    raw = re.sub(r"[^0-9A-Z]", "", t)
    if re.fullmatch(r"\d{2}[A-Z]{2}\d{18}", raw):
        return f"{raw[:8]}-{raw[8:10]}-{raw[10:14]}-{raw[14:20]}-{raw[20:22]}"
    return t


def uid_region(uid: str) -> str:
    return (uid or "")[:2]
