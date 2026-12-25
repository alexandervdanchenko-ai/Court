"""Мониторинг арбитражных дел (картотека КАД, kad.arbitr.ru) - по образцу мониторинга судов общей
юрисдикции (courtmon/monitor.py). Здесь - прикладная логика поверх разбора сайта (courtmon/kad.py)
и разбора текстов актов (courtmon/arb_extract.py):

- проверка дела: карточка -> разбор актов -> сопоставление заседаний -> сборка обособленных споров;
- скачивание новых актов во «_ВХОДЯЩИЕ» папки дела с реестром уже скачанных (таблица arb_acts);
- по банкротному делу - ПОЛНАЯ картина всех обособленных споров (споры с участием доверителя только
  выделяются, не фильтруются);
- «сторож по ответчикам»: еженедельный поиск в КАД по ИНН организаций-ответчиков из дел реестра.

Доступ к kad.arbitr.ru - только через окно браузера программы (см. kad.py). Длинное тире не
используется - только дефис.
"""
import re
import sqlite3
from pathlib import Path
from datetime import datetime, timedelta

from . import arb_extract as AX
from . import kad
from . import monitor as M


def _browser_port(db):
    return M._browser_port(db)


def _act_text(db, c, act: kad.ArbAct, session, port):
    """Текст акта для разбора: скачанный PDF распознаётся/извлекается; если текст уже в карточке - он.

    TODO(сверка на живом сайте): извлечение текста из PDF КАД (pdfminer/распознавание) здесь не
    реализовано - возвращается act.text, если он уже заполнен разбором карточки. Скачивание файла
    выполняется для хранения в папке дела в любом случае."""
    if act.text:
        return act.text
    return ""


class _KadCaseChanged(kad.KadError):
    """The local case identity changed while its public card was being checked."""


def _recheck_kad_case(db, c):
    expected = kad._verified_card_id(c["url"])
    if not expected:
        # Legacy fixture/import callers without a resolved card retain their
        # existing behavior; URL-bearing acts still require strict identity.
        return
    fresh = db.case(c["id"])
    if (fresh is None or kad._verified_card_id(fresh["url"]) != expected
            or kad.normalize_number(fresh["number"] or "") != kad.normalize_number(c["number"] or "")):
        raise _KadCaseChanged("Дело изменилось во время проверки КАД; повторите проверку.")


def _analyze_acts(db, c, card, session, port):
    """Скачивает новые акты (во «_ВХОДЯЩИЕ») и разбирает их тексты. Возвращает:
    (acts_with_analysis, appt_list, saved, changes), где acts_with_analysis - [(ArbAct, ActAnalysis)],
    appt_list - [(ext_id, Appointment, analysis)] для сопоставления с календарём, saved - {ext_id: путь}
    по скачанным файлам. Запись метаданных акта в базу выполняет apply_arb_card (после сборки споров,
    чтобы связать акт с обособленным спором)."""
    from . import inbox as IB
    cid = c["id"]
    current = db.case(cid)
    folder = None
    roots = None
    acts_with_analysis, appt_list, saved, changes = [], [], {}, []
    expected_case = kad._verified_card_id(c["url"])
    actual_case = kad._verified_card_id(card.url)
    current_case = kad._verified_card_id(current["url"]) if current is not None else ""
    for act in card.acts:
        if act.url:
            identity = kad._act_identity(act.url)
            if (not expected_case or actual_case != expected_case or current_case != expected_case
                    or (card.card_id and card.card_id.lower() != expected_case)
                    or not identity or identity != (expected_case, kad._id_key(act.ext_id))):
                note = M._act_save_note(db, cid, "Судебный акт КАД",
                    kad.KadError("Ссылка не соответствует проверяемому делу или судебному акту."))
                if note:
                    changes.append((M.KIND_ERROR, note))
                continue
        text = _act_text(db, c, act, session, port)
        # Background monitoring is local only. Do not read AI credentials
        # or send court act text to an external model without separate consent.
        analysis = AX.analyze_act(text) if text else AX.ActAnalysis()
        acts_with_analysis.append((act, analysis))
        if analysis.appointment:
            appt_list.append((act.ext_id, analysis.appointment, analysis))
        known = db.arb_act_known(cid, act.ext_id)
        if not act.url:
            continue
        try:
            _recheck_kad_case(db, c)
            if roots is None:
                roots = _act_case_roots(db, current, IB)
            if known and _arb_saved(db, cid, act.ext_id, roots, identity):
                continue
            if folder is None:
                approved = _case_path(IB.acts_dir(db, current), roots, directory=True)
                if approved is None:
                    raise OSError("папка актов находится вне разрешённых папок дела")
                folder = approved
            result = kad.download_act(session, act, folder, port)
            _recheck_kad_case(db, c)
            # Do not publish a path string before the actual complete PDF and
            # its approved location are verified.
            path = _case_path(result, roots)
            from .kad_receipts import verified
            if path is None or path.parent != folder or not verified(path, identity, max_size=kad.ACT_MAX):
                raise OSError("скачанный PDF не подтверждён в папке актов")
            spath = str(path)
            if known:
                try:
                    cur = db.conn.execute("UPDATE arb_acts SET saved_path = ? WHERE case_id = ? AND ext_id = ?",
                                          (spath, cid, act.ext_id))
                    if cur.rowcount != 1:
                        raise sqlite3.DatabaseError("запись судебного акта не подтверждена")
                    db.conn.commit()
                except sqlite3.Error:
                    db.conn.rollback()
                    raise
                changes.append((M.KIND_ARB_ACT, f"Судебный акт «{act.name}» восстановлен в папке дела"))
            saved[act.ext_id] = spath
        except _KadCaseChanged:
            raise
        except (kad.KadError, OSError, sqlite3.Error) as ex:
            # Keep previous DB path and files on failure. Limit repeated errors
            # for the same document without hiding the first failed restore.
            name = f"{act.name} [КАД {act.ext_id}]"
            note = M._act_save_note(db, cid, name, ex, disk=isinstance(ex, OSError))
            if note:
                changes.append((M.KIND_ERROR, note))
    return acts_with_analysis, appt_list, saved, changes


