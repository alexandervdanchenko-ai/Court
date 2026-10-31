"""Зависшие обращения и документы: поданные через ГАС «Правосудие» и личный кабинет mos-gorsud.ru, по которым нет
движения дольше обычного срока. Для каждого — подходящий шаблон обращения ИИ-помощника (ai_tasks).

Сроки ниже — ориентиры для напоминания пользователю, а не нормативные сроки: нормативные сроки и нормы для текста
обращения указаны в шаблонах."""
import json
import re
from datetime import datetime

FINAL_GAS = ("Направлен ответ", "Отклонено", "Приобщено к материалам дела", "Возвращено", "Отозвано")
TPL_REG = "Документ, поданный в электронном виде, не зарегистрирован / не передан судье"
TPL_WRIT = "Не выдан исполнительный лист"
TPL_COPY = "Не направлена (не выдана) копия решения / судебного акта"
TPL_REQ = "Не рассмотрено заявление (ходатайство) по делу"
TPL_APPEAL = "Дело не направлено в апелляционную (кассационную) инстанцию"
TPL_REPEAT = "Повторное обращение: ответ не по существу (в вышестоящий суд)"
TPL_ACCESS = "Не предоставлено ознакомление с материалами дела"


def _date(s):
    m = re.search(r"(\d{2})\.(\d{2})\.(\d{4})(?:\s+(\d{2}):(\d{2}))?", s or "")
    if not m:
        return None
    return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)), int(m.group(4) or 0), int(m.group(5) or 0))


def _last_status_time(row):
    try:
        hist = json.loads(row["history"] or "[]")
    except ValueError:
        hist = []
    times = [_date(h.get("time")) for h in hist if isinstance(h, dict)]
    times = [t for t in times if t]
    return max(times) if times else _date(row["reg_date"])


TPL_ACCEPT = "Иск (заявление) не принят к производству в срок"

# Отметки пользователя: статус обращения в ГАС «Правосудие» по жалобам по 59-ФЗ почти никогда не меняется (ответ
# приходит почтой), поэтому без отметки такие обращения висели бы в списке всегда.
MARKS = {"answered": "ответ получен", "closed": "закрыто", "repeated": "подано повторное обращение",
         "refiled": "документ подан повторно"}
REPEAT_DAYS = 30          # после повторного обращения — снова напомнить через этот срок


def item_key(source, number, filed=""):
    return f"{'gas' if source.startswith('ГАС') else 'lk'}:{number or filed or ''}"


def marks(db):
    try:
        return json.loads(db.get_setting("stale_marks", "") or "{}")
    except ValueError:
        return {}


def set_mark(db, key, mark, note="", now=None):
    """Отметка по зависшему обращению (key — из report: item_key); mark=None — снять отметку."""
    m = marks(db)
    if mark is None:
        m.pop(key, None)
    else:
        if mark not in MARKS:
            raise ValueError("отметка: " + ", ".join(MARKS))
        m[key] = {"mark": mark, "note": note or "", "date": (now or datetime.now()).strftime("%d.%m.%Y")}
    db.set_setting("stale_marks", json.dumps(m, ensure_ascii=False))
    return m.get(key)


def _hidden(m, key, now):
    x = m.get(key)
    if not x:
        return False
    if x.get("mark") == "repeated":
        d = _date(x.get("date"))
        return d is not None and (now - d).days < REPEAT_DAYS
    return True


def _gas_rule(kind, status):
    """(порог в днях, шаблон, пояснение) для обращения ГАС «Правосудие» в текущем статусе.
    Статус «Зарегистрировано» на портале часто не меняется и после рассмотрения документа, поэтому для документов по делу
    дополнительно проверяется движение дела (см. report)."""
    k = (kind or "").lower()
    if status in ("Отправлено в суд", "Проверка ЭП пройдена"):
        return 3, TPL_REG, "документ не зарегистрирован судом"
    if status not in ("Зарегистрировано", "Передано на рассмотрение судье"):
        return None
    if "обращение гражданина" in k:
        return 30, TPL_REPEAT, ("ответ через ГАС «Правосудие» не поступил в 30-дневный срок (ст. 12 Федерального закона "
                                "№ 59-ФЗ) — проверьте почту и электронную почту")
    if "исполнительного листа" in k:
        return 10, TPL_WRIT, "нет сведений о выдаче исполнительного листа"
    if "копи" in k:
        return 10, TPL_COPY, "нет сведений о выдаче копии судебного акта"
    if "исковое заявление" in k or "административное исковое" in k:
        return 14, TPL_ACCEPT, "нет сведений о принятии заявления к производству (дела с этим заявлением нет в реестре)"
    if "апелляционн" in k or "частная жалоба" in k:
        return 45, TPL_APPEAL, "нет сведений о направлении дела с жалобой в вышестоящий суд"
    if "кассационн" in k:
        return 30, TPL_REQ, "нет сведений о принятии кассационной жалобы к производству"
    return 30, TPL_REQ, "нет сведений о рассмотрении заявления"


