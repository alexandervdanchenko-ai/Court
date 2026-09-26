"""Проверка дел на сайтах судов и выявление изменений."""
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from . import kartoteki as K
from . import sudrf
from .paths import cases_root

HEARING_RE = re.compile(r"заседани|собеседовани|подготовка дела", re.I)
FINAL_RE = re.compile(r"удовлетвор|отказано|прекращено|оставлен без рассмотрения|возвращ|вынесено решение|рассмотрено", re.I)
SUSPEND_RE = re.compile(r"приостановлен", re.I)


class NeedsCaptcha(Exception):
    """Для дела неизвестна ссылка на карточку; её нужно один раз найти поиском (с капчей)."""


def safe_name(s: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\n\r\t]+', "-", s or "").strip(" .")
    return (s or "без названия")[:120]


def case_folder(c) -> Path:
    """Папка дела: указанная в карточке (например, существующая папка в OneDrive), иначе —
    «Папка для дел\Доверитель\Номер дела»."""
    own = (c["folder"] if "folder" in c.keys() else "") or ""
    if own and Path(own).exists():
        return Path(own)
    p = cases_root() / safe_name(c["client"] or "Без доверителя") / safe_name(c["number"] or c["uid"] or f"дело {c['id']}")
    p.mkdir(parents=True, exist_ok=True)
    return p


def suggest_folder(c):
    """Поиск существующей папки дела в «Папке для дел» по номеру дела или фамилии доверителя (до 3 уровней)."""
    root = cases_root()
    keys = []
    num = (c["number"] or "").split("~")[0].strip()
    if num:
        keys.append(num.replace("/", "-").lower()); keys.append(num.split("/")[0].lower())
    if c["client"]:
        keys.append(c["client"].split()[0].lower())
    best = None
    try:
        for depth, pattern in ((1, "*"), (2, "*/*"), (3, "*/*/*")):
            for d in root.glob(pattern):
                if not d.is_dir():
                    continue
                name = d.name.lower().replace("/", "-")
                score = sum(2 if k and k == keys[0] and k in name else 1 for k in keys if k and k in name)
                if score and (best is None or score > best[0]):
                    best = (score, d)
    except OSError:
        return None
    return str(best[1]) if best else None


def _dt(date, time_="00:00"):
    try:
        return datetime.strptime(f"{date} {time_ or '00:00'}", "%d.%m.%Y %H:%M")
    except ValueError:
        return None


def _num(n):
    return (n or "").split("~")[0].strip().lower()


def pick_row(rows, number="", uid=""):
    """Выбор строки результатов поиска, соответствующей делу; при неоднозначности — None."""
    if number:
        exact = [r for r in rows if _num(r.number) == _num(number) or _num(r.number).startswith(_num(number) + " ")]
        if len(exact) == 1:
            return exact[0]
    if len(rows) == 1:
        return rows[0]
    return None


def court_of(db, c):
    return db.court(c["court_id"]) if c["court_id"] else None


def uid_candidates(session, court, uid, kart):
    """Карточки дел с данным УИД на сайте суда (без капчи): переход по УИД, а для кассационных
    судов с проверенной картотекой — поиск по УИД через форму (капчи там нет)."""
    uid = K.normalize_uid(uid)
    vnkod = court["vnkod"] or sudrf.KNOWN_VNKOD.get(urlparse(sudrf.base_url(court["url"])).netloc.lower().replace("--", "."))
    if court["level"] == "district":
        vnkod = uid[:8]
    if vnkod:
        url = sudrf.uid_lookup_url(court["url"], uid, vnkod, kart["delo_id"])
    elif kart.get("fields") and "captcha" not in kart["fields"]:
        url = sudrf.search_url(court["url"], kart, uid=uid)
    else:
        return []
    html = session.get(url)
    try:
        card = sudrf.parse_card(html, url)
        return [(url, card)] if K.normalize_uid(card.uid) == uid else []
    except sudrf.SudrfError:
        pass
    out = []
    for row in sudrf.parse_search(html, url)[:6]:
        card = sudrf.parse_card(session.get(row.url), row.url)
        if K.normalize_uid(card.uid) == uid:
            out.append((row.url, card))
    return out