def _act_case_roots(db, c, inbox):
    """Only case directories explicitly bound by the user or the existing case fallback."""
    roots = set()
    folders = list(inbox.case_folders(db, c))
    try:
        folders.append(M.case_folder(c))
    except OSError:
        if not folders:
            raise
    for value in folders:
        try:
            p = Path(value)
            if p.is_absolute() and p.is_dir():
                roots.add((p.absolute(), p.resolve(strict=True)))
        except (OSError, ValueError, RuntimeError):
            continue
    return tuple(roots)


def _case_path(value, roots, *, directory=False):
    """Resolve a file only after lexical containment; reject escaped links."""
    if not value:
        return None
    try:
        p = Path(value)
        if not p.is_absolute():
            return None
        for root, resolved_root in roots:
            if not (p.is_relative_to(root) or p.is_relative_to(resolved_root)):
                continue
            # A symlink explicitly selected as a case root may be an approved
            # directory; an arbitrary saved act symlink is never treated as saved.
            if p.is_symlink() and (not directory or not any(p == root for root, _ in roots)):
                return None
            resolved = p.resolve(strict=True)
            if not resolved.is_relative_to(resolved_root):
                continue
            if (resolved.is_dir() if directory else resolved.is_file()):
                return resolved
    except (OSError, TypeError, ValueError, RuntimeError):
        return None
    return None


def _arb_saved(db, cid, ext_id, roots, identity=None):
    r = db.conn.execute("SELECT saved_path FROM arb_acts WHERE case_id = ? AND ext_id = ?", (cid, ext_id)).fetchone()
    path = _case_path(r["saved_path"], roots) if r else None
    if path is None or not identity:
        return False
    from .kad_receipts import verified
    return verified(path, identity, max_size=kad.ACT_MAX)


def _event_of(ev: kad.ArbEvent):
    """Запись хронологии КАД -> событие дела (таблица events, как у судов общей юрисдикции)."""
    from .sudrf import Event
    name = f"{ev.kind}: {ev.text}" if (ev.kind and ev.text) else (ev.text or ev.kind)
    res = [ev.who] if ev.who else []
    if ev.hearing_date:
        res.append(f"заседание {ev.hearing_date}" + (f" {ev.hearing_time}" if ev.hearing_time else ""))
    return Event(name=name, date=ev.date, time="", place=ev.hearing_place, result="; ".join(res), basis=ev.instance)


def _parties_text(card):
    return "; ".join(f"{role}: {name}" for role, name, _inn in card.parties)


