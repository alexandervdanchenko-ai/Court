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
import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from datetime import datetime, timedelta

from . import arb_extract as AX
from . import kad
from . import monitor as M


def _browser_port(db):
    return M._browser_port(db)


def _valid_saved(db,c,path):
    """Existing act must still be a complete PDF in this case's own folder(s)."""
    if not path or not kad._ordinary_pdf(path):
        return False
    from . import inbox as IB
    try:
        actual=Path(path).resolve(strict=True)
        roots=IB.case_folders(db,c)+[M.case_folder(c)]
        return any(root.is_dir() and actual.is_relative_to(root.resolve(strict=True)) for root in roots)
    except (OSError,ValueError):
        return False


def _fingerprint(act,path):
    # No raw case text is stored in this cache. Fingerprint is local and changed
    # file metadata (or changed text layer supplied by the card) forces reanalysis.
    if act.text:
        return "v1:text:"+hashlib.sha256(act.text.encode("utf-8")).hexdigest()
    if not path:
        return ""
    try:
        p=Path(path).resolve(strict=True)
        st=p.stat()
        value=json.dumps([str(p),st.st_size,st.st_mtime_ns,st.st_ctime_ns,st.st_ino],ensure_ascii=False)
        return "v1:pdf:"+hashlib.sha256(value.encode()).hexdigest()
    except OSError:
        return ""


def _analysis_for(db,cid,act,path,guard=None):
    key=_fingerprint(act,path)
    if key:
        row=db.conn.execute("SELECT analysis_json FROM arb_analysis_cache WHERE case_id=? AND ext_id=? AND fingerprint=?",
                            (cid,act.ext_id,key)).fetchone()
        if row:
            try:
                raw=json.loads(row[0])
                # Fixed dataclass schema only; no executable data or cloud model.
                if type(raw) is not dict:
                    raise ValueError()
                appt=raw.pop("appointment")
                if type(appt) is not dict or set(appt)!={"date","time","place","kind"} or any(type(v) is not str for v in appt.values()):
                    raise ValueError()
                if set(raw)!={"subject","subtype","applicant","respondent","amount_kop","source"}:
                    raise ValueError()
                if raw["source"]!="эвристика" or any(type(raw[k]) is not str for k in ("subject","subtype","applicant","respondent")):
                    raise ValueError()
                if raw["amount_kop"] is not None and type(raw["amount_kop"]) is not int:
                    raise ValueError()
                appointment=AX.Appointment(**appt)
                return AX.ActAnalysis(appointment=appointment,**raw)
            except (TypeError,ValueError,KeyError):
                pass
    text=act.text or _pdf_text(path)
    analysis=AX.analyze_act(text) if text else AX.ActAnalysis()
    if key and _fingerprint(act,path)==key:
        if guard is not None:
            guard()
        db.conn.execute("INSERT INTO arb_analysis_cache(case_id,ext_id,fingerprint,analysis_json) VALUES(?,?,?,?) "
                        "ON CONFLICT(case_id,ext_id) DO UPDATE SET fingerprint=excluded.fingerprint,analysis_json=excluded.analysis_json",
                        (cid,act.ext_id,key,json.dumps(asdict(analysis),ensure_ascii=False)))
        db.conn.commit()
    return analysis


def _pdf_text(path, max_pages=200, max_chars=2_000_000):
    """Текстовый слой скачанного PDF акта (pypdf, как casefiles.py). Скан без текстового слоя даёт
    пустую строку - такой акт распознаётся позже общим OCR конвейером документов (index_osr/kensaku),
    здесь OCR не запускается, чтобы не грузить проверку дел. Ошибки чтения - пустая строка:
    анализ акта не должен ронять проверку дела."""
    if not path:
        return ""
    try:
        if Path(path).stat().st_size>64*1024*1024:
            return ""  # very large PDFs are retained, not parsed in monitoring loop
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        parts = []
        size = 0
        for page in reader.pages[:max_pages]:
            t = page.extract_text() or ""
            parts.append(t)
            size += len(t)
            if size >= max_chars:
                break
        return "\n".join(parts)[:max_chars]
    except Exception:  # noqa - битый/защищённый PDF, нет pypdf и т. п.
        return ""