def resolve_card_url(session, db, c):
    """Ссылка на карточку дела: из дела, либо переход по УИД (без капчи) с проверкой совпадения УИД."""
    if c["url"] and sudrf.is_card_url(c["url"]):
        return c["url"]
    court = court_of(db, c)
    if c["uid"] and court and court["url"]:
        kart = K.for_case(db, c["category"], court["level"])
        if kart:
            found = uid_candidates(session, court, c["uid"], kart)
            if found:
                return found[0][0]
    raise NeedsCaptcha()


def _region_ok(court, uid, fi_court=""):
    """Суд подходит по региону: 50 — Московская область, 77 — Москва; кассационные — любые."""
    if court["level"] == "cassation":
        return True
    from .courts_seed import REGION_CODES
    reg = REGION_CODES.get(K.uid_region(uid))
    return reg is None or court["region"] == reg


def find_all_instances(session, db, c):
    """Поиск того же дела (по УИД) во всех инстанциях, где его ещё нет в реестре; капча не требуется.
    Возвращает список (суд, ссылка, карточка)."""
    uid = K.normalize_uid(c["uid"] or "")
    if not uid:
        raise sudrf.SudrfError("У дела не указан УИД; другие инстанции можно найти поиском по номеру дела "
                               "первой инстанции (апелляция, кассация) или связать дела вручную.")
    from .chains import members, court_stem
    chain, _ = members(db, c["id"])
    have_levels = {x["court_level"] for x in chain}
    known = {x["url"] for x in db.cases() if x["url"]}
    fi_courts = {court_stem(x["fi_court"]) for x in chain if x["fi_court"]}
    kind_cat = c["category"]
    out, errors = [], []
    for court in db.courts():
        if court["platform"] != "sudrf" or not court["url"] or not court["enabled"] and court["level"] == "district":
            continue
        if court["level"] in have_levels and court["level"] != "cassation":
            continue
        if not _region_ok(court, uid):
            continue
        if court["level"] == "district":
            # суд первой инстанции: код суда совпадает с началом УИД либо суд назван в карточке вышестоящего суда
            if not (court["vnkod"] == uid[:8] or court_stem(court["name"]) in fi_courts):
                continue
        kart = K.for_case(db, kind_cat, court["level"])
        if not kart:
            continue
        try:
            for url, card in uid_candidates(session, court, uid, kart):
                dup = any(url == u or (cc["id"] == court["id"] and k.number == card.number) for cc, u, k in out)
                if url not in known and not dup:
                    out.append((court, url, card))
        except sudrf.SudrfError as ex:
            errors.append(f"{court['name']}: {ex}")
    return out, errors


def find_other_instances(session, db, c):
    """Совместимость с предыдущей версией."""
    return find_all_instances(session, db, c)[0]


# виды изменений (столбец «Вид изменения» журнала)
KIND_FIRST = "Первая загрузка"
KIND_EVENT_NEW = "Новое событие"
KIND_HEARING = "Назначено заседание"
KIND_EVENT_CHANGED = "Изменено событие"
KIND_EVENT_REMOVED = "Удалено событие"
KIND_ACT = "Судебный акт"
KIND_ACT_REMOVED = "Судебный акт снят с публикации"
KIND_HEARING_DATE = "Дата заседания"
KIND_JUDGE = "Судья"
KIND_STATE = "Состояние дела"
KIND_PARTIES = "Участники"
KIND_INFO = "Сведения о деле"
KIND_NUMBER = "Номер / УИД"
KIND_COURT = "Суд"
KIND_ERROR = "Ошибка"


def _ev_text(ev):
    parts = [ev.name, f"{ev.date} {ev.time}".strip()]
    if ev.place:
        parts.append(ev.place)
    if ev.result:
        parts.append("результат: " + ev.result)
    if ev.basis:
        parts.append("основание: " + ev.basis)
    return " — ".join(p for p in parts if p)