def _apply_events(db, c, card, first_load):
    """Хронология, судья и участники из карточки КАД. Возвращает изменения [(вид, текст)]."""
    cid = c["id"]
    out = []
    for ev in reversed(card.events):            # от старых записей к новым - как на сайтах судов
        if db.add_event(cid, _event_of(ev)) and not first_load:
            if ev.hearing_date:
                out.append((M.KIND_HEARING, f"{ev.instance}: заседание {ev.hearing_date} {ev.hearing_time}"
                            f"{', ' + ev.hearing_place if ev.hearing_place else ''} ({ev.text or ev.kind})".strip()))
            else:
                out.append((M.KIND_EVENT_NEW, f"{ev.instance}: {ev.date} {ev.kind}: {ev.text}".strip()))
    db.conn.commit()
    keys = c.keys() if hasattr(c, "keys") else []
    if card.judge and card.judge != ((c["judge"] if "judge" in keys else "") or ""):
        db.update_case_fields(cid, judge=card.judge)
        if not first_load and "judge" in keys and c["judge"]:
            out.append((M.KIND_JUDGE, f"Судья: {c['judge']} -> {card.judge}"))
    from . import arb_participants
    fresh = db.case(cid)
    if fresh is not None and fresh["parties"] == c["parties"] and fresh["site_snapshot"] == c["site_snapshot"]:
        fields = arb_participants.proposed_fields(card, fresh)
        from . import kad_metadata
        header = kad_metadata.header_snapshot(card, fresh, fields)
        if header is not None:
            fields["site_snapshot"] = header
        from . import kad_calendar
        hearings = kad_calendar.snapshot(card, fresh, fields)
        if hearings is not None:
            fields["site_snapshot"] = hearings
        if fields:
            db.update_case_fields(cid, **fields)
            if "parties" in fields and not first_load and fresh["parties"]:
                out.append((M.KIND_PARTIES, "\u0421\u0432\u0435\u0434\u0435\u043d\u0438\u044f \u043e\u0431 \u0443\u0447\u0430\u0441\u0442\u043d\u0438\u043a\u0430\u0445 \u0434\u0435\u043b\u0430 \u043e\u0431\u043d\u043e\u0432\u043b\u0435\u043d\u044b"))
    return out


def _client_names(db, c):
    """Наименования/ФИО, по которым определяется участие доверителя в обособленном споре."""
    names = set()
    for v in (c["client"], c["parties"]):
        for part in re.split(r"[;,]", v or ""):
            part = re.sub(r"^\s*\w+:\s*", "", part).strip()
            if len(part) >= 3:
                names.add(part.lower())
    return names


def _involves_client(rec, client_names):
    hay = " ".join([rec.get("applicant") or "", rec.get("respondent") or ""]).lower()
    return any(n in hay for n in client_names)