def _act_text(db, c, act: kad.ArbAct, session, port):
    """Текст акта для разбора: если текст уже в карточке - он; иначе текстовый слой ранее скачанного
    PDF (файл в папке дела). Свежее скачивание и извлечение - в _analyze_acts."""
    if act.text:
        return act.text
    path=_arb_saved_path(db,c["id"],act.ext_id)
    return _pdf_text(path) if _valid_saved(db,c,path) else ""


def _analyze_acts(db, c, card, session, port, guard=None):
    """Скачивает новые акты (во «_ВХОДЯЩИЕ») и разбирает их тексты. Возвращает:
    (acts_with_analysis, appt_list, saved, changes), где acts_with_analysis - [(ArbAct, ActAnalysis)],
    appt_list - [(ext_id, Appointment, analysis)] для сопоставления с календарём, saved - {ext_id: путь}
    по скачанным файлам. Запись метаданных акта в базу выполняет apply_arb_card (после сборки споров,
    чтобы связать акт с обособленным спором).

    Текст акта - из текстового слоя скачанного PDF (pypdf): благодаря этому работают разбор предмета
    и типа спора, извлечение назначенных заседаний из текста определений и сопоставление заседаний
    с актами (раньше текст не извлекался, и анализ был пустым даже при скачанном файле)."""
    from . import inbox as IB
    cid = c["id"]
    from pathlib import Path
    acts_with_analysis, appt_list, saved, changes = [], [], {}, []

    def emit(change):
        changes.append(change)
        if guard is not None:
            guard.publish(cid, *change)

    # Only unique aliases proven by this same card may repair old metadata.
    # Never merge two existing records or an alias of another document.
    canonical={a.ext_id for a in card.acts}
    alias_owners={}
    for a in card.acts:
        for alias in getattr(a,"legacy_ids",[]) or []:
            alias_owners.setdefault(alias,set()).add(a.ext_id)
    for act in card.acts:
        if guard is not None:
            guard()
        retry_key = ""
        if act.url:
            identity=kad._act_identity(act.url)
            expected=kad.card_id_from_url(c["url"] or "")
            if not identity or (expected and identity[0]!=expected) or (
                    re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",str(act.ext_id),re.I)
                    and identity[1]!=str(act.ext_id).lower()):
                if guard is not None:
                    guard()
                note=M._act_save_note(db,cid,f"{act.name} [КАД {act.ext_id}]",
                                     kad.KadError("Ссылка на акт не соответствует этому делу или документу."))
                if note:
                    emit((M.KIND_ERROR,note))
                continue
            retry_key = "kad:" + ":".join(identity)
        known = db.arb_act_known(cid, act.ext_id)
        if not known and retry_key:
            aliases=[alias for alias in (getattr(act,"legacy_ids",[]) or [])
                     if alias not in canonical and alias_owners.get(alias)=={act.ext_id}
                     and db.arb_act_known(cid,alias)]
            if len(aliases)==1:
                if guard is not None:
                    guard()
                old=aliases[0]
                db.conn.execute("UPDATE arb_acts SET ext_id=? WHERE case_id=? AND ext_id=? AND "
                                "NOT EXISTS (SELECT 1 FROM arb_acts WHERE case_id=? AND ext_id=?)",
                                (act.ext_id,cid,old,cid,act.ext_id))
                db.conn.execute("DELETE FROM arb_analysis_cache WHERE case_id=? AND ext_id=?",(cid,old))
                db.conn.commit()
                known=db.arb_act_known(cid,act.ext_id)
        spath = _arb_saved_path(db, cid, act.ext_id)
        present = _valid_saved(db,c,spath)
        if not present:
            spath = ""  # наличие записи в реестре ещё не доказывает наличие самого файла
        if spath and retry_key:
            if guard is not None:
                guard()
            M._act_fail_clear(db,cid,retry_key)
        if act.url and not spath and M._act_attempt_due(db,cid,retry_key):
            try:
                if guard is not None:
                    guard()
                folder = IB.acts_dir(db, db.case(cid))
                if guard is not None:
                    guard()
                    candidate = str(kad.download_act(session, act, folder, port, guard=guard))
                    guard()
                else:
                    candidate = str(kad.download_act(session, act, folder, port))
                if not _valid_saved(db,c,candidate):
                    raise kad.KadError("Сохранённый файл не подтверждён в папке этого дела.")
                spath = candidate
                if guard is not None:
                    guard()
                M._act_fail_clear(db,cid,retry_key)
                saved[act.ext_id] = spath
                if known:                    # акт уже в реестре, но в прошлый раз не скачался - докачан
                    if guard is not None:
                        guard()
                    db.conn.execute("UPDATE arb_acts SET saved_path = ? WHERE case_id = ? AND ext_id = ?",
                                    (spath, cid, act.ext_id))
                    db.conn.commit()
                    emit((M.KIND_ARB_ACT, f"Судебный акт «{act.name}» восстановлен в папке дела"))
            except (kad.KadError, OSError) as ex:
                # Повторный отказ должен быть видимым, но не засорять журнал при каждом цикле.
                # Сохраняем старый путь в БД до успешного восстановления; чужие файлы не удаляем.
                if guard is not None:
                    guard()
                name = f"{act.name} [КАД {act.ext_id}]"
                note = (M._act_save_note(db,cid,name,ex,disk=True) if isinstance(ex,OSError)
                        else M._act_fail_note(db,cid,retry_key,name,ex))
                if note:
                    emit((M.KIND_ERROR, note))
        # No unattended external AI in either edition. Cache only local structured results.
        if guard is not None:
            guard()
            analysis = _analysis_for(db,cid,act,spath,guard=guard)
        else:
            analysis = _analysis_for(db,cid,act,spath)
        acts_with_analysis.append((act, analysis))
        if analysis.appointment:
            appt_list.append((act.ext_id, analysis.appointment, analysis))
    return acts_with_analysis, appt_list, saved, changes