_EVENT_HINTS = {TPL_WRIT: r"исполнительн", TPL_COPY: r"копи|направлен|выдан", TPL_APPEAL: r"апелляц|вышестоящ|направлено в",
                TPL_REQ: r"заседани|определени|рассмотр|удовлетвор|отказ", TPL_ACCEPT: r"принят|возбужд|подготовк"}


def _moved(db, case_id, since, tpl):
    """По делу после подачи документа есть событие, указывающее на его рассмотрение."""
    if not case_id or tpl not in _EVENT_HINTS:
        return False
    for e in db.conn.execute("SELECT event_date, name, result FROM events WHERE case_id = ? AND COALESCE(removed, 0) = 0",
                             (case_id,)):
        d = _date(e["event_date"])
        if d and d.date() >= since.date() and re.search(_EVENT_HINTS[tpl], f"{e['name']} {e['result'] or ''}", re.I):
            return True
    return False


def report(db, min_days=None, now=None, max_age=180):
    """{'items': [...], 'total': n} — зависшие обращения, самые давние сначала."""
    now = now or datetime.now()
    items = []
    mk = marks(db)
    for r in db.conn.execute("SELECT * FROM gas_appeals"):
        if r["status"] in FINAL_GAS:
            continue
        rule = _gas_rule(r["kind"], r["status"])
        if not rule:
            continue
        limit, tpl, why = rule
        since = _last_status_time(r)
        if since is None:
            continue
        days = (now - since).days
        filed = _date(r["reg_date"]) or since
        if days < (min_days or limit) or (now - filed).days > max_age:
            continue
        if tpl == TPL_ACCEPT and r["case_id"]:
            continue                       # заявление уже стало делом реестра
        if _moved(db, r["case_id"], filed, tpl):
            continue
        if _hidden(mk, item_key("ГАС", r["number"], r["reg_date"]), now):
            continue
        items.append({"key": item_key("ГАС", r["number"], r["reg_date"]),
                      "source": "ГАС «Правосудие»", "number": r["number"], "filed": r["reg_date"], "court": r["court"],
                      "case_number": r["case_number"], "case_id": r["case_id"], "kind": r["kind"], "status": r["status"],
                      "days_in_status": days, "problem": why, "template": tpl})
    for r in db.conn.execute("SELECT * FROM mos_lk"):
        st = r["status"] or ""
        filed = _date(r["filed"])
        if filed is None or (now - filed).days > max_age:
            continue
        days = (now - filed).days
        if r["kind"] == "access":
            if re.search(r"предоставлен|отказ", st, re.I):
                continue
            limit, tpl, why = 10, TPL_ACCESS, "ходатайство об ознакомлении не рассмотрено"
        elif st.startswith("Зарегистрирован"):
            limit, tpl, why = 7, TPL_REG, "документ зарегистрирован, но не приобщён к делу"
            if _moved(db, r["case_id"], filed, TPL_REQ):
                continue
        elif st.startswith("Технический отказ"):
            limit, tpl, why = 0, None, "технический отказ в приёме документа — подать документ повторно"
            if days > 30:
                continue
        else:
            continue
        if days < (min_days or limit):
            continue
        if _hidden(mk, item_key("lk", r["number"], r["filed"]), now):
            continue
        items.append({"key": item_key("lk", r["number"], r["filed"]), "source": "mos-gorsud.ru", "number": r["number"], "filed": r["filed"], "court": r["court"],
                      "case_number": r["case_number"], "case_id": r["case_id"],
                      "kind": "ходатайство об ознакомлении" if r["kind"] == "access" else "документ",
                      "status": st, "days_in_status": days, "problem": why, "template": tpl})
    items.sort(key=lambda x: -x["days_in_status"])
    return {"total": len(items), "items": [{k: v for k, v in x.items() if v not in (None, "")} for x in items]}