def apply_arb_card(db, c, card: kad.ArbCard, session, port=None, acts_with_analysis=None, appt_list=None):
    """Сохраняет сведения карточки КАД: обособленные споры, сопоставленные заседания, состояние.
    Возвращает список строк-изменений (как monitor.apply_card). acts_with_analysis/appt_list можно
    передать готовыми (для проверок без сети)."""
    cid = c["id"]
    changes = []
    first_events = not db.events(cid)
    first_load = not db.arb_subcases(cid) and not db.arb_acts(cid) and first_events
    _recheck_kad_case(db, c)

    saved = {}
    if acts_with_analysis is None:
        acts_with_analysis, appt_list, saved, ch = _analyze_acts(db, c, card, session, port)
        changes += ch
    acts_with_analysis = acts_with_analysis or []
    appt_list = appt_list or []
    _recheck_kad_case(db, c)
    changes += _apply_events(db, c, card, first_load or first_events)

    # сопоставление всех заседаний календаря с определениями
    kad.match_calendar_to_acts(card.calendar, appt_list)

    # сборка обособленных споров (по банкротному делу - ВСЕ, не только с участием доверителя)
    groups = kad.group_acts_into_subcases(acts_with_analysis)
    client_names = _client_names(db, c)
    key_to_sid = {}
    for key, rec in groups.items():
        is_client = 1 if _involves_client(rec, client_names) else 0
        title = rec["subtype"] or "основное производство"
        if rec["applicant"]:
            title += f" ({rec['applicant']})"
        sid, created = db.arb_subcase_upsert(
            cid, key, title=title, subtype=rec["subtype"], applicant=rec["applicant"],
            respondent=rec["respondent"], amount_kop=rec["amount_kop"], is_client=is_client)
        key_to_sid[key] = sid
        if created and not first_load:
            changes.append((M.KIND_ARB_SUBCASE, f"Новый обособленный спор: {title}"))
            if is_client:
                changes.append((M.KIND_ARB_CLIENT, f"Спор с участием доверителя: {title}"))

    # запись метаданных новых актов в реестр (с привязкой к обособленному спору)
    for act, analysis in acts_with_analysis:
        if db.arb_act_known(cid, act.ext_id):
            continue
        db.add_arb_act(
            cid, act.ext_id, subcase_id=key_to_sid.get(kad.subcase_key(analysis)),
            name=act.name, act_date=act.date, saved_path=saved.get(act.ext_id, ""),
            appoint_date=analysis.appointment.date, appoint_time=analysis.appointment.time,
            appoint_place=analysis.appointment.place, appoint_kind=analysis.appointment.kind,
            subject=analysis.subject, subtype=analysis.subtype, applicant=analysis.applicant,
            respondent=analysis.respondent, amount_kop=analysis.amount_kop)
        if not first_load:
            result = "сохранён в папку дела" if saved.get(act.ext_id) else "PDF пока не сохранён"
            changes.append((M.KIND_ARB_ACT, f"Опубликован судебный акт «{act.name}»"
                            + (f" от {act.date}" if act.date else "") + f" - {result}"))

    # ближайшее заседание дела; в журнал - только когда оно изменилось (иначе запись при каждой проверке)
    future = kad.upcoming_hearings(card)
    if future:
        nf = future[0]
        subj = nf.subject if nf.subject and nf.subject != "предмет не установлен" else "предмет не установлен"
        clock = kad.hearing_time(nf.time)
        nh = f"{_iso(nf.date)} {clock}".strip()
        old = c["next_hearing"] or ""
        # A partial later appointment cannot erase an earlier confirmed one.
        if nh != old and not (getattr(card,"partial",True) and _pending_known_hearing(old) and nh > old):
            db.update_case_fields(cid, next_hearing=nh)
            if not first_load:
                changes.append((M.KIND_ARB_HEARING, f"Ближайшее заседание {nf.date} {clock or '(время не указано)'}"
                                f"{', ' + nf.place if nf.place else ''}"
                                f"{' (' + nf.instance + ')' if nf.instance else ''}"))
                if subj == "предмет не установлен":
                    changes.append((M.KIND_ARB_UNKNOWN, f"Предмет заседания {nf.date} не установлен - "
                                    "определение о назначении ещё не опубликовано или не разобрано"))

    fields = {"last_checked": datetime.now().strftime("%Y-%m-%d %H:%M"), "url": card.url}
    if card.court:
        from .kad_navigation import preserve_selected_court
        selected = db.court(c["court_id"]) if c["court_id"] and hasattr(db, "court") else None
        if not preserve_selected_court(card, selected, c["instance"] if "instance" in c.keys() else ""):
            court = db.ensure_arb_court(card.court) if hasattr(db, "ensure_arb_court") else None
            if court and court["id"] != c["court_id"]:
                fields["court_id"] = court["id"]
    if card.number and card.number != (c["number"] or ""):
        fields["number"] = card.number
    if card.is_bankruptcy and (c["notes"] or "").find("банкрот") < 0:
        fields["state"] = c["state"] or "В производстве"
    db.update_case_fields(cid, **fields)

    if first_load:
        changes.append((M.KIND_FIRST, f"Сведения о деле загружены из КАД: записей хронологии - {len(card.events)}, "
                        f"судебных актов - {len(card.acts)}, заседаний - {len(card.calendar)}, "
                        f"обособленных споров - {len(groups)}"))
    elif first_events and card.events:
        changes.append((M.KIND_INFO, f"Хронология дела загружена из КАД: записей - {len(card.events)}, "
                        f"заседаний - {len(card.calendar)}"))

    for kind_, text in changes:
        db.add_change(cid, text, kind_)
    # обновляем список ИНН для «сторожа по ответчикам»
    # Published INNs are local card data, not authorization for new searches.
    return [f"{k}: {t}" for k, t in changes]


def _pending_known_hearing(value):
    try:
        now=datetime.now()
        if len(value)==10:return datetime.strptime(value,"%Y-%m-%d").date()>=now.date()
        return datetime.strptime(value,"%Y-%m-%d %H:%M")>=now
    except (ValueError,TypeError):return False


def _iso(date):
    try:
        return datetime.strptime(date, "%d.%m.%Y").strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        return ""