def _arb_saved_path(db, cid, ext_id):
    r = db.conn.execute("SELECT saved_path FROM arb_acts WHERE case_id = ? AND ext_id = ?", (cid, ext_id)).fetchone()
    return (r["saved_path"] if r else "") or ""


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


def _apply_events(db, c, card, first_load, guard=None):
    """Хронология, судья и участники из карточки КАД. Возвращает изменения [(вид, текст)]."""
    cid = c["id"]
    out = []

    def emit(change):
        out.append(change)
        if guard is not None:
            guard.publish(cid, *change)

    for ev in reversed(card.events):            # от старых записей к новым - как на сайтах судов
        if guard is not None:
            guard()
        if db.add_event(cid, _event_of(ev)) and not first_load:
            if ev.hearing_date:
                emit((M.KIND_HEARING, f"{ev.instance}: заседание {ev.hearing_date} {ev.hearing_time}"
                            f"{', ' + ev.hearing_place if ev.hearing_place else ''} ({ev.text or ev.kind})".strip()))
            else:
                emit((M.KIND_EVENT_NEW, f"{ev.instance}: {ev.date} {ev.kind}: {ev.text}".strip()))
    if guard is not None:
        guard()
    db.conn.commit()
    keys = c.keys() if hasattr(c, "keys") else []
    if card.judge and card.judge != ((c["judge"] if "judge" in keys else "") or ""):
        if guard is not None:
            guard()
        db.update_case_fields(cid, judge=card.judge)
        if not first_load and "judge" in keys and c["judge"]:
            emit((M.KIND_JUDGE, f"Судья: {c['judge']} -> {card.judge}"))
    from . import arb_participants as AP
    fresh = db.case(cid) or c
    raw = AP.normalize_rows(card.parties)
    pt = "; ".join(f"{role}: {name}" for role, name, _inn in raw)
    snap = AP.snapshot_update(fresh, raw)
    fields = {}
    if pt and pt != (fresh["parties"] or ""):
        fields["parties"] = pt
    if snap is not None:
        fields["site_snapshot"] = snap
    from . import kad_calendar
    hearings = kad_calendar.snapshot(card, fresh, fields)
    if hearings is not None:
        fields["site_snapshot"] = hearings
    if fields:
        if guard is not None:
            guard()
        db.update_case_fields(cid, **fields)
        if "parties" in fields and not first_load and fresh["parties"]:
            # Полный список остаётся в локальной карточке: не отправляем сотни имён в журнал/уведомление.
            emit((M.KIND_PARTIES, f"Сведения об участниках дела обновлены: {len(raw)}. " + AP.compact_summary(raw)))
    return out