def _fmt_dt(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M").strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError):
        return s or "—"


def _sync_events(db, cid, card, first_load, changes):
    """Сравнение движения дела на сайте с сохранённым: новые, изменённые и удалённые с сайта события."""
    stored = {}
    for r in db.all_events(cid):
        stored.setdefault(r["ekey"] or f"{r['name']}|{r['event_date']}|{r['event_time']}", []).append(r)
    seen_ids = set()
    added = 0
    for ev in card.events:
        key = f"{ev.name}|{ev.date}|{ev.time}"
        cands = [r for r in stored.get(key, []) if r["id"] not in seen_ids]
        details = db.ev_details(ev)
        if not cands:
            if db.add_event(cid, ev):
                added += 1
                if not first_load:
                    kind = KIND_HEARING if HEARING_RE.search(ev.name) and (_dt(ev.date, ev.time) or datetime.min) >= datetime.now() \
                        else KIND_EVENT_NEW
                    changes.append((kind, _ev_text(ev)))
            continue
        same = next((r for r in cands if (r["result"] or "") == details), None)
        r = same or cands[0]
        seen_ids.add(r["id"])
        if r["removed"]:
            db.set_event_removed(r["id"], 0)
            changes.append((KIND_EVENT_NEW, "Событие снова опубликовано на сайте: " + _ev_text(ev)))
        if same is None:
            old = r["result"] or "без результата"
            db.update_event(r["id"], ev)
            changes.append((KIND_EVENT_CHANGED, f"{ev.name} {ev.date} {ev.time}".strip()
                            + f": было «{old}», стало «{details or 'без результата'}»"))
    # события, исчезнувшие с сайта
    if card.events:     # пустое движение — скорее сбой страницы, чем удаление всего
        for rows in stored.values():
            for r in rows:
                if r["id"] not in seen_ids and not r["removed"]:
                    key_found = any(f"{e.name}|{e.date}|{e.time}" == r["ekey"] for e in card.events)
                    if key_found and r["ekey"] in stored and len(stored[r["ekey"]]) > 1:
                        continue
                    if not key_found:
                        db.set_event_removed(r["id"], 1)
                        changes.append((KIND_EVENT_REMOVED, f"С сайта удалено событие: {r['name']} {r['event_date']} "
                                                           f"{r['event_time'] or ''}".strip()
                                        + (f" ({r['result']})" if r["result"] else "")))
    db.commit()
    return added


def _diff_snapshot(old, new, changes):
    """Сравнение сведений карточки (вкладки «Дело», «Рассмотрение в нижестоящем суде» и др.) и участников."""
    oi, ni = old.get("info", {}), new.get("info", {})
    for k in sorted(set(oi) | set(ni)):
        a, b = oi.get(k), ni.get(k)
        if a == b:
            continue
        kind = KIND_JUDGE if k.endswith("Судья") and ":" not in k else KIND_INFO
        if a is None:
            changes.append((kind, f"Появились сведения «{k}»: {b}"))
        elif b is None:
            changes.append((kind, f"Удалены сведения «{k}» (было: {a})"))
        else:
            changes.append((kind, f"Изменено «{k}»: было «{a}», стало «{b}»"))
    op, np_ = {tuple(x) for x in old.get("parties", [])}, {tuple(x) for x in new.get("parties", [])}
    for role, name in sorted(np_ - op):
        changes.append((KIND_PARTIES, f"Новый участник: {role.capitalize()} — {name}"))
    for role, name in sorted(op - np_):
        changes.append((KIND_PARTIES, f"Исключён участник: {role.capitalize()} — {name}"))
    oa, na = set(old.get("acts", [])), set(new.get("acts", []))
    for name in sorted(oa - na):
        changes.append((KIND_ACT_REMOVED, f"Судебный акт «{name}» больше не опубликован на сайте (сохранённая копия остаётся в папке дела)"))
    if old.get("number") and new.get("number") and old["number"] != new["number"]:
        changes.append((KIND_NUMBER, f"Изменился номер дела: было «{old['number']}», стало «{new['number']}»"))


def apply_card(db, c, card: sudrf.CaseCard, session, download_acts=True):
    """Сохраняет сведения карточки; возвращает список описаний изменений вида «Вид: подробности».
    В журнал изменение записывается с видом (новое событие, дата заседания, судья, судебный акт и т. д.)."""
    import json
    cid = c["id"]
    first_load = db.events_count(cid) == 0
    changes = []       # (вид, подробности)
    added = _sync_events(db, cid, card, first_load, changes)
    if first_load and added:
        changes.append((KIND_FIRST, f"Сведения о деле загружены с сайта суда: событий в движении — {added}"
                                    + (f", участников — {len(card.parties)}" if card.parties else "")))

    snap_new = {"info": card.info, "parties": [list(p) for p in card.parties],
                "acts": [n for n, _k, _b in card.inline_acts] + [n for n, _u in card.acts], "number": card.number}
    old_raw = c["site_snapshot"] if "site_snapshot" in c.keys() else None
    if old_raw and not first_load:
        try:
            _diff_snapshot(json.loads(old_raw), snap_new, changes)
        except ValueError:
            pass

    fields = {"last_checked": datetime.now().strftime("%Y-%m-%d %H:%M"), "url": card.url,
              "site_snapshot": json.dumps(snap_new, ensure_ascii=False)}
    # суд определяется по адресу сайта (исправляет ошибочно выбранный суд)
    host_court = db.court_by_host(urlparse(card.url).netloc) or db.ensure_court(card.url, card)
    if host_court and host_court["id"] != c["court_id"]:
        fields["court_id"] = host_court["id"]
        changes.append((KIND_COURT, f"Суд уточнён по адресу сайта: было «{c['court_name'] or 'не указан'}», "
                                    f"стало «{host_court['name']}»"))
    court = host_court or court_of(db, c)
    if court and card.vnkod and not court["vnkod"]:
        db.update_court(court["id"], vnkod=card.vnkod)
    # картотека: вид дела и инстанция — по заголовку карточки; код картотеки запоминается
    kind, inst = K.classify_title(card.title)
    if inst and K.INSTANCES[inst] != c["instance"]:
        fields["instance"] = K.INSTANCES[inst]
    if kind and K.KINDS[kind] != c["category"]:
        fields["category"] = K.KINDS[kind]
    K.learn(db, card.title, card.delo_id, card.new)
    if card.uid:
        u = K.normalize_uid(card.uid)
        if u != (c["uid"] or ""):
            fields["uid"] = u
            if c["uid"] and not first_load:
                changes.append((KIND_NUMBER, f"Изменился УИД: было «{c['uid']}», стало «{u}»"))
    fi_num = card.lower("Номер дела в первой инстанции")
    fi_court = card.lower("Суд (судебный участок) первой инстанции")
    if fi_num:
        fields["fi_number"] = fi_num
    if fi_court:
        fields["fi_court"] = fi_court
    if card.info.get("Дата поступления"):
        fields["entry_date"] = card.info["Дата поступления"]
    dd = card.info.get("Дата рассмотрения") or card.info.get("Дата решения")
    if dd:
        fields["decision_date"] = dd
    if card.info.get("Судья"):
        fields["judge"] = card.info["Судья"]
        if c["judge"] and c["judge"] != card.info["Судья"] and not old_raw and not first_load:
            changes.append((KIND_JUDGE, f"Сменился судья: было «{c['judge']}», стало «{card.info['Судья']}»"))
    if card.number and card.number != (c["number"] or ""):
        fields["number"] = card.number
    if not c["parties"] and card.parties:
        fields["parties"] = "; ".join(f"{k.capitalize()}: {v}" for k, v in card.parties)

    now = datetime.now()
    # предстоящим считается заседание без результата: если результат уже внесён (отложено, перерыв,
    # вынесено решение и т. п.), заседание состоялось либо снято
    future = [(_dt(e.date, e.time), e) for e in card.events if HEARING_RE.search(e.name)
              and (not (e.result or "").strip() or re.match(r"назнач", e.result.strip(), re.I))]
    future = sorted([x for x in future if x[0] and x[0] >= now], key=lambda x: x[0])
    new_hearing = future[0][0].strftime("%Y-%m-%d %H:%M") if future else None
    fields["next_hearing"] = new_hearing
    old_hearing = c["next_hearing"]
    if not first_load and old_hearing != new_hearing:
        old_future = old_hearing and old_hearing >= now.strftime("%Y-%m-%d %H:%M")
        if old_future and new_hearing:
            changes.append((KIND_HEARING_DATE, f"Изменилась дата ближайшего заседания: было {_fmt_dt(old_hearing)}, "
                                               f"стало {_fmt_dt(new_hearing)}"))
        elif old_future and not new_hearing and any(
                HEARING_RE.search(e.name) and (e.result or "").strip()
                and (_dt(e.date, e.time) or datetime.min).strftime("%Y-%m-%d %H:%M") == old_hearing for e in card.events):
            pass   # заседание прошло: результат уже отражён как «Изменено событие»
        elif old_future and not new_hearing:
            changes.append((KIND_HEARING_DATE, f"Заседание {_fmt_dt(old_hearing)} больше не значится назначенным "
                                               "(снято или перенесено без новой даты)"))
        elif new_hearing and not any(k == KIND_HEARING for k, _t in changes):
            changes.append((KIND_HEARING_DATE, f"Ближайшее заседание: {_fmt_dt(new_hearing)}"))

    new_state = None
    if c["state"] in (None, "", "В производстве", "Приостановлено") and card.events:
        last = card.events[-1]
        txt = " ".join([last.name, last.result, last.basis])
        if SUSPEND_RE.search(txt):
            new_state = "Приостановлено"
        elif (card.info.get("Результат рассмотрения") or any(FINAL_RE.search(e.result or "") for e in card.events)) \
                and not future:
            new_state = "Рассмотрено"
        elif c["state"] == "Приостановлено" and re.search(r"возобновлен", txt, re.I):
            new_state = "В производстве"
    if new_state and new_state != c["state"]:
        fields["state"] = new_state
        if not first_load:
            changes.append((KIND_STATE, f"Было «{c['state'] or 'не указано'}», стало «{new_state}»"))
    db.update_case_fields(cid, **fields)

    if download_acts:
        def save_act(name, key, body, src):
            folder = case_folder(db.case(cid))
            path = folder / (safe_name(f"{datetime.now():%Y-%m-%d} {name}") + ".html")
            path.write_text("<html><head><meta charset='utf-8'><title>" + name + "</title></head><body>"
                            + f"<p><i>Источник: {src}</i></p>" + body + "</body></html>", encoding="utf-8")
            db.add_act(cid, name, key, str(path))
            changes.append((KIND_ACT, f"Опубликован судебный акт «{name}» — сохранён в папку дела"))
        for name, key, body in card.inline_acts:
            if not db.act_known(cid, key):
                save_act(name, key, body, card.url)
        for name, url in card.acts:
            if db.act_known(cid, url):
                continue
            try:
                save_act(name, url, sudrf.act_text(session.get(url)), url)
            except sudrf.SudrfError as e:
                changes.append((KIND_ERROR, f"Не удалось скачать судебный акт «{name}»: {e}"))

    for kind_, text in changes:
        db.add_change(cid, text, kind_)
    return [f"{k}: {t}" for k, t in changes]


def check_case(session, db, c):
    court = court_of(db, c)
    platform = (court["platform"] if court else None)
    if c["url"]:
        platform = "sudrf" if "sudrf.ru" in c["url"] else ("mos-gorsud" if "mos-gorsud.ru" in c["url"] else platform)
    if platform == "mos-gorsud":
        raise sudrf.SudrfError("Разборщик сайта mos-gorsud.ru будет подключён после получения образцов страниц.")
    url = resolve_card_url(session, db, c)
    html = session.get(url)
    card = sudrf.parse_card(html, url)
    return apply_card(db, c, card, session)


def add_linked_case(db, base, court, url, card):
    """Дело другой инстанции с тем же УИД: переносятся доверитель, статус и категория."""
    kind, inst = K.classify_title(card.title)
    return db.save_case({
        "category": K.KINDS.get(kind, base["category"]), "court_id": court["id"], "number": card.number,
        "uid": card.uid, "url": url, "client": base["client"], "status": base["status"],
        "instance": K.INSTANCES.get(inst, ""), "state": "В производстве", "parties": base["parties"],
        "notes": f"Связано с делом {base['number'] or base['uid']} ({base['court_name']})", "monitored": 1})