def check_arb_case(session, db, c):
    """Проверка одного арбитражного дела: загрузка карточки КАД через окно браузера и применение."""
    port = getattr(session, "browser_port", None) or _browser_port(db)
    url = c["url"]
    if not kad.is_card_url(url or ""):
        raise M.NeedsCaptcha()  # нет ссылки на карточку КАД - сообщение «нет ссылки на карточку»
    card = kad.fetch_card(session, url, port)
    if not kad._verified_card_id(url) or kad._verified_card_id(card.url)!=kad._verified_card_id(url) or not kad.court_code(card.number):
        raise kad.KadError("КАД не подтвердил адрес или номер карточки.")
    expected=c["number"] or ""
    if kad.court_code(expected) and kad.normalize_number(expected)!=kad.normalize_number(card.number):
        raise kad.KadError("КАД вернул карточку другого дела.")
    changes=apply_arb_card(db,c,card,session,port)
    partial=bool(getattr(card,"partial",True))
    changes+=M.record_check(db,c["id"],M.CHECK_PARTIAL if partial else M.CHECK_OK,
                            "хронология КАД получена не полностью" if partial else "")
    return changes


# ---------------------------------------------------------------- сторож по ответчикам
WATCH_SETTING = "arb_respondent_inns"       # накопленный список ИНН (JSON: {инн: наименование})
WATCH_LAST = "arb_watch_last_run"
WATCH_INTERVAL_DAYS = 7


def _collect_respondent_inns(db, card):
    """Пополняет список ИНН организаций-ответчиков из карточки для последующего поиска."""
    import json
    try:
        store = json.loads(db.get_setting(WATCH_SETTING, "{}") or "{}")
    except ValueError:
        store = {}
    changed = False
    for role, name, inn in card.parties:
        if inn and re.search(r"ответчик|должник", (role or ""), re.I) and inn not in store:
            store[inn] = name
            changed = True
    if changed:
        db.set_setting(WATCH_SETTING, json.dumps(store, ensure_ascii=False))


def respondent_inns(db):
    import json
    try:
        return json.loads(db.get_setting(WATCH_SETTING, "{}") or "{}")
    except ValueError:
        return {}


def watch_due(db, now=None):
    """Пора ли запускать еженедельный поиск по ИНН ответчиков."""
    now = now or datetime.now()
    last = db.get_setting(WATCH_LAST, "")
    if not last:
        return True
    try:
        return datetime.strptime(last, "%Y-%m-%d %H:%M:%S") <= now - timedelta(days=WATCH_INTERVAL_DAYS)
    except ValueError:
        return True


def run_respondent_watch(session, db, port=None, search_fn=None, now=None):
    """Сторож по ответчикам: по каждому накопленному ИНН ищет в КАД дела о банкротстве. Новое дело о
    банкротстве заносится в реестр сторожа с датой публикации и даёт отдельную пометку в журнал.

    search_fn(inn, session, port) -> [{"number","url","published","is_bankruptcy","name"}] вынесен для
    проверок; по умолчанию - kad_search_bankruptcy (TODO: реализовать на живом сайте). Возвращает
    список строк-изменений."""
    now = now or datetime.now()
    search_fn = search_fn or kad_search_bankruptcy
    out = []
    for inn, name in respondent_inns(db).items():
        try:
            rows = search_fn(inn, session, port)
        except kad.KadError as ex:
            out.append(f"{M.KIND_ERROR}: сторож по ИНН {inn}: {ex}")
            continue
        for r in rows or []:
            if not r.get("is_bankruptcy"):
                continue
            if db.add_arb_watch(inn, name or r.get("name", ""), r.get("number", ""),
                                r.get("url", ""), r.get("published", "")):
                out.append(f"{M.KIND_ARB_BANKRUPTCY}: по ответчику {name or inn} (ИНН {inn}) найдено дело о "
                           f"банкротстве {r.get('number', '')}"
                           + (f", опубликовано {r.get('published')}" if r.get("published") else ""))
    db.set_setting(WATCH_LAST, now.strftime("%Y-%m-%d %H:%M:%S"))
    return out


def kad_search_bankruptcy(inn, session, port=None):
    """Поиск в КАД дел о банкротстве по ИНН участника.

    TODO(сверка на живом сайте): форма поиска КАД (kad.arbitr.ru) по участнику с фильтром по категории
    «Банкротные» запрашивается POST-ом к /Kad/SearchInstances; ответ - HTML/JSON со списком дел.
    Реализовать запрос и разбор на живых данных (через окно браузера программы). Сейчас - заглушка."""
    raise kad.KadError("поиск по ИНН в КАД ещё не сверен на живом сайте (нужно окно браузера программы в будний день)")