def _client_names(db, c):
    """Выбранные пользователем доверители. Однофамильцы в опубликованном составе — неоднозначность."""
    from . import case_parties as P, arb_participants as AP
    from collections import Counter
    fresh = db.case(c["id"]) or c
    counts = Counter(AP.identity_text(name) for _role, name, _inn in P.site_rows(fresh))
    marked = Counter(AP.identity_text(P.display_name(p)) for p in P.marked_clients(db, c["id"]))
    # Если одинаковое имя опубликовано неоднократно, текст акта без ID не позволяет узнать, о ком речь.
    return {name for name, n in marked.items() if name and counts[name] <= 1 and n == 1}


def _involves_client(rec, client_names):
    from .arb_participants import identity_text
    return any(identity_text(rec.get(field)) in client_names for field in ("applicant", "respondent"))



def apply_arb_card(db, c, card: kad.ArbCard, session, port=None, acts_with_analysis=None, appt_list=None, guard=None):
    """Сохраняет сведения карточки КАД: обособленные споры, сопоставленные заседания, состояние.
    Возвращает список строк-изменений (как monitor.apply_card). acts_with_analysis/appt_list можно
    передать готовыми (для проверок без сети)."""
    from . import license as LIC
    if guard is None and LIC.COMMERCIAL_BUILD:
        with M.kad_monitor_permit(db, getattr(session, "monitor_cancel", None)) as admission:
            return apply_arb_card(db, c, card, session, port, acts_with_analysis, appt_list, guard=admission)
    cid = c["id"]
    changes = []

    def emit(change):
        changes.append(change)
        if guard is not None:
            guard.publish(cid, *change)

    if guard is not None:
        guard()
    first_events = not db.events(cid)
    first_load = not db.arb_subcases(cid) and not db.arb_acts(cid) and first_events
    if guard is None:
        changes += _apply_events(db, c, card, first_load or first_events)

    saved = {}
    if acts_with_analysis is None:
        if guard is not None:
            acts_with_analysis, appt_list, saved, ch = _analyze_acts(db, c, card, session, port, guard=guard)
        else:
            acts_with_analysis, appt_list, saved, ch = _analyze_acts(db, c, card, session, port)
        changes += ch
    if guard is not None:
        # Do not advance published chronology for a card whose detailed
        # reads were cut short after expiry or cancellation.
        guard()
        changes += _apply_events(db, c, card, first_load or first_events, guard=guard)
    acts_with_analysis = acts_with_analysis or []
    appt_list = appt_list or []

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
        if guard is not None:
            guard()
        sid, created = db.arb_subcase_upsert(
            cid, key, title=title, subtype=rec["subtype"], applicant=rec["applicant"],
            respondent=rec["respondent"], amount_kop=rec["amount_kop"], is_client=is_client)
        key_to_sid[key] = sid
        if created and not first_load:
            emit((M.KIND_ARB_SUBCASE, f"Новый обособленный спор: {title}"))
            if is_client:
                emit((M.KIND_ARB_CLIENT, f"Спор с участием доверителя: {title}"))

    # запись метаданных новых актов в реестр (с привязкой к обособленному спору)
    for act, analysis in acts_with_analysis:
        if db.arb_act_known(cid, act.ext_id):
            updates={"subject":analysis.subject,"subtype":analysis.subtype,"applicant":analysis.applicant,
                     "respondent":analysis.respondent,"amount_kop":analysis.amount_kop,
                     "appoint_date":analysis.appointment.date,"appoint_time":analysis.appointment.time,
                     "appoint_place":analysis.appointment.place,"appoint_kind":analysis.appointment.kind}
            updates={k:v for k,v in updates.items() if v not in (None,"")}
            if updates:
                if guard is not None:
                    guard()
                # The local text may be available only after a later successful download.
                cols=", ".join(k+"=COALESCE(NULLIF("+k+",''),?)" for k in updates)
                db.conn.execute("UPDATE arb_acts SET "+cols+" WHERE case_id=? AND ext_id=?",
                                (*updates.values(),cid,act.ext_id))
                if analysis.subtype or analysis.applicant:
                    sid=key_to_sid.get(kad.subcase_key(analysis))
                    if sid is not None:
                        db.conn.execute("UPDATE arb_acts SET subcase_id=? WHERE case_id=? AND ext_id=? AND "
                                        "(subcase_id IS NULL OR subcase_id IN (SELECT id FROM arb_subcases WHERE case_id=? AND skey='основное'))",
                                        (sid,cid,act.ext_id,cid))
                db.conn.commit()
            continue
        if guard is not None:
            guard()
        db.add_arb_act(
            cid, act.ext_id, subcase_id=key_to_sid.get(kad.subcase_key(analysis)),
            name=act.name, act_date=act.date, saved_path=saved.get(act.ext_id, ""),
            appoint_date=analysis.appointment.date, appoint_time=analysis.appointment.time,
            appoint_place=analysis.appointment.place, appoint_kind=analysis.appointment.kind,
            subject=analysis.subject, subtype=analysis.subtype, applicant=analysis.applicant,
            respondent=analysis.respondent, amount_kop=analysis.amount_kop)
        if not first_load:
            result = "сохранён в папку дела" if saved.get(act.ext_id) else "PDF пока не сохранён"
            emit((M.KIND_ARB_ACT, f"Опубликован судебный акт «{act.name}»"
                            + (f" от {act.date}" if act.date else "") + f" - {result}"))

    # ближайшее заседание дела; в журнал - только когда оно изменилось (иначе запись при каждой проверке)
    future = kad.upcoming_hearings(card)
    if future:
        nf = future[0]
        subj = nf.subject if nf.subject and nf.subject != "предмет не установлен" else "предмет не установлен"
        clock = kad.hearing_time(nf.time)
        nh = f"{_iso(nf.date)} {clock}".strip()
        prior = c["next_hearing"] or ""
        if nh != prior and not (card.partial and prior and not _expired_hearing(prior) and nh > prior):
            if guard is not None:
                guard()
            db.update_case_fields(cid, next_hearing=nh)
            if not first_load:
                emit((M.KIND_ARB_HEARING, f"Ближайшее заседание {nf.date} {clock or '(время не указано)'}"
                                f"{', ' + nf.place if nf.place else ''}"
                                f"{' (' + nf.instance + ')' if nf.instance else ''}"))
                if subj == "предмет не установлен":
                    emit((M.KIND_ARB_UNKNOWN, f"Предмет заседания {nf.date} не установлен - "
                                    "определение о назначении ещё не опубликовано или не разобрано"))

    elif _expired_hearing(c["next_hearing"]):
        # If the newly checked card is incomplete, retain a future date. Only
        # remove a demonstrably elapsed entry from the nearest-hearing field.
        if guard is not None:
            guard()
        db.update_case_fields(cid, next_hearing="")

    fields = {"url": card.url}
    if guard is None:
        fields["last_checked"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    # Guarded checks mark their timestamp only in record_check after the
    # last admission check; an interrupted check must not look completed.
    if card.entry_date and not (c["entry_date"] if "entry_date" in c.keys() else ""):
        iso = _entry_iso(card.entry_date)
        if iso:
            fields["entry_date"] = iso       # дата поступления дела из шапки карточки КАД
    if card.court:
        from .kad_navigation import preserve_selected_court
        selected = db.court(c["court_id"]) if c["court_id"] and hasattr(db, "court") else None
        if not preserve_selected_court(card, selected, c["instance"] if "instance" in c.keys() else ""):
            if guard is not None:
                guard()
            court = db.ensure_arb_court(card.court) if hasattr(db, "ensure_arb_court") else None
            if court and court["id"] != c["court_id"]:
                fields["court_id"] = court["id"]
    if card.number and card.number != (c["number"] or ""):
        fields["number"] = card.number
    if card.is_bankruptcy and (c["notes"] or "").find("банкрот") < 0:
        fields["state"] = c["state"] or "В производстве"
    if guard is not None:
        guard()
    db.update_case_fields(cid, **fields)

    if first_load:
        emit((M.KIND_FIRST, f"Сведения о деле загружены из КАД: записей хронологии - {len(card.events)}, "
                        f"судебных актов - {len(card.acts)}, заседаний - {len(card.calendar)}, "
                        f"обособленных споров - {len(groups)}"))
    elif first_events and card.events:
        emit((M.KIND_INFO, f"Хронология дела загружена из КАД: записей - {len(card.events)}, "
                        f"заседаний - {len(card.calendar)}"))

    if guard is None:
        for kind_, text in changes:
            db.add_change(cid, text, kind_)
    else:
        guard()
    # обновляем список ИНН для «сторожа по ответчикам»
    _collect_respondent_inns(db, card)
    return [f"{k}: {t}" for k, t in changes]


def _expired_hearing(value, now=None):
    now=now or datetime.now()
    raw=(value or "").strip()
    try:
        day=datetime.strptime(raw[:10],"%Y-%m-%d").date()
    except (ValueError,TypeError):
        return False
    if day!=now.date():
        return day<now.date()
    clock=kad.hearing_time(raw[10:].strip())
    if not clock:
        return False  # date only: still relevant until the end of the day
    return datetime.combine(day,datetime.strptime(clock,"%H:%M").time())<now


def _future(h):
    return bool(kad.upcoming_hearings(kad.ArbCard(calendar=[h])))


def _dt(date, time_):
    try:
        d = datetime.strptime(date, "%d.%m.%Y")
    except (ValueError, TypeError):
        return None
    m = re.match(r"(\d{1,2}):(\d{2})", time_ or "")
    return d.replace(hour=int(m.group(1)), minute=int(m.group(2))) if m else d


def _iso(date):
    try:
        return datetime.strptime(date, "%d.%m.%Y").strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        return ""


def _entry_iso(text):
    """«30 декабря 2025» (шапка карточки КАД) -> «2025-12-30»."""
    m = re.match(r"(\d{2})\s+([а-яё]+)\s+(\d{4})", (text or "").strip())
    if not m:
        return ""
    mon = AX.MONTHS.get(m.group(2))
    return f"{m.group(3)}-{mon:02d}-{m.group(1)}" if mon else ""


def check_arb_case(session, db, c):
    """Проверка одного арбитражного дела: загрузка карточки КАД через окно браузера и применение."""
    with M.kad_monitor_permit(db, getattr(session, "monitor_cancel", None)) as guard:
        return _check_arb_case(session, db, c, guard)


def _check_arb_case(session, db, c, guard):
    port = getattr(session, "browser_port", None) or _browser_port(db)
    url = c["url"]
    if not kad.is_card_url(url or ""):
        raise M.NeedsCaptcha()  # нет ссылки на карточку КАД - сообщение «нет ссылки на карточку»
    queue = getattr(session, "kad_queue", None)
    if guard is not None:
        guard()
    card = queue.fetch_card(session, c, port) if queue is not None else kad.fetch_card(session, url, port, expected_number=c["number"] or "")
    if guard is not None:
        guard()
        changes=apply_arb_card(db,c,card,session,port,guard=guard)
        guard()
    else:
        changes=apply_arb_card(db,c,card,session,port)
    # A recovered valid card clears a prior failed check. Missing chronology is
    # explicitly partial, not falsely reported as fully current.
    partial=bool(getattr(card,"partial",False))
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
