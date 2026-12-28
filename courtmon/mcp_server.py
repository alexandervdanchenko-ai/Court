"""Подключение программы к Claude Desktop (Model Context Protocol, транспорт stdio).

Claude Desktop запускает «CourtMonitor.exe --mcp» и обращается к программе через инструменты: реестр дел, движение,
сроки, судебные акты, обращения ГАС «Правосудие», личный кабинет mos-gorsud.ru, телефонный справочник, папки дел.
Подготовленный в Claude документ можно сохранить в папку дела, а форму обращения (ГАС «Правосудие»), ходатайства об
ознакомлении или подачи документа (mos-gorsud.ru) — заполнить в окне браузера программы. Отправку обращения или
документа выполняет пользователь сам, проверив форму: программа кнопку «Отправить» не нажимает.

Протокол реализован без сторонних библиотек: JSON-RPC 2.0, одно сообщение — одна строка.
"""
import base64
import io
import json
import os
import re
import sys
import threading
import traceback
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from .hearing_slots import projected_next_hearing, projected_event_clock, parse_slot, order

SERVER_NAME = "court-monitor"
PROTOCOL = "2025-06-18"
# The stdio tools-only subset also supports these prior wire versions.
# Never reflect an unimplemented/newer client version as if negotiated.
SUPPORTED_PROTOCOLS = ("2024-11-05", "2025-03-26", PROTOCOL)
MAX_TEXT = 60000

INSTRUCTIONS = (
    "Инструменты программы «Мониторинг судебных дел» (CourtMonitor) юриста: реестр судебных дел и их движение, "
    "процессуальные сроки, судебные акты, обращения через ГАС «Правосудие», документы личного кабинета mos-gorsud.ru, "
    "телефоны судов, поиск в СПС КонсультантПлюс (consultant_search — проверка норм, редакций и реквизитов; "
    "источники: КонсультантПлюс на флешке, онлайн через браузер ego, API; consultant_open — текст документа, "
    "consultant_article — статья кодекса в действующей редакции; те же инструменты есть в отдельных коннекторах "
    "«consultant» — онлайн и API, «consultant-flash» — флешка). "
    "Дело указывается идентификатором case_id (из list_cases) либо номером дела. "
    "Инструменты prepare_* только заполняют форму в окне браузера программы — отправляет пользователь сам; "
    "сообщайте ему об этом и о том, что нужно сделать вручную.")


# ---------------------------------------------------------------- вспомогательное
def _db():
    from .db import Database
    from .paths import db_path
    return Database(db_path())


def _row(r, keys=None):
    if r is None:
        return None
    d = dict(r)
    return {k: d.get(k) for k in keys} if keys else d


def _clean(d):
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}


def _case_brief(c, groups=None, source_events=()):
    fields={"case_id":c["id"],"number":c["number"],"uid":c["uid"],"court":c["court_name"],
            "instance":c["instance"],"client":c["client"],"opponent":c["opponent"],"category":c["category"],
            "state":c["state"],"next_hearing":projected_next_hearing(c, source_events),"result":c["result"],"decision_date":c["decision_date"],
            "judge":c["judge"],"groups":groups or None}
    if not _commercial():
        fields["parties"]=c["parties"]
    return _clean(fields)


def _public_link(value):
    """Keep normal public case links, never userinfo or token-bearing URLs."""
    from urllib.parse import urlsplit, parse_qsl
    try:
        if not isinstance(value,str) or len(value)>2048:
            return None
        parsed=urlsplit(value)
        if parsed.scheme not in ("http","https") or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            return None
        if any(any(word in key.casefold() for word in ("token","secret","password","auth","session","cookie","signature","credential"))
               or key.casefold() in ("code","key","jwt","otp") for key,_ in parse_qsl(parsed.query,keep_blank_values=True,max_num_fields=50)):
            return None
        return value
    except (ValueError,TypeError):
        return None


def _bounded(a,key,default,low,high):
    value=a.get(key)
    if value is None:
        return default
    if type(value) is not int:
        raise ValueError("Некорректное ограничение запроса.")
    return max(low,min(value,high))


def _plan_view(PL,row):
    value=PL.as_dict(row)
    if not _commercial():
        return value
    return {k:value[k] for k in ("item_id","hearing","kind","due","done")}


_LOCAL_REDACTION="Закрытые реквизиты, свободные примечания, внутренние ссылки и технические данные остаются локально."


def _find_case(db, args):
    cid = args.get("case_id")
    if cid not in (None, ""):
        c = db.case(int(cid))
        if c is None:
            raise ValueError(f"дело с case_id={cid} не найдено")
        return c
    num = (args.get("number") or "").strip().lower()
    if not num:
        raise ValueError("укажите case_id или number")
    from .chains import numbers
    want = numbers(num) or {num}
    hits = [c for c in db.cases() if num in (c["number"] or "").lower() or want & numbers(c["number"] or "")
            or num.upper() == (c["uid"] or "")]
    if not hits:
        raise ValueError(f"дело «{args.get('number')}» не найдено в реестре")
    if len(hits) > 1:
        raise ValueError("найдено несколько дел, уточните case_id: " +
                         "; ".join(f"{c['id']}: {c['number']} ({c['court_name']})" for c in hits[:10]))
    return hits[0]


# Папка дела и безопасное имя - из лёгкого модуля без сетевого стека (OPT-W5D-01, backlog №9); прежде здесь была копия
# monitor.case_folder (OPT-W4C-01), потому что monitor.py при импорте загружал requests, bs4 и lxml.
from .monitor_base import case_folder as _case_folder, safe_name as _safe_name  # noqa: E402


def _read_case_folder(case):
    from . import license as LIC
    if not LIC.COMMERCIAL_BUILD:
        return _case_folder(case)
    own=(case["folder"] if "folder" in case.keys() else "") or ""
    if own and Path(own).is_dir():
        return Path(own)
    from .paths import cases_root
    return cases_root()/_safe_name(case["client"] or "Без доверителя")/_safe_name(
        case["number"] or case["uid"] or f"дело {case['id']}")


def _text_of(path: Path):
    """Текст сохранённого документа (txt, html, pdf, docx)."""
    ext = path.suffix.lower()
    if ext in (".txt", ".md", ".log", ".csv", ".json", ".xml", ".ini", ".srt", ".vtt"):
        return path.read_text(encoding="utf-8", errors="replace")
    if ext in (".html", ".htm"):
        from bs4 import BeautifulSoup
        return BeautifulSoup(path.read_bytes(), "lxml").get_text("\n", strip=True)
    if ext == ".pdf":
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(str(path)).pages)
    if ext == ".docx":
        import docx
        return "\n".join(p.text for p in docx.Document(str(path)).paragraphs)
    if ext == ".doc":
        return doc_text(path)
    if ext == ".rtf":
        raw = path.read_text(encoding="cp1251", errors="replace")
        return re.sub(r"\\[a-z]+-?\d* ?|[{}]", "", raw)
    raise ValueError(f"текст из файлов {ext or 'без расширения'} не извлекается")


def doc_text(path: Path):
    """Текст документа Word 97–2003 (.doc) без Word: текст в таких файлах хранится в кодировке UTF-16LE —
    выбираются достаточно длинные участки букв, цифр и знаков препинания."""
    data = Path(path).read_bytes()
    runs = re.findall(rb"(?:[\x09\x0a\x0d\x20-\x7e\xa0-\xff]\x00|[\x01-\x5f\x91-\xff]\x04|[\x13-\x26\x30-\x3a]\x20|\x16\x21)"
                      rb"{12,}", data)
    parts = []
    for r in runs:
        t = r.decode("utf-16le", errors="ignore")
        if len(re.findall(r"[А-Яа-яЁё]", t)) >= 3 or len(t) >= 40:
            parts.append(t.replace("\r", "\n"))
    return "\n".join(parts)


def _cut(text, limit=MAX_TEXT):
    text = text or ""
    return text if len(text) <= limit else text[:limit] + f"\n…[текст сокращён: показано {limit} из {len(text)} знаков]"


# ---------------------------------------------------------------- инструменты: чтение
def t_list_cases(db, a):
    from .groups import client_key
    text = (a.get("query") or "").lower().strip()
    client = client_key(a.get("client") or "")
    state = a.get("state") or "active"
    group = (a.get("group") or "").lower().strip()
    gm = db.groups_by_case()
    out = []
    for c in db.cases():
        st = c["state"] or "В производстве"
        if state == "active" and st == "Архив":
            continue
        if state not in ("active", "all") and st != state:
            continue
        ck = client_key(c["client"])
        if client and client not in ck and not (ck and (client.startswith(ck + " ") or ck.startswith(client + " "))):
            continue
        names = [n for _i, n in gm.get(c["id"], [])]
        if group and not any(group in n.lower() for n in names):
            continue
        fields=("client","number","uid","court_name","result","opponent") if _commercial() else (
            "client","number","uid","court_name","parties","notes","result","opponent")
        hay = " ".join(str(c[k] or "") for k in fields).lower() + " " + " ".join(names).lower()
        if text and text not in hay:
            continue
        out.append(_case_brief(c, names, lambda: db.events(c["id"])))
    limit = _bounded(a,"limit",200,1,200) if _commercial() else int(a.get("limit") or 200)
    return {"total": len(out), "cases": out[:limit]}


def t_get_case(db, a):
    from . import chains as CH
    c = _find_case(db, a)
    gm = db.groups_by_case()
    ev=db.events(c["id"])
    d = _case_brief(c, [n for _i, n in gm.get(c["id"], [])], ev)
    d.update(_clean({"url":_public_link(c["url"]) if _commercial() else c["url"],
                     "entry_date":c["entry_date"],"status":c["status"],"first_instance_number":c["fi_number"],
                     "first_instance_court":c["fi_court"],"last_checked":c["last_checked"]}))
    if _commercial():
        d["privacy_note"]=_LOCAL_REDACTION+" Для документов используйте case_files/read_act с разрешением на материалы."
    else:
        d.update(_clean({"notes":c["notes"],"check_error":c["check_error"]}))
        try:
            d["folder"]=str(_read_case_folder(c))
        except Exception:
            pass
    n=_bounded(a,"events",40,1,100) if _commercial() else int(a.get("events") or 40)
    d["events"] = [_clean({"date": e["event_date"], "time": projected_event_clock(e), "name": e["name"], "result": e["result"],
                           "place": e["place"] if "place" in e.keys() else None}) for e in ev[-n:]]
    if len(ev) > n:
        d["events_note"] = f"показаны последние {n} из {len(ev)} событий"
    if _commercial():
        d["deadlines"]=[_clean({"deadline_id":r["id"],"title":r["title"],"due_date":r["due_date"],
                                "base_date":r["base_date"],"done":bool(r["done"])})
                        for r in db.conn.execute("SELECT id,title,due_date,base_date,done FROM deadlines WHERE case_id=? ORDER BY due_date LIMIT 200",(c["id"],))]
        d["acts"]=[_clean({"act_id":r["id"],"name":r["name"],"url":_public_link(r["url"]),"detected_at":r["detected_at"]})
                   for r in db.conn.execute("SELECT id,name,url,detected_at FROM acts WHERE case_id=? ORDER BY id DESC LIMIT 200",(c["id"],))]
        d["acts"] += [_clean({"arb_act_id":r["id"],"name":r["name"],"date":r["act_date"],"detected_at":r["detected_at"]})
                      for r in db.conn.execute("SELECT id,name,act_date,detected_at FROM arb_acts WHERE case_id=? ORDER BY id DESC LIMIT 200",(c["id"],))]
    else:
        d["deadlines"] = [_clean({"deadline_id": r["id"], "title": r["title"], "due_date": r["due_date"], "base_date": r["base_date"],
                                  "basis": r["basis"], "done": bool(r["done"]), "note": r["note"]})
                          for r in db.conn.execute("SELECT * FROM deadlines WHERE case_id = ? ORDER BY due_date", (c["id"],))]
        d["acts"] = [_clean({"act_id": r["id"], "name": r["name"], "file": r["saved_path"], "url": r["url"],
                             "detected_at": r["detected_at"]})
                     for r in db.conn.execute("SELECT * FROM acts WHERE case_id = ? ORDER BY id", (c["id"],))]
        # арбитражные дела (КАД): акты хранятся в отдельном реестре arb_acts
        d["acts"] += [_clean({"arb_act_id": r["id"], "name": r["name"], "date": r["act_date"], "file": r["saved_path"],
                              "detected_at": r["detected_at"]})
                      for r in db.conn.execute("SELECT * FROM arb_acts WHERE case_id = ? ORDER BY id", (c["id"],))]
    ga = db.conn.execute("SELECT * FROM gas_appeals WHERE case_id = ? ORDER BY id DESC", (c["id"],)).fetchall()
    if ga:
        d["gas_appeals"] = [_clean({"number": r["number"], "date": r["reg_date"], "kind": r["kind"], "status": r["status"]})
                            for r in ga[:30]]
    lk = db.conn.execute("SELECT * FROM mos_lk WHERE case_id = ? ORDER BY id DESC", (c["id"],)).fetchall()
    if lk:
        d["mos_lk"] = [_clean({"kind": "ходатайство об ознакомлении" if r["kind"] == "access" else "документ",
                               "number": r["number"], "filed": r["filed"], "status": r["status"]}) for r in lk[:30]]
    from . import plan as PL
    pl = PL.items(db, c["id"])
    if pl:
        d["hearing_plan"] = [_plan_view(PL,r) for r in (pl[:200] if _commercial() else pl)]
    d["writs"] = _writs_of(db, c)
    try:
        from . import sums
        ss = sums.summary(db, c)
        if ss:
            d["sums_summary"] = {k:v for k,v in ss.items() if k!="source"} if _commercial() else ss
    except Exception:  # noqa — сводка сумм не должна мешать карточке дела
        pass
    chain, basis = CH.members(db, c["id"])
    if len(chain) > 1:
        d["chain"] = [_clean({"case_id": x["id"], "number": x["number"], "court": x["court_name"],
                              "instance": x["instance"], "state": x["state"], "link": CH.BASIS.get(basis.get(x["id"]), "")})
                      for x in chain]
    return d


def t_upcoming(db, a):
    from . import deadlines as DL
    days = _bounded(a,"days",14,1,365) if _commercial() else int(a.get("days") or 14)
    now = datetime.now(timezone(timedelta(hours=3))).replace(tzinfo=None)
    till = now + timedelta(days=days)
    hearings = []
    for c in db.cases():
        slot = projected_next_hearing(c, lambda: db.events(c["id"]))
        parsed = parse_slot(slot)
        if not parsed:
            continue
        dt, unknown = parsed
        if not (now.date() <= dt.date() <= till.date() if unknown else now <= dt <= till):
            continue
        hearings.append(_clean({"when": slot, "case_id": c["id"], "number": c["number"], "court": c["court_name"],
                                "client": c["client"], "opponent": c["opponent"]}))
    hearings.sort(key=lambda x: order(x["when"]))
    dl = [_clean({"due_date": r["due_date"], "days_left": DL.days_left(r["due_date"]),
                  "legal_due": (r["legal_due"] if r["legal_due"] != r["due_date"] else None), "title": r["title"],
                  "case_id": r["case_id"], "number": r["number"], "court": r["court_name"], "client": r["client"],
                  "basis": r["basis"]}) for r in DL.open_deadlines(db, days)]
    result = {"period_days": days, "hearings": hearings, "deadlines": dl}
    if _commercial():
        cap = 200
        result["deadlines"] = [{k:v for k,v in item.items() if k!="basis"} for item in dl[:cap]]
        result["hearings"] = hearings[:cap]
        capped = [key for key in ("hearings", "deadlines") if len(result[key]) == cap]
        if capped:
            result["may_be_truncated"] = capped
    return result


def t_list_changes(db, a):
    days = _bounded(a,"days",7,1,365) if _commercial() else int(a.get("days") or 7)
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    q = ("SELECT changes.*, cases.number, cases.client, courts.name AS court_name FROM changes "
         "LEFT JOIN cases ON cases.id = changes.case_id LEFT JOIN courts ON courts.id = cases.court_id "
         "WHERE changes.detected_at >= ?")
    params = [since]
    if a.get("case_id"):
        q += " AND changes.case_id = ?"; params.append(int(a["case_id"]))
    if not a.get("technical"):
        # сбои проверки, их восстановление и ошибки скачивания — технический журнал (technical=true)
        from .bot_views import SERVICE_KINDS
        q += " AND COALESCE(changes.kind, '') NOT IN (" + ",".join("?" * len(SERVICE_KINDS)) + ")"
        params += list(SERVICE_KINDS)
    q += " ORDER BY changes.detected_at DESC LIMIT ?"
    params.append(_bounded(a,"limit",200,1,200) if _commercial() else int(a.get("limit") or 200))
    changes=[_clean({"when":r["detected_at"],"kind":r["kind"],
                     "text":None if _commercial() else r["description"],"case_id":r["case_id"],
                     "number":r["number"],"court":r["court_name"],"client":r["client"]})
             for r in db.conn.execute(q,params)]
    return dict(changes=changes,note=_LOCAL_REDACTION) if _commercial() else {"changes":changes}


def t_read_act(db, a):
    r = db.conn.execute("SELECT * FROM acts WHERE id = ?", (int(a["act_id"]),)).fetchone()
    if r is None:
        raise ValueError("судебный акт не найден")
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        c=db.case(r["case_id"])
        if c is None:
            raise ValueError("Акт не связан с делом.")
        if (a.get("case_id") or a.get("number")) and _find_case(db,a)["id"]!=c["id"]:
            raise ValueError("Акт относится к другому делу.")
        p=_require_case_document(db,{"case_id":c["id"],"path":r["saved_path"] or ""})
    if not LIC.COMMERCIAL_BUILD and r["saved_path"] and not Path(r["saved_path"]).exists():
        from . import inbox as IB             # файл перенесён внутри папки дела — найти по имени
        if IB.relocate_acts(db):
            r = db.conn.execute("SELECT * FROM acts WHERE id = ?", (int(a["act_id"]),)).fetchone()
    if not r["saved_path"] or not Path(r["saved_path"]).exists():
        raise ValueError("файл акта не сохранён на компьютере: " + (r["url"] or ""))
    path = Path(r["saved_path"])
    return {"name": r["name"], "file": r["saved_path"], "text": _cut(_text_or_index(db, path, {"case_id":r["case_id"],"path":str(path)} if _commercial() else None))}


def t_case_files(db, a):
    c = _find_case(db, a)
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        roots=_document_roots(db,c)
        if not roots:
            raise ValueError("Привяжите к делу отдельную папку материалов.")
        files,seen=[],set()
        examined=0
        for root in roots:
            for parent,dirs,names in os.walk(root,followlinks=False):
                # Prevent a symlink/junction directory from broadening the walk.
                dirs[:]=[name for name in dirs if _local_path(Path(parent)/name) is not None]
                examined+=len(dirs)+len(names)
                for name in names:
                    if examined>5000 or len(files)>=500:
                        break
                    p=Path(parent)/name
                    if p in seen or not _inside_case_folders(db,p,roots) or not p.is_file():
                        continue
                    st=p.stat()
                    if st.st_size>40*1024*1024:
                        continue
                    seen.add(p)
                    files.append({"path":str(p),"name":str(p.relative_to(root)),"size":st.st_size,
                                  "modified":datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")})
                if examined>5000 or len(files)>=500:
                    break
            if examined>5000 or len(files)>=500:
                break
        return {"case_id":c["id"],"folder":str(roots[0]),"folders":[str(r) for r in roots],"files":files,
                "limited":examined>5000 or len(files)>=500}
    root=_read_case_folder(c)
    files=[]
    for p in sorted(root.rglob("*")):
        if p.is_file() and len(files)<500:
            st=p.stat()
            files.append({"path":str(p),"name":str(p.relative_to(root)),"size":st.st_size,
                          "modified":datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")})
    return {"folder":str(root),"files":files}


def _own_folder(db, a):
    from . import inbox as IB
    c = _find_case(db, a)
    own = IB.own_folder(c)
    if own is None:
        raise ValueError("к делу не привязана папка материалов (папка в OneDrive); проверьте check_folders")
    return c, own


def t_check_folders(db, a):
    from . import folders as FD
    return FD.check(db, active_only=not a.get("all"))


def t_sort_inbox(db, a):
    from . import inbox as IB
    if a.get("case_id") in (None, "") and not a.get("number"):
        return {"folders": IB.sort_all(db, dry_run=bool(a.get("dry_run")))}
    c = _find_case(db, a)
    folders = IB.case_folders(db, c)      # все папки дела (к делу можно привязать несколько)
    if not folders:
        raise ValueError("к делу не привязана папка материалов (папка в OneDrive); проверьте check_folders")
    results = []
    for own in folders:
        res = IB.sort_folder(own, db, threshold=a.get("threshold") or None, dry_run=bool(a.get("dry_run")))
        results.append(res)
        if not a.get("dry_run") and (res.get("moved") or res.get("duplicates")):
            db.add_change(c["id"], f"Claude: разобраны «Входящие» папки дела — перенесено {res.get('moved', 0)}, "
                                   f"дубликатов {res.get('duplicates', 0)}, осталось {res.get('left_in_inbox', 0)}", "Документ")
    return results[0] if len(results) == 1 else {"folders": results}


def t_case_inventory(db, a):
    from . import inbox as IB
    _c, own = _own_folder(db, a)
    files = IB.inventory(own)
    sec = a.get("section")
    items = [dict(file=k, **{x: v.get(x) for x in ("section", "kind", "date", "size", "modified", "summary", "keywords")
                             if v.get(x) not in (None, "")})
             for k, v in sorted(files.items()) if not sec or (v.get("section") or "").lower().startswith(sec.lower())]
    no_summary = sum(1 for v in files.values() if not v.get("summary"))
    return {"folder": str(own), "opis": str(own / IB.service_name() / IB.OPIS_MD), "files": len(files),
            "without_summary": no_summary, "items": items[:int(a.get("limit") or 400)]}


def t_set_inventory(db, a):
    from . import inbox as IB
    _c, own = _own_folder(db, a)
    return IB.set_inventory(own, a.get("items") or [])


def t_search_files(db, a):
    from . import fileindex
    from . import inbox as IB
    folders, ids = None, None
    if a.get("case_id") not in (None, "") or a.get("number"):
        c = _find_case(db, a)
        own = IB.case_folders(db, c)          # поиск по всем папкам дела
        if not own:
            raise ValueError("к делу не привязана папка материалов (папка в OneDrive); проверьте check_folders")
        folders, ids = own, [c["id"]]
    from . import docsearch
    budget = int(a.get("time_budget") or 60)
    upd = fileindex.refresh(db, case_ids=ids, time_budget=budget)
    hits, engine, _ = docsearch.search_all(db, a["query"], folders, int(a.get("limit") or 20), time_budget=0)
    return {"query": a["query"], "results": hits, "engine": engine, "index": upd,
            "hint": "текст найденного документа - read_document; сканы без текстового слоя требуют явного распознавания"}


def t_read_document(db, a):
    """Текст сохранённого файла постранично, без запуска векторного движка."""
    p=_require_case_document(db,a)
    offset = max(0, int(a.get("offset") or 0))
    limit = max(1000, min(int(a.get("max_chars") or 30000), 100000))
    text = _text_or_index(db, p, a)
    page = text[offset:offset + limit]
    end = offset + len(page)
    return {"file": str(p), "offset": offset, "total_chars": len(text), "source": "file",
            "next_offset": end if end < len(text) else None, "truncated": end < len(text), "text": page}


# Файлы, которые читать через инструменты нельзя даже внутри разрешённых папок: база программы и её копии
# (в них настройки, журнал синхронизации), профили браузера, исполняемые файлы.
_DENY_SUFFIXES = {".db", ".db-wal", ".db-shm", ".db-journal", ".sqlite", ".bak", ".log", ".exe", ".dll", ".key", ".pem",
                  ".pfx", ".p12", ".ppk", ".kdbx", ".env"}


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _norm(p: Path) -> Path:
    return Path(os.path.normcase(str(p.resolve())))


def _local_path(path):
    """Absolute local path without traversal, UNC, ADS or symlink/junction redirection."""
    try:
        p=Path(path)
        raw=str(p)
        if not p.is_absolute() or raw.startswith(("\\\\","//")) or ".." in p.parts:
            return None
        if any(":" in part or "\x00" in part for part in p.parts[1:]):
            return None
        resolved=_norm(p)
        # Do not silently follow an alias/junction even if its target is under
        # another case root. Lexical and resolved ownership must agree.
        if os.path.normcase(os.path.abspath(p))!=str(resolved):
            return None
        return resolved
    except (OSError,ValueError,TypeError,RuntimeError):
        return None


def _commercial_root(path):
    from .paths import app_dir,cases_root,documents_dir
    from .product_scope import local_root
    p=_local_path(path)
    if p is None or not p.is_dir():
        return None
    home=_norm(app_dir())
    case_base=_norm(cases_root())
    personal_home=_norm(Path.home())
    broad=[home,case_base,personal_home,_norm(documents_dir())]
    broad += [personal_home/name for name in ("Documents","Desktop","Downloads","OneDrive",
                                              "Документы","Рабочий стол","Загрузки")]
    for key in ("OneDrive","OneDriveConsumer","OneDriveCommercial"):
        if os.environ.get(key):
            broad.append(_norm(Path(os.environ[key])))
    if p in (home/"ГАС Правосудие",Path(p.anchor)) or any(_within(container,p) for container in broad):
        return None
    protected=[local_root()]
    for key in ("SystemRoot","WINDIR","ProgramFiles","ProgramFiles(x86)","ProgramData","APPDATA","LOCALAPPDATA"):
        if os.environ.get(key):
            protected.append(Path(os.environ[key]))
    if any(_within(p,_norm(root)) or _within(_norm(root),p) for root in protected):
        return None
    if _within(p,home) and not any(_within(p,home/subdir) for subdir in ("Дела","ГАС Правосудие")):
        return None
    return p


def _commercial_case_roots(db,case=None):
    """Build only real per-case roots. A shared container, missing link or
    ancestor of a different case's folder is not a permission grant.
    Identically linked folders can legitimately be shared by case instances.
    """
    rows=db.conn.execute("SELECT id,folder,client,number,uid FROM cases").fetchall()
    links={}
    for row in db.conn.execute("SELECT case_id,path FROM case_folders WHERE COALESCE(path,'')!=''"):
        links.setdefault(row["case_id"],[]).append(row["path"])
    candidates=[]
    seen=set()
    for c in rows:
        names=links.get(c["id"],[])+([c["folder"]] if c["folder"] else [])
        if not names:
            # Standard generated per-case folder is valid if it already exists,
            # never grant the entire cases root and never create folders here.
            names=[_read_case_folder(c)]
        for name in names:
            root=_commercial_root(name)
            if root is not None and (c["id"],root) not in seen:
                candidates.append((c["id"],root))
                seen.add((c["id"],root))
    out=[]
    for cid,root in candidates:
        if case is not None and cid!=case["id"]:
            continue
        if any(other_cid!=cid and other!=root and _within(other,root)
               for other_cid,other in candidates):
            continue
        if root not in out:
            out.append(root)
    return out


def _document_roots(db,case=None):
    from .paths import app_dir,cases_root
    if _commercial():
        return _commercial_case_roots(db,case)
    roots=[cases_root(),app_dir()/"ГАС Правосудие"]
    for c in db.cases():
        for fp in db.case_folder_paths(c["id"]):
            if fp:
                roots.append(Path(fp))
    return [_norm(r) for r in roots if str(r).strip()]


def _inside_case_folders(db,path: Path,roots=None):
    """A commercial document must match an actual case folder and safe type."""
    from .paths import app_dir
    roots=_document_roots(db) if roots is None else roots
    if _commercial():
        rp=_local_path(path)
        if rp is None or rp.suffix.lower() not in {".pdf",".docx",".txt",".md",".rtf",".html",".htm"}:
            return False
        from .product_scope import local_root
        home=_norm(app_dir())
        if _within(rp,_norm(local_root())):
            return False
        if _within(rp,home) and not any(_within(rp,home/name) for name in ("Дела","ГАС Правосудие")):
            return False
        forbidden={"cookies","login data","local state","preferences","web data",
                   "credentials","tokens","token","secrets","secret","passwords","password","config","settings",
                   "пароли","пароль","секреты","секрет","учетные данные","токены","токен",
                   ".git",".ssh",".gnupg",".aws",".azure",".config","browser","user data","profile","profiles"}
        if any(part.lower() in forbidden for part in rp.parts) or rp.stem.lower() in forbidden:
            return False
        if re.search(r"(^|[\W_])(credentials?|passwords?|secrets?|tokens?|api[_-]?keys?|парол[ьи]|токен[ы]?)([\W_]|$)",rp.stem,re.I):
            return False
    else:
        rp=_norm(path)
    if rp.suffix.lower() in _DENY_SUFFIXES or any(part.lower() in ("гас-браузер","резервные копии") for part in rp.parts):
        return False
    return any(_within(rp,r) for r in roots)


def _require_case_document(db,a):
    """The user's current document permission is necessary but not a
    path-wide grant. Commercial callers must identify the case as well.
    """
    p=Path(a["path"])
    roots=None
    if _commercial():
        c=_find_case(db,a)
        roots=_document_roots(db,c)
    if not _inside_case_folders(db,p,roots):
        raise ValueError("читать можно только файлы документов из папок выбранного дела" if _commercial()
                         else "читать можно только файлы документов из папок дел")
    if not p.exists() or not p.is_file():
        raise ValueError("файл не найден")
    if _commercial():
        st=p.stat()
        if st.st_size>40*1024*1024:
            raise ValueError("Файл превышает лимит внешнего MCP (40 МБ).")
        # No automatic OneDrive hydration or access through multiply-linked
        # files. Re-check file availability immediately before extraction.
        if getattr(st,"st_nlink",1)>1 or getattr(st,"st_file_attributes",0)&(0x1000|0x40000|0x400000):
            raise ValueError("Файл недоступен для внешнего MCP.")
    return p


def t_read_file(db, a):
    p=_require_case_document(db,a)
    return {"file":str(p),"text":_cut(_text_or_index(db,p,a))}


def _document_for_outline(db, a):
    """Извлечение только из разрешённого локального файла, без индексатора."""
    p=_require_case_document(db,a)
    return p,_text_or_index(db,p,a)


def _local_outline(text):
    """Приблизительное оглавление по видимым заголовкам исходного текста, без OCR/векторов.
    Идентификатор содержит хеш текста, поэтому при изменении файла старый id не применяется.
    Ни страницы, ни разделы, которых нет в исходном тексте, не выдумываются.
    """
    import hashlib
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]
    marks = []
    pos = 0
    capped = False
    for line in text.splitlines(keepends=True):
        title = line.strip()
        level = 0
        if title and len(title) <= 180:
            md = re.fullmatch(r"(#{1,6})\s+(.+)", title)
            if md:
                level = min(3, len(md.group(1)))
                title = md.group(2)
            elif re.fullmatch(r"(РЕШЕНИЕ|ОПРЕДЕЛЕНИЕ|ПОСТАНОВЛЕНИЕ|ПРИГОВОР|СУДЕБНЫЙ ПРИКАЗ)(?:\s*:)?", title,
                              flags=re.I):
                level = 1
            elif re.fullmatch(r"(УСТАНОВИЛ(?:А)?|РЕШИЛ(?:А)?|ОПРЕДЕЛИЛ(?:А)?|ПОСТАНОВИЛ(?:А)?)(?:\s*:)?",
                              title, flags=re.I):
                level = 2
            elif re.match(r"^(РАЗДЕЛ|ГЛАВА|ЧАСТЬ)\s+[\dIVXLCDM]+(?:[.\s]|$)", title, flags=re.I):
                level = 1
            elif re.match(r"^Статья\s+\d+(?:\.\d+)*(?:[.\s]|$)", title, flags=re.I):
                level = 2
            elif re.match(r"^\d+(?:\.\d+)*\.\s+\S", title):
                level = min(3, 1 + title.partition(" ")[0].count("."))
        if level:
            if len(marks) >= 500:
                capped = True
                break
            marks.append((pos, level, title))
        pos += len(line)
    if not marks or marks[0][0] > 0:
        marks.insert(0, (0, 1, "Начало документа" if marks else "Документ"))
    sections = []
    for i, (start, level, title) in enumerate(marks):
        # Секция включает свои подразделы, но не следующую секцию того же или более высокого уровня.
        end = next((other[0] for other in marks[i + 1:] if other[1] <= level), len(text))
        sections.append({"id": f"{digest}:{start}", "level": level, "title": title, "pages": None,
                         "start": start, "end": end, "chars": end - start,
                         "preview": text[start:min(end, start + 180)]})
    if capped:
        # Не приписывать последнему разделу всё содержимое после необработанного заголовка.
        for section in sections:
            if section["end"] > pos:
                section["end"] = pos
                section["chars"] = pos - section["start"]
                section["preview"] = text[section["start"]:min(pos, section["start"] + 180)]
    return sections, capped


def t_document_outline(db, a):
    p, text = _document_for_outline(db, a)
    sections, capped = _local_outline(text)
    max_level = max(1, min(int(a.get("max_level") or 3), 3))
    return {"file": str(p), "source": "file", "sections": [s for s in sections if s["level"] <= max_level],
            "truncated": capped, "note": "оглавление по текстовым заголовкам; номера страниц недоступны"}


def t_read_section(db, a):
    p, text = _document_for_outline(db, a)
    sections, _capped = _local_outline(text)
    section = next((s for s in sections if s["id"] == a["section"]), None)
    if section is None:
        raise ValueError("раздел не найден или файл изменился — вызовите document_outline заново")
    body = text[section["start"]:section["end"]]
    offset = max(0, int(a.get("offset") or 0))
    limit = max(1000, min(int(a.get("max_chars") or 30000), 100000))
    page = body[offset:offset + limit]
    end = offset + len(page)
    return {"file": str(p), "source": "file", "section": section, "offset": offset,
            "total_chars": len(body), "next_offset": end if end < len(body) else None,
            "truncated": end < len(body), "text": page}


def _text_or_index(db, path: Path, case_args=None):
    """Обычное чтение текста. Не запускает векторный поиск даже для скана."""
    if _commercial():
        # Legacy path-shaped requests keep their return shape, but have exactly
        # the same local-only parser budgets and verified descriptor as pages.
        if not isinstance(case_args,dict):
            raise ValueError("Дело недоступно.")
        safe=_require_case_document(db,case_args)
        if safe != path:
            raise ValueError("Документ изменился.")
        ident=Pages._identity(safe)
        if ident is None:
            raise ValueError("Документ недоступен.")
        suffix=safe.suffix.lower()
        raw=Pages._checked_bytes(safe,ident,Pages._input_budget(suffix))
        text=Pages._extract(raw,suffix)
        if _require_case_document(db,case_args)!=safe or Pages._identity(safe)!=ident:
            raise ValueError("Документ изменился.")
        return text.replace("\r\n","\n").replace("\r","\n") if suffix in (".txt",".md",".rtf") else text
    try:
        text = _text_of(path)
    except ValueError:
        text = ""
    if not (text or "").strip():
        raise ValueError("текст из файла не извлекается; для сканов без текстового слоя "
                         "откройте векторный поиск и распознавание вручную в CourtMonitor")
    return text


def t_list_gas_appeals(db, a):
    text = (a.get("query") or "").lower()
    rows = db.conn.execute("SELECT * FROM gas_appeals ORDER BY reg_date DESC, id DESC").fetchall()
    out = []
    for r in rows:
        hay = " ".join(str(r[k] or "") for k in ("number", "court", "case_number", "kind", "status")).lower()
        if text and text not in hay:
            continue
        if a.get("status") and (a["status"].lower() not in (r["status"] or "").lower()):
            continue
        reg = db.case(r["case_id"]) if r["case_id"] else None
        out.append(_clean({"number": r["number"], "date": r["reg_date"], "court": r["court"], "case_number": r["case_number"],
                           "kind": r["kind"], "status": r["status"], "case_id": r["case_id"],
                           "registry_case_number": (reg["number"] or "").split("~")[0].strip() if reg else None,
                           "linked_manually": bool(r["case_manual"]) or None}))
    lim=_bounded(a,"limit",100,1,100) if _commercial() else int(a.get("limit") or 100)
    return {"total":len(out),"appeals":out[:lim]}


def t_link_appeal(db, a):
    from . import gas
    r = db.conn.execute("SELECT * FROM gas_appeals WHERE number = ?", (a["appeal_number"],)).fetchone()
    if r is None:
        raise ValueError("обращение с таким номером не найдено (list_gas_appeals)")
    if a.get("unlink"):
        gas.link_manual(db, r["id"], None)
    else:
        gas.link_manual(db, r["id"], _find_case(db, a)["id"])
    r = db.conn.execute("SELECT * FROM gas_appeals WHERE id = ?", (r["id"],)).fetchone()
    return {"appeal": r["number"], "case_id": r["case_id"], "manual": bool(r["case_manual"])}


def t_list_mos_lk(db, a):
    kind = "access" if (a.get("kind") or "docs").startswith("acc") else "doc"
    rows = db.conn.execute("SELECT * FROM mos_lk WHERE kind = ? ORDER BY filed DESC, id DESC", (kind,)).fetchall()
    out=[_clean({"number":r["number"],"filed":r["filed"],"court":r["court"],
                 "party":None if _commercial() else r["party"],"case_number":r["case_number"],
                 "status":r["status"],"comment":None if _commercial() else r["comment"],"case_id":r["case_id"]})
         for r in rows]
    lim=_bounded(a,"limit",100,1,100) if _commercial() else int(a.get("limit") or 100)
    return {"kind":"ходатайства об ознакомлении" if kind=="access" else "поданные документы",
            "total":len(out),"items":out[:lim]}


def t_find_court(db, a):
    q = (a.get("query") or "").lower().replace("ё", "е")
    out = [_clean({"court_id": c["id"], "name": c["name"], "region": c["region"], "site": _public_link(c["url"]) if _commercial() else c["url"], "platform": c["platform"]})
           for c in db.courts() if q in (c["name"] or "").lower().replace("ё", "е")]
    return {"courts": out[:50]}


def t_court_contacts(db, a):
    from . import phonebook as PB
    c = None
    if a.get("case_id") or a.get("number"):
        c = _find_case(db, a)
        court = db.court(c["court_id"])
    else:
        q = (a.get("court") or "").lower().replace("ё", "е")
        hits = [c for c in db.courts() if q and q in (c["name"] or "").lower().replace("ё", "е")]
        if not hits:
            raise ValueError("суд не найден; уточните наименование (find_court)")
        court = hits[0]
    if court is None:
        raise ValueError("суд дела не определён")
    pb = PB.load(db, court["id"])
    entries = PB.all_entries(pb["data"]) if pb else []
    q = (a.get("query") or "").lower()
    if q:
        entries = [e for e in entries if q in PB.describe(e).lower()]
    head = (pb["data"].get("header") if pb else None) or {}
    return _clean({"court": court["name"], "site": court["url"], "address": head.get("address"),
                   "phones": head.get("phones"), "email": head.get("email"),
                   "updated": pb["updated_at"] if pb else None,
                   "judge": c["judge"] if c is not None else None,
                   "judge_staff": [PB.describe(e) for e in PB.judge_staff(pb["data"], c["judge"])] if c is not None and pb else None,
                   "entries": [PB.describe(e) for e in entries[:150]],
                   "note": None if pb else "справочник по этому суду ещё не собран (вкладка «Суды» → «Телефонный справочник»)"})


def t_list_templates(db, a):
    from . import ai_tasks as T
    own = T.custom(db)
    groups = [{"group": g, "templates": names} for g, names in T.GROUPS]
    if own:
        groups.append({"group": "Мои шаблоны", "templates": list(own)})
    return {"groups": groups, "note": "текст задания — get_template; общие правила составления документов — в get_template"}


def t_get_template(db, a):
    from . import ai_tasks as T
    name, text = T.find(a.get("name") or "", db)
    if name is None:
        raise ValueError("шаблон не найден или название неоднозначно; список — list_templates")
    return {"name": name, "task": text, "rules": T.SYSTEM}


def t_brief_status(db, a):
    from . import casebrief as CB
    c = _find_case(db, a)
    st = CB.status(db, c)
    st["brief"] = _cut(st["brief"], 50000)
    st["note"] = ("Сначала используй сводку (brief); читай только файлы из to_analyze (read_file / read_act), начиная "
                  "со стенограмм и расшифровок (transcript: true); затем дополни сводку по правилам guide и сохрани её "
                  "через save_brief, передав прочитанные файлы в analyzed, нечитаемые (сканы без текста) — в unreadable; "
                  "перечень действий к ближайшему заседанию запиши в программу через set_hearing_plan; сведения о "
                  "сторонах из прочитанных материалов внеси в карточку «Стороны спора» через set_party (раздел 11 "
                  "guide): parties — что уже есть, missing_required — чего не хватает.")
    st["guide"] = CB.GUIDE
    from . import case_parties as P
    if not P.items(db, c["id"]):
        try:
            P.import_from_case(db, c)             # участники из сведений суда — основа для дополнения
        except Exception:  # noqa
            pass
    st["parties"] = t_case_parties(db, {"case_id": c["id"]})["parties"]
    from . import plan as PL
    st["hearing_plan"] = [PL.as_dict(r) for r in PL.items(db, c["id"])]
    st["next_hearing"] = PL.fmt(c["next_hearing"])
    return st


def t_save_brief(db, a):
    from . import casebrief as CB
    c = _find_case(db, a)
    r = CB.save(db, c, a["markdown"], a.get("analyzed") or [], a.get("unreadable") or [], a.get("skipped") or [])
    db.add_change(c["id"], f"Сводка по делу обновлена: {Path(r['saved']).name} (в реестре файлов: {r['registry_files']})",
                  "Документ")
    from . import case_parties as P
    parts = P.items(db, c["id"])
    gaps = {P.display_name(p) or p["role"]: P.missing(p, c["category"] or "") for p in parts}
    gaps = {k: v for k, v in gaps.items() if v}
    if not parts:
        r["parties_reminder"] = ("Карточка «Стороны спора» пуста: внеси участников из материалов дела через set_party "
                                 "(раздел 11 guide).")
    elif gaps:
        r["parties_missing"] = gaps
        r["parties_reminder"] = ("Проверь, нет ли недостающих сведений о сторонах в прочитанных материалах, и внеси их через "
                                 "set_party; чего в материалах нет — перечисли в вопросах к доверителю.")
    return r


def _writs_of(db, c):
    from . import writs as WR
    st=WR.state(db,c)
    if _commercial():
        return _clean({"state":st["title"],"entered_into_force":st["force"],"immediate_execution":st["immediate"],
                       "template":st["template"],"records":[_clean({"writ_id":r["id"],
                           "kind":WR.KINDS.get(r["kind"],r["kind"]),"requested":r["requested"],"issued":r["issued"],
                           "sent":r["sent"],"received":r["received"]}) for r in WR.requests(db,c["id"])[:200]],
                       "privacy_note":_LOCAL_REDACTION})
    return _clean({"state": st["title"] or None, "detail": st["detail"] or None, "entered_into_force": st["force"] or None,
                   "immediate_execution": st["immediate"] or None, "template": st["template"],
                   "records": [_clean({"writ_id": r["id"], "kind": WR.KINDS.get(r["kind"], r["kind"]), "source": r["source"],
                                       "requested": r["requested"], "way": r["request_way"], "ref": r["request_ref"],
                                       "issued": r["issued"], "number": r["number"], "recipient": r["recipient"],
                                       "sent": r["sent"], "received": r["received"], "note": r["note"]})
                               for r in WR.requests(db, c["id"])]})


def t_writs(db, a):
    from . import writs as WR
    if a.get("case_id") or a.get("number"):
        c = _find_case(db, a)
        if not _commercial():
            WR.refresh_case(db,c)
        return dict(_writs_of(db,c),case_id=c["id"],number=c["number"])
    if not _commercial():
        WR.refresh_all(db)
    overview=WR.overview(db)
    return {"items": [_clean({"case_id": c["id"], "number": c["number"], "client": c["client"], "court": c["court_name"],
                              "state": st["title"], "detail": None if _commercial() else st["detail"], "days": st["days"], "template": st["template"]})
                      for c, st in (overview[:200] if _commercial() else overview)],
            "note": "delayed — заявление подано, лист не выдан дольше 10 дней (ориентир): обращение по шаблону «Не выдан "
                    "исполнительный лист»; не запрошен — акт вступил в силу, учтённого заявления нет: шаблон «Заявление о "
                    "выдаче исполнительного листа». Листы на госпошлину в бюджет не считаются выдачей взыскателю."}


def t_set_writ(db, a):
    from . import writs as WR
    if a.get("writ_id"):
        wid = int(a["writ_id"])
        if db.conn.execute("SELECT 1 FROM writs WHERE id = ?", (wid,)).fetchone() is None:
            raise ValueError("запись не найдена")
        if a.get("delete"):
            WR.delete(db, wid); return {"deleted": wid}
        WR.update(db, wid, **{k: a[k] for k in WR.FIELDS if k in a})
        c = db.case(db.conn.execute("SELECT case_id FROM writs WHERE id = ?", (wid,)).fetchone()[0])
    else:
        c = _find_case(db, a)
        WR.add(db, c["id"], a.get("kind") or "main", requested=a.get("requested", ""), way=a.get("request_way", ""),
               ref=a.get("request_ref", ""), issued=a.get("issued", ""), number=a.get("number_writ", "") or "",
               recipient=a.get("recipient", ""), sent=a.get("sent", ""), received=a.get("received", ""), note=a.get("note", ""))
    return _writs_of(db, c)


def t_case_parties(db, a):
    from . import case_parties as P
    c = _find_case(db, a)
    if _commercial():
        if a.get("import_from_site") not in (False,None):
            raise ValueError("Импорт участников через MCP недоступен.")
        # Explicit SQL columns: never SELECT * or migrate schemas in the read-only
        # connector. Sensitive values are used locally only for missing/format checks.
        fields=("id","role","kind","is_client","last_name","first_name","middle_name","org_name",
                "birth_date","birth_place","reg_address","legal_address","stay_address","post_address",
                "work_place","inn","snils","passport","passport_issued","ogrnip","ogrn","driver_license",
                "vehicle_cert","phone","email","power_of_attorney")
        before=_bounded(a,"after_party_id",0,0,2**63-1)
        limit=_bounded(a,"limit",50,1,100)
        rows=db.conn.execute("SELECT "+",".join(fields)+" FROM case_parties WHERE case_id=? AND id>? ORDER BY id LIMIT ?",
                             (c["id"],before,limit+1)).fetchall()
        parts=[_clean({"party_id":p["id"],"role":p["role"] if p["role"] in P.ROLES else "Иное",
                       "kind":p["kind"] if p["kind"] in P.KINDS else "person","is_client":bool(p["is_client"]),
                       "name":P.display_name(p),"missing_required":P.missing(p,c["category"] or ""),
                       "problems":P.problems(p)}) for p in rows[:limit]]
        return {"case_id":c["id"],"court":c["court_name"],"parties":parts,
                "next_after_party_id":rows[limit-1]["id"] if len(rows)>limit else None,
                "note":"ФИО/наименование, роль и проверка заполненности. Паспорт, идентификаторы, адреса, контакты, "
                       "доверенности и примечания не передаются внешнему MCP. Их заполнение остаётся локальной операцией."}
    if a.get("import_from_site"):
        P.import_from_case(db, c)
    cat = c["category"] or ""
    return {"case_id": c["id"], "court": c["court_name"],
            "parties": [dict(_clean({k: p[k] for k in p.keys() if k not in ("case_id", "gid", "created_at", "updated_at")}),
                             party_id=p["id"], name=P.display_name(p), missing_required=P.missing(p, cat) or None,
                             problems=P.problems(p) or None) for p in P.items(db, c["id"])],
            "note": "Обязательные сведения — по ст. 131 ГПК РФ; неизвестное не выдумывать: в документе указывать «НЕТ СВЕДЕНИЙ» "
                    "и спросить пользователя."}


def t_set_party(db, a):
    from . import case_parties as P
    c = _find_case(db, a)
    if a.get("party_id") and a.get("delete"):
        P.delete(db, int(a["party_id"])); return {"deleted": a["party_id"]}
    fields = a.get("fields") or {}
    pid = P.save(db, c["id"], fields, pid=int(a["party_id"]) if a.get("party_id") else None, source="ИИ")
    p = P.get(db, pid)
    return {"party_id": pid, "name": P.display_name(p), "missing_required": P.missing(p, c["category"] or ""),
            "problems": P.problems(p)}


def t_get_sums(db, a):
    from . import sums
    value=sums.get_sums(db,_find_case(db,a))
    if not _commercial():
        return value
    allowed=("case_id","number","totals","totals_date","calc_date","totals_on_calc_date","totals_by_status","received_totals","kinds")
    out={k:value[k] for k in allowed if k in value}
    row_keys=("row_id","kind","kind_key","status","amount","amount_today","period_from","period_to",
              "daily_increment","increment_unit","included_in_total","paid_on")
    receipt_keys=("receipt_id","date","amount")
    out["rows"]=[{k:r[k] for k in row_keys if k in r} for r in value.get("rows",[])[:200]]
    out["received"]=[{k:r[k] for k in receipt_keys if k in r} for r in value.get("received",[])[:200]]
    out["note"]=_LOCAL_REDACTION
    return out


def t_set_sums(db, a):
    from . import sums
    c = _find_case(db, a)
    state, text = sums.set_sums(db, c, a.get("rows") or [], replace=bool(a.get("replace")), calc_date=a.get("calc_date"),
                                source=a.get("source"), note=a.get("note"), undo=_session().undo,
                                receipts=a.get("receipts") or [])
    _log(text)
    return dict(state, journal=text, undo="отмена — undo_changes")


def t_calc236(db, a):
    from . import calc236 as C
    if a.get("date_from") and a.get("date_to") and not a.get("amount"):
        return C.period_stats(a["date_from"], a["date_to"], db)
    v, rows = C.interest236(float(a["amount"]), a["due"], a.get("until") or datetime.now().date(), C.rates(db))
    return {"interest": v, "periods": [{"from": x.isoformat(), "to": y.isoformat(), "days": n, "rate": r, "divisor": d,
                                        "sum": s} for x, y, n, r, d, s in rows]}


def t_hearing_plan(db, a):
    from . import plan as PL
    if a.get("case_id") or a.get("number"):
        c=_find_case(db,a)
        rows=PL.items(db,c["id"],include_done=not a.get("open_only"))
        return {"case_id":c["id"],"number":c["number"],"next_hearing":PL.fmt(c["next_hearing"]),
                "items":[_plan_view(PL,r) for r in (rows[:200] if _commercial() else rows)],"kinds":PL.KINDS}
    days=_bounded(a,"days",7,1,365) if _commercial() else int(a.get("days") or 7)
    cases=PL.upcoming(db,days)
    return {"cases":[{"case_id":c["id"],"number":c["number"],"client":c["client"],"court":c["court_name"],
                       "hearing":PL.fmt(c["next_hearing"]),"items":[_plan_view(PL,r) for r in (rows[:200] if _commercial() else rows)]}
                      for c,rows in (cases[:200] if _commercial() else cases)],"kinds":PL.KINDS}


def t_set_hearing_plan(db, a):
    from . import plan as PL
    c = _find_case(db, a)
    hearing = a.get("hearing") or PL.fmt(c["next_hearing"])
    ids = PL.set_plan(db, c["id"], hearing, a.get("items") or [], replace=a.get("replace", True) is not False)
    db.add_change(c["id"], f"План к заседанию {hearing or ''}: пунктов — {len(ids)}".replace("  ", " "), "План")
    return {"case_id": c["id"], "hearing": hearing, "added": len(ids),
            "items": [PL.as_dict(r) for r in PL.items(db, c["id"])]}


def t_plan_item(db, a):
    from . import plan as PL
    iid = int(a["item_id"])
    row = db.conn.execute("SELECT * FROM hearing_plan WHERE id = ?", (iid,)).fetchone()
    if row is None:
        raise ValueError("пункт плана не найден")
    if a.get("delete"):
        PL.delete(db, iid); return {"deleted": iid}
    if "done" in a:
        PL.set_done(db, iid, bool(a["done"]))
    PL.update(db, iid, a.get("text"), a.get("kind"), a.get("due"), a.get("hearing"))
    return PL.as_dict(db.conn.execute("SELECT * FROM hearing_plan WHERE id = ?", (iid,)).fetchone())


def t_stale_requests(db, a):
    from . import stale
    return dict(stale.report(db, int(a.get("days") or 0) or None),
                marks_note="отметить обращение (ответ получен, закрыто, подано повторно) - mark_stale с key из списка")


def t_mark_stale(db, a):
    from . import stale
    mark = a.get("mark") or None
    return {"key": a["key"], "mark": stale.set_mark(db, a["key"], None if mark in (None, "", "none") else mark,
                                                    a.get("note") or "")}


def t_archive_candidates(db, a):
    from . import archive_rules as AR
    return {"items": [_clean({"case_id": c["id"], "number": c["number"], "client": c["client"], "court": c["court_name"],
                              "state": c["state"], "result": c["result"], "why": why}) for c, why in AR.candidates(db)],
            "note": "в архив переводит пользователь: после его согласия - update_case (fields.state = «Архив»)"}


def t_client_variants(db, a):
    from . import groups as G
    return {"items": G.variants([c for c in db.cases() if (c["state"] or "") != "Архив"]),
            "note": "одно написание доверителя - после согласия пользователя update_case (fields.client) по каждому делу"}


# ---------------------------------------------------------------- инструменты: запись
SAVE_FORMATS = {"docx", "txt", "md", "pdf", "rtf", "html", "htm", "xlsx", "csv", "json", "ics", "png", "jpg", "jpeg"}


def t_save_document(db, a):
    """Сохранение подготовленного документа в папку дела."""
    c = _find_case(db, a)
    folder = _case_folder(c)
    name = _safe_name(a.get("filename") or "Документ")
    fmt = (a.get("format") or Path(name).suffix.lstrip(".") or "docx").lower()
    if fmt not in SAVE_FORMATS:          # исполняемые и иные опасные файлы в папку дела не записываются
        raise ValueError("сохранить можно только документ: " + ", ".join(sorted(SAVE_FORMATS)))
    if not name.lower().endswith("." + fmt):
        name = f"{name}.{fmt}"
    path = folder / name
    if path.exists() and not a.get("overwrite"):
        stem, n = path.stem, 2
        while path.exists():
            path = folder / f"{stem} ({n}){path.suffix}"; n += 1
    if fmt == "docx":
        from .docgen import save_docx       # оформление по ГОСТ Р 7.0.97 (как у документов ИИ-помощника)
        lines = (a.get("text") or "").replace("\r\n", "\n").split("\n")
        if a.get("title") and not any(ln.startswith("# ") for ln in lines):   # заголовок — после «шапки»
            i = next((n for n, ln in enumerate(lines) if ln.strip() and not ln.startswith(">")), len(lines))
            lines.insert(i, "# " + a["title"].strip().upper())
        save_docx(path, "\n".join(ln[2:].strip().upper() if ln.startswith("# ") else ln[1:].strip() if ln.startswith(">")
                                  else ln for ln in lines))
    elif a.get("base64"):
        path.write_bytes(base64.b64decode(a["base64"]))
    else:
        path.write_text(a.get("text") or "", encoding="utf-8")
    db.add_change(c["id"], f"Claude: в папку дела сохранён документ «{path.name}»", "Документ")
    return {"saved": str(path)}


def t_add_note(db, a):
    c = _find_case(db, a)
    stamp = datetime.now().strftime("%d.%m.%Y")
    notes = ((c["notes"] or "").rstrip() + f"\n{stamp}: {a['text'].strip()}").strip()
    db.update_case_fields(c["id"], notes=notes)
    db.add_change(c["id"], f"Claude: добавлено примечание «{a['text'].strip()[:200]}»", "Примечание")
    return {"case_id": c["id"], "notes": notes}


def t_add_deadline(db, a):
    from . import deadlines as DL
    c = _find_case(db, a)
    due = DL.parse_date(a["due_date"])
    if due is None:
        raise ValueError("дата окончания срока не распознана (ДД.ММ.ГГГГ или ГГГГ-ММ-ДД)")
    base = DL.parse_date(a.get("base_date") or "")
    db.conn.execute(
        "INSERT INTO deadlines(case_id, kind, title, base_date, due_date, basis, auto, done, note, created_at) "
        "VALUES (?,?,?,?,?,?,0,0,?,?)",
        (c["id"], "manual", a["title"], DL.fmt(base) if base else "", due.isoformat(), a.get("basis") or "внесён через Claude",
         a.get("note") or "", datetime.now().strftime("%Y-%m-%d %H:%M")))
    db.conn.commit()
    db.add_change(c["id"], f"{a['title']}: срок истекает {DL.fmt(due)} (внесён через Claude)", "Процессуальный срок")
    return {"case_id": c["id"], "title": a["title"], "due_date": due.isoformat()}


def t_add_case(db, a):
    from . import batch
    res = batch.add_many(db, [{"url": a["url"], "client": a.get("client") or "", "status": a.get("status") or ""}],
                         {"status": a.get("status") or "", "client": a.get("client") or "", "monitored": True})
    return {"result": batch.summary(res), "case_id": res[0][4] if res and res[0] else None}


# ---------------------------------------------------------------- инструменты: заполнение форм
_SEND_NOTE = ("Форма заполнена в окне браузера программы. Отправку выполняет пользователь: проверить форму и нажать "
              "кнопку отправки на сайте.")


def _report(rep):
    return {"filled": [x for x in rep if not x.startswith("!")], "to_do_manually": [x[1:] for x in rep if x.startswith("!")],
            "note": _SEND_NOTE}


def _files(a, key="files"):
    v = a.get(key) or []
    v = [v] if isinstance(v, str) else v
    missing = [f for f in v if not Path(f).exists()]
    if missing:
        raise ValueError("файлы не найдены: " + "; ".join(missing))
    return [str(Path(f)) for f in v]


def t_prepare_gas_appeal(db, a):
    from . import gas
    court = a.get("court") or ""
    region = a.get("region") or ""
    if a.get("case_id") or a.get("number"):
        c = _find_case(db, a)
        court = court or (c["court_name"] or "")
        region = region or gas.region_for(c["court_region"] or "") or ""
    if not court:
        raise ValueError("укажите суд-получатель (court) или дело")
    if not region:
        hit = next((x for x in db.courts() if (x["name"] or "") == court), None)
        region = gas.region_for(hit["region"]) if hit else ""
    data = {"region": region, "court": court, "subject": a["subject"], "text": a["text"],
            "response": a.get("response") or "email", "files": _files(a)}
    cfg = gas.login_config(db)
    cfg["interactive"] = True
    rep = gas.fill_letter(db, data, cfg, lambda m: None)
    return _report(rep)


def _mos_court(db, a):
    if a.get("court"):
        return a["court"]
    c = _find_case(db, a)
    court = db.court(c["court_id"])
    return (court["name"] if court else "").replace(" г. Москвы", "").strip()


def t_prepare_mos_access(db, a):
    from . import mosforms as F
    from .gas import port_of
    num = a.get("number_on_site") or ""
    process = a.get("process") or ""
    if a.get("case_id") or a.get("number"):
        c = _find_case(db, a)
        num = num or (c["number"] or "").split("~")[0].strip()
        process = process or F.CATEGORY_PROCESS.get(c["category"], F.PROCESSES[0])
    data = {"court": _mos_court(db, a), "process": process or F.PROCESSES[0], "number": num,
            "status": a.get("status") or "Представитель",
            "title": a.get("title") or "Ходатайство об ознакомлении с материалами дела",
            "file": (_files(a, "file") or [""])[0], "authority": _files(a, "authority"), "agree": True}
    return _report(F.fill_access(port_of(db), data))


def t_prepare_mos_document(db, a):
    from . import mosforms as F
    from .gas import port_of
    step = int(a.get("step") or 1)
    if step == 1:
        process = a.get("process") or ""
        if not process and (a.get("case_id") or a.get("number")):
            process = F.CATEGORY_PROCESS.get(_find_case(db, a)["category"], F.PROCESSES[0])
        data = {"court": _mos_court(db, a), "process": process or F.PROCESSES[0],
                "representative": a.get("representative", True), "authority": _files(a, "authority"),
                "diploma": (_files(a, "diploma") or [db.get_setting("rep_diploma", "") or ""])[0],
                "applicant_type": a.get("applicant_type") or "Физическое лицо",
                "last": a.get("last_name") or "", "first": a.get("first_name") or "", "middle": a.get("middle_name") or ""}
        rep = F.fill_document_step1(port_of(db), data)
        if not data["last"] and (a.get("case_id") or a.get("number")):   # заявитель — из окна «Стороны спора»
            from . import case_parties as P
            app = P.mos_applicant(db, _find_case(db, a))
            if app:
                rep += F.fill_applicant(port_of(db), app)
        return _report(rep)
    data = {"doc_type": a.get("doc_type") or "", "main": (_files(a, "main") or [""])[0],
            "attachments": _files(a, "attachments"), "receipt": (_files(a, "receipt") or [""])[0],
            "free": bool(a.get("free"))}
    return _report(F.fill_document_step2(port_of(db), data))


# ---------------------------------------------------------------- изменение карточек (общие с ИИ-помощником программы)
_SESSION = {}


def _session():
    from . import assistant as A
    if "s" not in _SESSION:
        _SESSION["s"] = A.Session()
    return _SESSION["s"]


def t_update_case(db, a):
    return _session().update_case(db, a)


def t_set_case_groups(db, a):
    return _session().set_groups(db, a)


def t_link_cases(db, a):
    return _session().link_cases(db, a)


# ---------------------------------------------------------------- управление программой (courtmon/appctl.py)
def t_claude_desktop_check(db, a):
    from . import claude_desktop as CD
    res = CD.check(bool(a.get("repair")))
    if a.get("repair"):
        db.set_setting("claude_desktop", "1")
    return res


def t_app_status(db, a):
    from . import appctl
    return appctl.status(db, check_latest=a.get("check_latest", True) is not False)


def t_app_update(db, a):
    from . import appctl
    return appctl.command("update")


def t_app_restart(db, a):
    from . import appctl
    return appctl.command("restart")


def t_app_start(db, a):
    from . import appctl
    return appctl.start()


def t_app_show(db, a):
    from . import appctl
    return appctl.command("show")


def t_program_overview(db, a):
    from . import assistant as A
    return dict(A.program_overview(db), guide=A.HELP)


def t_delete_case(db, a):
    """Удаление дела из реестра (файлы в папке дела не удаляются). Сведения сохраняются для отмены (undo_changes)."""
    if not a.get("confirm"):
        raise ValueError("удаление выполняется только с confirm=true и после подтверждения пользователя")
    c = _find_case(db, a)
    snap = {"case": dict(db.conn.execute("SELECT * FROM cases WHERE id = ?", (c["id"],)).fetchone())}
    for t in ("events", "acts", "deadlines", "changes", "case_group_members"):
        snap[t] = [dict(r) for r in db.conn.execute(f"SELECT * FROM {t} WHERE case_id = ?", (c["id"],))]
    db.delete_case(c["id"])
    _session().undo.append(("restore_case", snap))
    _log(f"удалено дело {c['id']} {c['number']} ({c['court_name']}): {a.get('reason') or ''}")
    return {"deleted": {"case_id": c["id"], "number": c["number"], "court": c["court_name"]},
            "note": "файлы в папке дела не удалены; отмена — undo_changes"}


def t_set_deadline_done(db, a):
    r = db.conn.execute("SELECT * FROM deadlines WHERE id = ?", (int(a["deadline_id"]),)).fetchone()
    if r is None:
        raise ValueError("срок не найден (deadline_id — из get_case)")
    done = 1 if a.get("done", True) else 0
    note = a.get("note")
    db.conn.execute("UPDATE deadlines SET done = ?, note = COALESCE(?, note) WHERE id = ?", (done, note, r["id"]))
    db.conn.commit()
    _session().undo.append(("deadline_state", r["id"], r["done"], r["note"]))
    db.add_change(r["case_id"], f"{r['title']}: срок отмечен {'выполненным' if done else 'невыполненным'} (через Claude)"
                  + (f" — {note}" if note else ""), "Процессуальный срок")
    return {"deadline_id": r["id"], "done": bool(done)}


def t_export_calendar(db, a):
    from . import calendar_sync as CAL
    from .paths import app_dir
    path = Path(a.get("path") or (app_dir() / "Судебные дела.ics"))
    if path.suffix.lower() != ".ics":          # файл календаря — только с расширением .ics
        path = path.with_suffix(".ics")
    if a.get("path") and not _inside_case_folders(db, path):     # и только в папку дел (или по умолчанию)
        path = app_dir() / path.name
    path.write_bytes(CAL.ics_bytes(db, a.get("name") or "Судебные дела"))
    return {"saved": str(path), "note": "откройте файл двойным щелчком — заседания и сроки добавятся в календарь "
                                       "(Outlook, Календарь Windows); для iPhone удобнее календарь по ссылке-подписке "
                                       "(Настройки программы → «Календарь по ссылке»; ссылку присылает бот по /ics)"}


def t_undo_changes(db, a):
    return {"reverted": _session().revert(db)}


# ---------------------------------------------------------------- описание инструментов
def _s(props, req=()):
    return {"type": "object", "properties": props, "required": list(req)}


S = {"type": "string"}
I = {"type": "integer"}
CASE = {"case_id": dict(I, description="идентификатор дела (из list_cases)"),
        "number": dict(S, description="номер дела или УИД, если case_id неизвестен")}
FILES = {"type": "array", "items": S}

from .consultant_tools import TOOLS as CONSULTANT_TOOLS  # noqa: E402 — общие с коннектором «consultant»

TOOLS = [
    ("list_cases", "Реестр дел: поиск по доверителю, номеру, УИД, суду, сторонам, группе. Возвращает case_id для других "
                   "инструментов.", _s({"query": S, "client": S, "group": S,
                                       "state": dict(S, description="active (без архива, по умолчанию), all или состояние: "
                                                                    "В производстве, Рассмотрено, Архив…"),
                                       "limit": I}), t_list_cases, True),
    ("get_case", "Карточка дела: суд, стороны, судья, состояние, результат, движение (события), процессуальные сроки, "
                 "судебные акты (act_id), цепочка инстанций, папка дела; sums_summary — итоги вкладки «Суммы» "
                 "(подробно — get_sums, изменение — set_sums).", _s(dict(CASE, events=I)), t_get_case, True),
    ("upcoming", "Ближайшие судебные заседания и истекающие процессуальные сроки.", _s({"days": I}), t_upcoming, True),
    ("list_changes", "Журнал изменений по делам за последние дни (новые события, акты, заседания). Сбои проверки, "
                     "их восстановление и ошибки скачивания не выводятся; technical=true — вместе с ними.",
     _s({"days": I, "case_id": I, "limit": I, "technical": {"type": "boolean"}}), t_list_changes, True),
    ("read_act", "Текст сохранённого судебного акта (act_id — из get_case).", _s({"act_id": I}, ["act_id"]), t_read_act, True),
    ("case_files", "Файлы в папке дела.", _s(CASE), t_case_files, True),
    ("read_file", "Текст файла из папки дела (docx, pdf, txt, html, rtf).", _s({"path": S}, ["path"]), t_read_file, True),
    ("check_folders", "Проверка привязки папок дел (действующие дела; all=true — все): status missing — папки нет, "
                      "service — привязана лишь служебная папка программы, а материалы лежат в «Корнях папок дел» "
                      "(OneDrive); suggest — предлагаемая папка с основанием. Привязать — update_case (fields.folder) "
                      "после согласия пользователя.", _s({"all": {"type": "boolean"}}), t_check_folders, True),
    ("sort_inbox", "Разобрать «_ВХОДЯЩИЕ» привязанной папки дела по разделам (00 Документы доверителя … 10 Расходы) "
                   "по правилам программы: переносит уверенно распознанные файлы, дубликаты — в «_Дубликаты (можно "
                   "удалить)», остальное оставляет с предложением; журнал и сценарий отката — в «_ОПИСЬ». dry_run=true — "
                   "только план. Без дела — все привязанные папки. threshold: high | medium | low.",
     _s(dict(CASE, dry_run={"type": "boolean"}, threshold=S)), t_sort_inbox, False),
    ("case_inventory", "Опись привязанной папки дела (_ОПИСЬ\\опись.json): файлы по разделам, вид, дата, краткое "
                       "содержание и ключевые слова; without_summary — сколько файлов ещё без описания. section — отбор "
                       "по разделу («03»).", _s(dict(CASE, section=S, limit=I)), t_case_inventory, False),
    ("set_inventory", "Дополнить опись дела: items — [{file (путь из case_inventory), summary (1–2 предложения: что за "
                      "документ, от кого, что подтверждает), keywords, date (ГГГГ-ММ-ДД), author (суд / доверитель / "
                      "оппонент / третье лицо), kind}]. Описание сохраняется и для перенесённых файлов (по хешу).",
     _s(dict(CASE, items={"type": "array", "items": {"type": "object"}}), ["items"]), t_set_inventory, False),
    ("search_files", "Поиск по материалам дел (полнотекстовый индекс программы: текст файлов, имена и описи) — по делу "
                     "(case_id/number) или по всем привязанным папкам действующих дел. Перед поиском индекс "
                     "обновляется (time_budget, с).", _s(dict(CASE, query=S, limit=I, time_budget=I), ["query"]),
     t_search_files, True),
    ("read_document", "Текст локального файла постранично (offset, max_chars до 100000), без запуска векторного "
                      "поиска/OCR. Для сканов без текстового слоя требуется ручное распознавание. Для анализа дела "
                      "найдите документы (search_files) и читайте их целиком.", _s({"path": S, "offset": I, "max_chars": I}, ["path"]), t_read_document, True),
    ("document_outline", "Приблизительное оглавление документа по текстовым заголовкам без векторного движка: "
                         "части судебного акта, главы, статьи, нумерованные разделы. Для длинных документов сначала "
                         "оглавление, затем read_section нужных разделов. max_level 1-3; номера страниц недоступны.",
     _s({"path": S, "max_level": I}, ["path"]), t_document_outline, True),
    ("read_section", "Текст раздела документа по id из document_outline (вместе с подразделами), постранично "
                     "(offset, max_chars).", _s({"path": S, "section": S, "offset": I, "max_chars": I},
                                                ["path", "section"]), t_read_section, True),
    ("list_gas_appeals", "Обращения, поданные через ГАС «Правосудие» (номер, суд, дело, вид, статус).",
     _s({"query": S, "status": S, "limit": I}), t_list_gas_appeals, True),
    ("list_mos_lk", "Личный кабинет mos-gorsud.ru: поданные документы (kind=docs) или ходатайства об ознакомлении "
                    "(kind=access).", _s({"kind": S, "limit": I}), t_list_mos_lk, True),
    ("find_court", "Поиск суда в справочнике программы по части наименования.", _s({"query": S}, ["query"]), t_find_court, True),
    ("court_contacts", "Адрес, телефоны и телефонный справочник суда (по наименованию суда или по делу; для дела — также "
                       "судья и его аппарат: помощник, секретарь судебного заседания, телефон, кабинет; суды Москвы — "
                       "по порталу mos-gorsud.ru); query — "
                       "отбор: фамилия судьи, канцелярия, экспедиция…", _s(dict(CASE, court=S, query=S)),
     t_court_contacts, True),
    ("list_templates", "Шаблоны задач для документов: обращения о нарушениях при движении дела (невыдача исполнительного "
                       "листа или копии акта, неназначение заседания, ненаправление дела в вышестоящую инстанцию и др.), "
                       "процессуальные документы, анализ.", _s({}), t_list_templates, True),
    ("get_template", "Задание шаблона по названию и общие правила составления документов (адресат, нормы, оформление). "
                     "Используй перед подготовкой обращения или заявления.", _s({"name": S}, ["name"]), t_get_template, True),
    ("brief_status", "Сводка по делу «Анализ дела.md» из папки дела и реестр проанализированных файлов: возвращает "
                     "текст сводки, только новые или изменённые файлы, которые ещё не анализировались, и карточку «Стороны спора» "
                     "(parties) — её дополняй через set_party. Используй перед анализом материалов дела.", _s(CASE), t_brief_status, True),
    ("save_brief", "Сохранить сводку по делу в Markdown («Анализ дела.md» в папке дела) и пополнить реестр "
                   "проанализированных файлов: analyzed — прочитанные файлы, unreadable — сканы без текста, skipped — "
                   "не относящиеся к делу. Сводка содержит всю информацию по делу: стороны, суть, хронологию, "
                   "доказательства, позиции, судебные акты, сроки, ближайшее заседание и план подготовки.",
     _s(dict(CASE, markdown=S, analyzed=FILES, unreadable=FILES, skipped=FILES), ["markdown"]), t_save_brief, False),
    ("link_appeal", "Связать обращение ГАС «Правосудие» (appeal_number) с делом реестра (case_id/number) вручную; "
                    "unlink=true — отвязать и определить дело автоматически.",
     _s(dict(CASE, appeal_number=S, unlink={"type": "boolean"}), ["appeal_number"]), t_link_appeal, False),
    ("case_parties", "Стороны спора: сведения об участниках дела (ФИО/наименование, дата и место рождения, адреса, ИНН, "
                     "СНИЛС, паспорт, ОГРН, телефоны) с перечнем недостающих по ст. 131 ГПК РФ — для искового заявления и "
                     "форм подачи; import_from_site=true — сначала добавить участников из сведений суда.",
     _s(dict(CASE, import_from_site={"type": "boolean"})), t_case_parties, True),
    ("get_sums", "Вкладка «Суммы» карточки дела: строки требований (вид, наименование, сумма на дату расчёта и на "
                 "сегодня, период, основание, формула, прирост, участие в итоге, кто внёс — ИИ или пользователь), итоги, "
                 "посчитанные программой («Итого имущественные требования» — без морального вреда, «Всего», по видам), "
                 "дата расчёта, источник и комментарий.", _s(CASE), t_get_sums, True),
    ("set_sums", "Заполнить вкладку «Суммы» карточки дела — расчёт сумм по делу вносится сюда, а не в примечания. "
                 "rows — строки {row_id?, kind (Вынужденный прогул | Задолженность по зарплате | Компенсация за отпуск | "
                 "Проценты ст. 236 ТК РФ | Моральный вред | Судебные расходы | Госпошлина | Иное), title, amount "
                 "(«638 602,35»), period_from?, period_to?, basis?, formula?, daily_increment? и increment_unit? "
                 "(рабочий день | календарный день | месяц — сумма растёт после даты расчёта), included_in_total? "
                 "(по умолчанию да), status? (заявлено к взысканию | взыскано), paid_on?, note?, delete?}: с row_id — изменить "
                 "(delete=true — удалить), без — добавить; replace=true — заменить все строки, внесённые ИИ, новым "
                 "набором (строки пользователя сохраняются); calc_date — дата расчёта (ДД.ММ.ГГГГ), source — источник "
                 "расчёта, note — комментарий. receipts — полученные деньги (графа «Получено», без разбивки по видам: "
                 "исполнительное производство гасит долг в целом) {receipt_id?, date, amount, way? (исполнительное "
                 "производство (ФССП) | банк по исполнительному листу | добровольно работодателем | иное), document?, "
                 "note?, delete?}. Итоги считает программа. Ответ — состояние вкладки (как get_sums); "
                 "изменение записывается в журнал дела, отмена — undo_changes.",
     _s(dict(CASE, rows={"type": "array", "items": {"type": "object"}}, replace={"type": "boolean"}, calc_date=S,
             source=S, note=S, receipts={"type": "array", "items": {"type": "object"}})), t_set_sums, False),
    ("calc236", "Калькулятор: компенсация по ст. 236 ТК РФ (amount, due — последний день срока выплаты, until — по какую "
                "дату) с разбивкой по ставкам Банка России; либо (date_from, date_to без amount) — рабочие и календарные "
                "дни периода по производственному календарю.",
     _s({"amount": S, "due": S, "until": S, "date_from": S, "date_to": S}), t_calc236, True),
    ("set_party", "Добавить или изменить участника дела: fields — {role, kind (person|ip|org|gov), is_client, last_name, "
                  "first_name, middle_name, org_name, birth_date, birth_place, reg_address, legal_address, stay_address, "
                  "post_address, work_place, inn, snils, passport, passport_issued, ogrnip, ogrn, kpp, phone, email, "
                  "power_of_attorney, note}; party_id — изменить существующего; delete=true — удалить. Вносить только "
                  "сведения из материалов дела или со слов пользователя.",
     _s(dict(CASE, party_id=I, delete={"type": "boolean"}, fields={"type": "object"})), t_set_party, False),
    ("writs", "Исполнительные листы: по делу (case_id/number) — состояние (вступление в силу, запрос, выдача, "
              "направление, задержка) и записи; без дела — дела, где лист задерживается, не запрошен или ожидается.",
     _s(CASE), t_writs, True),
    ("set_writ", "Записать сведения об исполнительном листе: новая запись (case_id/number; kind: main — взыскателю, "
                 "duty — госпошлина в бюджет; closed — лист не требуется или получен вне программы, note — пояснение; requested — дата заявления, request_way, request_ref — номер заявления, "
                 "issued, number_writ — серия и номер листа, recipient, sent, received, note) или изменение (writ_id + "
                 "поля; delete=true — удалить).",
     _s(dict(CASE, writ_id=I, delete={"type": "boolean"}, kind=S, requested=S, request_way=S, request_ref=S, issued=S,
             number_writ=S, recipient=S, sent=S, received=S, note=S)), t_set_writ, False),
    ("hearing_plan", "План подготовки к заседанию: пункты по делу (case_id/number) или по всем делам с заседаниями "
                     "в ближайшие days дней (по умолчанию 7). open_only — только невыполненные.",
     _s(dict(CASE, days=I, open_only={"type": "boolean"})), t_hearing_plan, True),
    ("set_hearing_plan", "Записать в программу план действий к заседанию по делу: items — [{kind, text, due}], kind — "
                         "вид действия (Возражения / пояснения, Доказательства, Ходатайство, Истребование доказательств, "
                         "Допрос свидетеля / стороны, Тактика, Документ, Иное), text — конкретное действие, due — срок "
                         "(ДД.ММ.ГГГГ), если есть. hearing — дата и время заседания (по умолчанию ближайшее заседание "
                         "по делу). Прежние невыполненные пункты ИИ по этому заседанию заменяются (replace=false — "
                         "добавить); выполненные и добавленные пользователем сохраняются.",
     _s(dict(CASE, hearing=S, replace={"type": "boolean"},
             items={"type": "array", "items": _s({"kind": S, "text": S, "due": S}, ["text"])}), ["items"]),
     t_set_hearing_plan, False),
    ("plan_item", "Пункт плана к заседанию: отметить выполненным (done), изменить (text, kind, due, hearing) или "
                  "удалить (delete=true).",
     _s({"item_id": I, "done": {"type": "boolean"}, "delete": {"type": "boolean"}, "text": S, "kind": S, "due": S,
         "hearing": S}, ["item_id"]), t_plan_item, False),
    ("stale_requests", "Зависшие обращения и документы: поданные через ГАС «Правосудие» и личный кабинет mos-gorsud.ru "
                       "без движения дольше обычного срока, обращения без ответа дольше 30 дней (59-ФЗ), с подходящим "
                       "шаблоном жалобы.", _s({"days": I}), t_stale_requests, True),
    ("mark_stale", "Отметка по зависшему обращению: key — из stale_requests; mark — answered (ответ получен), closed "
                   "(закрыто), repeated (подано повторное обращение: напомнить снова через 30 дней), refiled (документ "
                   "подан повторно) или none — снять отметку; note — пояснение. Только по словам пользователя.",
     _s({"key": S, "mark": S, "note": S}, ["key", "mark"]), t_mark_stale, False),
    ("archive_candidates", "Дела, которые можно перевести в архив: рассмотрены, акт вступил в силу больше 30 дней назад, "
                           "заседаний и открытых сроков нет, вопрос с исполнительным листом закрыт, вышестоящая инстанция "
                           "не рассматривает. Такие дела проверяются на сайтах судов раз в сутки.",
     _s({}), t_archive_candidates, True),
    ("client_variants", "Разные написания одного доверителя в реестре (например, «Данченко А.В.» и «Данченко Александр "
                        "Васильевич») — для приведения к одному виду через update_case после согласия пользователя.",
     _s({}), t_client_variants, True),
    ("save_document", "Сохранить подготовленный документ в папку дела: format=docx (оформление по ГОСТ Р 7.0.97; строки "
                      "«# …» — заголовки по центру, строки «> …» — шапка справа), txt или md; либо файл в base64.",
     _s(dict(CASE, filename=S, text=S, title=S, format=S, base64=S, overwrite={"type": "boolean"}), ["filename"]),
     t_save_document, False),
    ("add_note", "Добавить примечание к делу (с датой).", _s(dict(CASE, text=S), ["text"]), t_add_note, False),
    ("add_deadline", "Добавить процессуальный срок к делу (due_date — последний день срока).",
     _s(dict(CASE, title=S, due_date=S, base_date=S, basis=S, note=S), ["title", "due_date"]), t_add_deadline, False),
    ("add_case", "Добавить дело в реестр по ссылке на карточку дела на сайте суда (sudrf.ru, mos-gorsud.ru).",
     _s({"url": S, "client": S, "status": S}, ["url"]), t_add_case, False),
    ("update_case", "Изменить поля карточки дела: fields — объект {поле: значение}; поля: client (доверитель), opponent "
                    "(ответчик), status, state (В производстве, Приостановлено, Рассмотрено, Обжалуется, Завершено, Архив), "
                    "instance, category, parties, notes, folder, next_hearing (ДД.ММ.ГГГГ ЧЧ:ММ), url, uid, number, judge, "
                    "monitored. Изменение записывается в журнал дела; отмена — undo_changes.",
     {"type": "object", "properties": dict(CASE, fields={"type": "object"}), "required": ["fields"]}, t_update_case, False),
    ("set_case_groups", "Добавить дело в группы дел или убрать из групп (группа создаётся при необходимости); "
                        "whole_chain — вместе с делами других инстанций.",
     _s(dict(CASE, add=FILES, remove=FILES, whole_chain={"type": "boolean"})), t_set_case_groups, False),
    ("link_cases", "Связать дела в одну цепочку (одно дело в разных инстанциях).",
     _s({"case_ids": {"type": "array", "items": I}}, ["case_ids"]), t_link_cases, False),
    ("delete_case", "Удалить дело из реестра (дубль, ошибочно добавленное дело). Только после явного согласия "
                    "пользователя, с confirm=true. Файлы в папке дела сохраняются; отмена — undo_changes.",
     _s(dict(CASE, confirm={"type": "boolean"}, reason=S), ["confirm"]), t_delete_case, False),
    ("set_deadline_done", "Отметить процессуальный срок выполненным или невыполненным (deadline_id — из get_case), "
                          "с пояснением.", _s({"deadline_id": I, "done": {"type": "boolean"}, "note": S}, ["deadline_id"]),
     t_set_deadline_done, False),
    ("export_calendar", "Выгрузить заседания и сроки в файл календаря .ics (без синхронизации).",
     _s({"path": S, "name": S}), t_export_calendar, False),
    ("undo_changes", "Отменить все изменения карточек, групп, связей и сроков, внесённые через Claude с момента запуска "
                     "Claude Desktop.", _s({}), t_undo_changes, False),
    *CONSULTANT_TOOLS,
    ("program_overview", "Сводка состояния программы (дела без доверителя или ссылки, сбои проверки, просроченные сроки, "
                         "настройки) и описание возможностей программы — для рекомендаций по работе с ней.",
     _s({}), t_program_overview, True),
    ("app_status", "Состояние самой программы на компьютере: запущена ли, версия и сборка, процессы CourtMonitor.exe, "
                   "ход обновления (update_state), последний выпуск на GitHub и есть ли обновление; версия сервера "
                   "инструментов (он запущен Claude Desktop и обновляется после перезапуска Claude Desktop).",
     _s({"check_latest": {"type": "boolean", "description": "false — не обращаться к GitHub"}}), t_app_status, True),
    ("claude_desktop_check", "Подключение коннекторов программы в Claude Desktop (court-monitor, consultant, "
                             "consultant-flash): файлы настроек claude_desktop_config.json, какие записи в них есть и "
                             "совпадают ли команды; repair=true - дописать недостающие (потом перезапуск Claude Desktop).",
     _s({"repair": {"type": "boolean"}}), t_claude_desktop_check, False),
    ("app_update", "Проверить выпуски на GitHub и установить новую версию программы (проверка сборки GitHub Actions и "
                   "контрольной суммы, установка, перезапуск — как автоматическое обновление). Ход — app_status.",
     _s({}), t_app_update, False),
    ("app_restart", "Перезапустить программу.", _s({}), t_app_restart, False),
    ("app_start", "Запустить программу, если она не запущена.", _s({}), t_app_start, False),
    ("app_show", "Показать окно программы на экране.", _s({}), t_app_show, False),
    ("prepare_gas_appeal", "Заполнить форму обращения гражданина (59-ФЗ) в суд на сайте ГАС «Правосудие» в окне браузера "
                           "программы: суд, тема, текст, файлы. Не отправляет — отправляет пользователь.",
     _s(dict(CASE, court=S, region=S, subject=S, text=S, files=FILES,
             response=dict(S, description="email (по умолчанию) или post")), ["subject", "text"]),
     t_prepare_gas_appeal, False),
    ("prepare_mos_access", "mos-gorsud.ru: заполнить ходатайство об ознакомлении с материалами дела (файл ходатайства, "
                           "документы о полномочиях). Вход в личный кабинет должен быть выполнен. Не отправляет.",
     _s(dict(CASE, court=S, process=S, number_on_site=S, status=S, title=S, file=S, authority=FILES)),
     t_prepare_mos_access, False),
    ("prepare_mos_document", "mos-gorsud.ru: заполнить форму «Подать документ». step=1 — суд, производство, представитель, "
                             "доверенность, ФИО заявителя; step=2 (после «Продолжить» на сайте) — тип документа, файл, "
                             "приложения, квитанция. Не отправляет.",
     _s(dict(CASE, step=I, court=S, process=S, representative={"type": "boolean"}, authority=FILES, diploma=S,
             applicant_type=S, last_name=S, first_name=S, middle_name=S, doc_type=S, main=S, attachments=FILES,
             receipt=S, free={"type": "boolean"})), t_prepare_mos_document, False),
]

# New opt-in commercial page tools: old personal and legacy tool behavior stays.
from . import mcp_read_pages as Pages
_PAGE_CURSOR = {"type":"string","description":"Непрозрачный курсор из предыдущей страницы"}
_PAGE_LIMIT = {"type":"integer","minimum":1,"maximum":Pages.MAX_PAGE}
_PAGE_CASE = {"type":"integer","minimum":1}
def _page_schema(properties, required=()):
    return {**_s(properties,required),"additionalProperties":False}
_PAGED_TOOLS = [
    ("list_cases_page","Весь разрешённый реестр, включая архив. Читайте next_cursor до null.",
     _page_schema({"cursor":_PAGE_CURSOR,"limit":_PAGE_LIMIT}),Pages.t_list_cases_page,True),
    ("case_records_page","История выбранного дела по виду записей, без приватных реквизитов и технических журналов. "
     "Повторяйте запрос с next_cursor до null; ID из list_cases_page.",
     _page_schema({"case_id":_PAGE_CASE,"kind":{"type":"string","enum":list(Pages.RECORD_KINDS)},
                   "cursor":_PAGE_CURSOR,"limit":_PAGE_LIMIT},("case_id","kind")),Pages.t_case_records_page,True),
    ("case_documents_page","Разрешённые локальные документы выбранного дела. Возвращает временные document_id без путей. "
     "Продолжайте пока next_cursor не null; status=incomplete означает неполный обход.",
     _page_schema({"case_id":_PAGE_CASE,"cursor":_PAGE_CURSOR,"limit":_PAGE_LIMIT},("case_id",)),Pages.t_case_documents_page,True),
    ("read_case_document_page","Текст выбранного документа по временному document_id из case_documents_page. "
     "Для следующей части передайте next_offset; после изменения файла заново получите перечень.",
     _page_schema({"case_id":_PAGE_CASE,"document_id":{"type":"string"},"offset":{"type":"integer","minimum":0},
                   "max_chars":{"type":"integer","minimum":1,"maximum":Pages.MAX_TEXT_CHARS}},
                  ("case_id","document_id")),Pages.t_read_case_document_page,True),
    ("read_case_document_bytes_page","Байты одного выбранного документа по временному document_id, включая PDF. "
     "Только по явному запросу на этот документ; не выгружайте документы автоматически. "
     "Возвращает ограниченные Base64-блоки без разбора файла; клиенту нужна поддержка сборки. "
     "Продолжайте next_offset до null, при изменении файла начните заново.",
     _page_schema({"case_id":_PAGE_CASE,"document_id":{"type":"string"},
                   "offset":{"type":"integer","minimum":0,"maximum":40*1024*1024},
                   "max_bytes":{"type":"integer","minimum":1,"maximum":Pages.MAX_BINARY_CHUNK}},
                  ("case_id","document_id")),Pages.t_read_case_document_bytes_page,True),
]
_PAGED_NAMES = frozenset(t[0] for t in _PAGED_TOOLS)
TOOLS += _PAGED_TOOLS
HANDLERS = {name: fn for name, _d, _s2, fn, _ro in TOOLS}


def _visible_tools(tools):
    from . import license as LIC
    if not LIC.COMMERCIAL_BUILD:
        return [t for t in tools if t[0] not in _PAGED_NAMES]
    from .mcp_policy import CATALOG
    return [t for t in tools if t[0] in CATALOG]


def _tool_entry(tool):
    name,desc,schema,_fn,ro=tool
    if _commercial():
        schema={**schema,"properties":dict(schema.get("properties",{}))}
        if name in ("case_parties","list_changes"):
            field="import_from_site" if name=="case_parties" else "technical"
            schema["properties"].pop(field,None)
            if name=="case_parties":
                schema["properties"].update(after_party_id=I,limit=I)
                schema["anyOf"]=[{"required":["case_id"]},{"required":["number"]}]
                desc="Участники выбранного дела: имя, роль, тип, проверка заполненности. Без паспорта, адресов, идентификаторов и контактов."
            else:
                desc="Журнал дат и видов изменений по делам, без приватных текстов и технических записей."
        if name in ("read_file","read_document","document_outline","read_section"):
            schema["properties"].update(CASE)
            schema["anyOf"]=[{"required":["case_id"]},{"required":["number"]}]
            desc+=" В коммерческой версии обязательно укажите case_id или number выбранного дела."
        if name=="read_act":
            schema["properties"].update(CASE)
            desc+=" Акт должен быть связан с делом и находиться в разрешённой папке этого дела."
        if name=="get_case":
            desc+=" Закрытые реквизиты, свободные примечания, внутренние пути и технические данные не выводятся."
        if name=="case_files":
            schema["anyOf"]=[{"required":["case_id"]},{"required":["number"]}]
            desc+=" Только реальные папки выбранного дела. Для чтения передайте case_id и полученный путь."
    return {"name":name,"description":desc,"inputSchema":schema,
             "annotations":{"readOnlyHint":ro,"destructiveHint":False,"openWorldHint":not ro}}


def tools_list():
    return [_tool_entry(tool) for tool in _visible_tools(TOOLS)]


# ---------------------------------------------------------------- протокол
class Server:
    """Описание сервера инструментов: имя, заголовок, пояснение для Claude и набор инструментов."""

    def __init__(self, name, title, instructions, tools):
        self.name, self.title, self.instructions, self.tools = name, title, instructions, tools
        self.handlers = {n: fn for n, _d, _s2, fn, _ro in tools}

    def tools_list(self):
        return [_tool_entry(t) for t in _visible_tools(self.tools)]


COURT = Server(SERVER_NAME, "Мониторинг судебных дел", INSTRUCTIONS, TOOLS)


def _commercial():
    from . import license as LIC
    return LIC.COMMERCIAL_BUILD


def _denied(mid,message):
    return {"jsonrpc":"2.0","id":mid,"result":{"content":[{"type":"text","text":message}],"isError":True}}


def handle(msg, db_factory=_db, srv=None):
    """Обработка одного сообщения JSON-RPC; возвращает ответ или None (для уведомлений)."""
    srv = srv or COURT
    if not isinstance(msg,dict):
        return {"jsonrpc":"2.0","id":None,"error":{"code":-32600,"message":"Некорректный запрос."}}
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:
        return None                      # уведомления (notifications/initialized и др.) ответа не требуют
    try:
        if method == "initialize":
            from . import __version__
            requested = params.get("protocolVersion")
            negotiated = requested if isinstance(requested, str) and requested in SUPPORTED_PROTOCOLS else PROTOCOL
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": negotiated,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": srv.name, "title": srv.title, "version": __version__},
                "instructions": ("Коммерческий MCP: только разрешённое пользователем чтение. "
                                 "Изменения, произвольные API-вызовы и заполнение форм недоступны. "
                                 "Для полного чтения используйте list_cases_page и case_records_page; "
                                 "для материалов при отдельном разрешении — case_documents_page и read_case_document_page. Для выбранного PDF при явном запросе — read_case_document_bytes_page. "
                                 "Следуйте next_cursor/next_offset, учитывайте status."
                                 if _commercial() else srv.instructions)}}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": mid, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"tools": srv.tools_list()}}
        if method in ("resources/list", "prompts/list"):
            return {"jsonrpc": "2.0", "id": mid, "result": {method.split("/")[0]: []}}
        if method == "tools/call":
            name = params.get("name")
            fn = srv.handlers.get(name) if isinstance(name,str) else None
            if fn is None or (name in _PAGED_NAMES and not _commercial()):
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message":
                        "неизвестный инструмент" if _commercial() else f"неизвестный инструмент {name}"}}
            try:
                db = db_factory()
                # Общий вход для всех трёх MCP-коннекторов. Наличие процесса,
                # ранее открытого окна или tools/list не даёт права вызвать инструмент.
                from . import license as LIC
                if LIC.COMMERCIAL_BUILD or hasattr(db, "get_setting"):
                    try:
                        allowed = LIC.background_allowed(db)
                    except Exception:
                        allowed = False
                    if not allowed:
                        return {"jsonrpc": "2.0", "id": mid, "result": {
                            "content": [{"type": "text", "text": "Доступ заблокирован: проверьте лицензию CourtMonitor."}],
                            "isError": True}}
                try:
                    with LIC.paid_operation(db):
                        args=params.get("arguments",{})
                        if LIC.COMMERCIAL_BUILD:
                            from . import mcp_policy as policy
                            if not policy.allowed(db,name,args):
                                return _denied(mid,"Доступ MCP не разрешён. Разрешите нужный режим чтения в настройках CourtMonitor.")
                            guarded_case_read = name in (policy.METADATA | policy.DOCUMENTS)
                            generation = policy.grant_generation(db) if guarded_case_read else None
                            if guarded_case_read and not generation:
                                return _denied(mid,"Доступ MCP не разрешён. Проверьте разрешение чтения.")
                            with policy.readonly(db):
                                result=fn(db,args)
                                if guarded_case_read and (not policy.allowed(db,name,args) or not LIC.background_allowed(db)
                                        or policy.grant_generation(db) != generation):
                                    return _denied(mid,"Доступ MCP не разрешён. Проверьте лицензию и разрешение чтения.")
                        else:
                            result = fn(db, args or {})
                except LIC.LicenseDenied:
                    return {"jsonrpc": "2.0", "id": mid, "result": {
                        "content": [{"type": "text", "text": "Доступ заблокирован: проверьте лицензию CourtMonitor."}],
                        "isError": True}}
                text = json.dumps(result, ensure_ascii=False, indent=1, default=str)
                return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}],
                                                               "isError": False}}
            except Pages._ExtractionUnavailable as ex:
                return _denied(mid,"Безопасное извлечение текста недоступно для этого формата или размера. "
                                   "Для выбранного документа используйте case_documents_page и read_case_document_bytes_page.")
            except Exception as ex:  # noqa — ошибка инструмента сообщается модели, сервер продолжает работу
                if _commercial():
                    _log("MCP: ошибка разрешённого инструмента.")
                    return _denied(mid,"Не удалось выполнить запрос MCP. Проверьте состояние программы.")
                _log(f"{name}: {traceback.format_exc()}")
                return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": f"Ошибка: {ex}"}],
                                                               "isError": True}}
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"метод {method} не поддерживается"}}
    except Exception as ex:  # noqa
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603,
                "message":"Некорректный запрос MCP." if _commercial() else str(ex)}}


# Журнал сервера: у каждого коннектора свой файл (их одновременно запускает Claude Desktop), файл не держится
# открытым - открывается на время одной записи, поэтому его можно переименовать при ротации и на Windows. Больше
# _LOG_LIMIT - переименование в *.1 (хранится одна прежняя копия). В окне программы (вызовы инструментов из
# web.py) журнал прежний - mcp.log, поэтому mcp.log пишут два процесса: окно и сервер --mcp. Ротация безопасна
# при нескольких писателях: переименование выполняет только тот, кто создал файл-замок <журнал>.lock
# (O_CREAT|O_EXCL, атомарно на всех системах), и только если под замком размер всё ещё больше предела - второй
# процесс, видевший большой файл, после первого уже не перезапишет свежий *.1. Сбой переименования (на Windows
# файл в эту секунду открыт другим писателем, OneDrive, антивирус) записей не теряет: строка дописывается в
# прежний файл, ротация - при следующей записи. Теряется только то, что теряется по замыслу: при очередной ротации
# прежняя копия *.1 (уже ротированный хвост) заменяется новой. Замок старше _LOG_LOCK_STALE секунд (процесс
# завершился между созданием и удалением замка) считается брошенным и снимается.
_LOG_FILES = {SERVER_NAME: "mcp.log", "consultant": "mcp-consultant.log", "consultant-flash": "mcp-flash.log"}
_LOG_LIMIT = 2 * 1024 * 1024
_LOG_LOCK_STALE = 60
_log_state = {"name": "mcp.log"}
_log_lock = threading.Lock()


def _log_file_name(server_name):
    return _LOG_FILES.get(server_name) or f"mcp-{re.sub(r'[^A-Za-z0-9_-]', '_', server_name)}.log"


def _log_rotate(path):
    """Ротация журнала под межпроцессным файлом-замком; любой сбой - ротация в следующий раз."""
    lock = path.with_name(path.name + ".lock")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            import time as _t
            if _t.time() - lock.stat().st_mtime > _LOG_LOCK_STALE:
                lock.unlink()                  # брошенный замок; ротация - при следующей записи
        except OSError:
            pass
        return
    except OSError:
        return
    try:
        os.close(fd)
        if path.stat().st_size > _LOG_LIMIT:   # повторная проверка под замком: другой процесс мог уже ротировать
            os.replace(path, path.with_name(path.name + ".1"))
    except OSError:
        pass
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


# Дозапись одним вызовом ядра (OPT-W2A-02). Режим "a" CRT на Windows - это seek в конец и отдельный write: два
# процесса (окно и сервер --mcp) затирали записи друг друга. Файл открывается с правом только FILE_APPEND_DATA:
# ядро само ставит каждую запись в конец атомарно; запись целиком - один WriteFile. Совместный доступ
# FILE_SHARE_READ|WRITE|DELETE: открытый на время записи журнал не мешает ротации в другом процессе (переименование
# открытого файла разрешено). На POSIX - os.open(O_APPEND) и один os.write. Перевод строки - родной для системы,
# как прежде в текстовом режиме.
if os.name == "nt":
    import ctypes
    from ctypes import wintypes as _wt

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateFileW.argtypes = [_wt.LPCWSTR, _wt.DWORD, _wt.DWORD, ctypes.c_void_p, _wt.DWORD, _wt.DWORD,
                                 _wt.HANDLE]
    _k32.CreateFileW.restype = _wt.HANDLE
    _k32.WriteFile.argtypes = [_wt.HANDLE, ctypes.c_char_p, _wt.DWORD, ctypes.POINTER(_wt.DWORD), ctypes.c_void_p]
    _k32.WriteFile.restype = _wt.BOOL
    _k32.CloseHandle.argtypes = [_wt.HANDLE]
    _k32.CloseHandle.restype = _wt.BOOL
    _FILE_APPEND_DATA, _SHARE_ALL, _OPEN_ALWAYS, _ATTR_NORMAL = 0x0004, 0x0007, 4, 0x0080
    _INVALID_HANDLE = _wt.HANDLE(-1).value

    def _append_bytes(path, data):
        h = _k32.CreateFileW(str(path), _FILE_APPEND_DATA, _SHARE_ALL, None, _OPEN_ALWAYS, _ATTR_NORMAL, None)
        if h is None or h == _INVALID_HANDLE:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            done = _wt.DWORD(0)
            while data:                        # для файла на диске WriteFile пишет всё сразу; цикл - на крайний случай
                if not _k32.WriteFile(h, data, len(data), ctypes.byref(done), None):
                    raise ctypes.WinError(ctypes.get_last_error())
                if not done.value:
                    raise OSError("WriteFile: записано 0 байт")
                data = data[done.value:]
        finally:
            _k32.CloseHandle(h)
else:
    def _append_bytes(path, data):
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            while data:                        # обычный файл: один os.write пишет всё
                n = os.write(fd, data)
                if n <= 0:
                    raise OSError("os.write: записано 0 байт")
                data = data[n:]
        finally:
            os.close(fd)


def _write_log_record(text):
    """Дописать разрешённый текст; сбой журнала не прерывает работу сервера."""
    try:
        from .paths import app_dir
        with _log_lock:
            path = app_dir() / _log_state["name"]
            try:
                big = path.stat().st_size > _LOG_LIMIT
            except OSError:                    # файла ещё нет
                big = False
            if big:
                _log_rotate(path)
            _append_bytes(path, text.replace("\n", os.linesep).encode("utf-8", "replace"))
    except Exception:  # noqa
        pass


def _log_append(text):
    from . import log_safety
    # Raw stdout/stderr can contain arbitrary program secrets.
    if not log_safety.commercial():
        _write_log_record(text)


def _log(text):
    from . import log_safety
    if log_safety.commercial():
        _write_log_record(f"{datetime.now():%Y-%m-%d %H:%M:%S} {log_safety.mcp_label(text)}\n")
    else:
        _log_append(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")


class _LogBuffer(io.RawIOBase):
    """sys.stdout.buffer для _LogStream: байты декодируются (UTF-8, частичные последовательности ждут продолжения)
    и уходят в тот же журнал."""

    def __init__(self, stream):
        super().__init__()
        import codecs
        self._stream = stream
        self._dec = codecs.getincrementaldecoder("utf-8")("replace")

    def writable(self):
        return True

    def isatty(self):
        return False

    def fileno(self):
        raise io.UnsupportedOperation("журнал сервера MCP не имеет файлового дескриптора")

    def write(self, b):
        data = bytes(b)
        self._stream.write(self._dec.decode(data))
        return len(data)

    def flush(self):
        self._stream.flush()


class _LogStream(io.TextIOBase):
    """Замена sys.stdout и sys.stderr сервера: всё напечатанное модулями уходит в журнал построчно, а не в канал
    протокола MCP.

    Файлового дескриптора нет (fileno() - io.UnsupportedOperation, как у io.StringIO): код, которому нужен
    настоящий дескриптор (faulthandler.enable() без file=, subprocess с stdout=sys.stdout), должен передавать свой
    файл или DEVNULL. Байтовая запись - через .buffer."""

    def __init__(self):
        super().__init__()
        self._buf = ""
        self._lock = threading.Lock()
        self._buffer = _LogBuffer(self)

    @property
    def encoding(self):
        return "utf-8"

    @property
    def errors(self):
        return "replace"

    @property
    def line_buffering(self):
        return True

    @property
    def buffer(self):
        return self._buffer

    def writable(self):
        return True

    def readable(self):
        return False

    def seekable(self):
        return False

    def isatty(self):
        return False

    def fileno(self):
        raise io.UnsupportedOperation("журнал сервера MCP не имеет файлового дескриптора")

    def write(self, s):
        if not isinstance(s, str):
            raise TypeError(f"write() argument must be str, not {type(s).__name__}")
        with self._lock:
            self._buf += s
            if "\n" not in self._buf:
                return len(s)
            out, _, self._buf = self._buf.rpartition("\n")
        _log_append(out + "\n")
        return len(s)

    def flush(self):
        """Неполная строка дописывается с переводом строки: следующая запись не приклеится к ней в журнале."""
        with self._lock:
            out, self._buf = self._buf, ""
        if out:
            _log_append(out + "\n")


def _streams():
    """Каналы ввода-вывода. Программа собрана как оконное приложение Windows: стандартные потоки Python там
    не созданы, поэтому каналы, переданные Claude Desktop, открываются по описателям Windows."""
    if sys.platform == "win32":
        try:
            import ctypes
            import msvcrt
            k = ctypes.windll.kernel32
            k.GetStdHandle.restype = ctypes.c_void_p
            hin, hout = k.GetStdHandle(-10), k.GetStdHandle(-11)
            if hin not in (None, 0, ctypes.c_void_p(-1).value) and hout not in (None, 0, ctypes.c_void_p(-1).value):
                fin = os.fdopen(msvcrt.open_osfhandle(hin, os.O_RDONLY | os.O_BINARY), "rb")
                fout = os.fdopen(msvcrt.open_osfhandle(hout, os.O_BINARY), "wb", buffering=0)
                return fin, fout
        except Exception as ex:  # noqa
            _log(f"описатели Windows: {ex}")
    return sys.stdin.buffer, sys.stdout.buffer


def serve(fin, fout, db_factory=_db, parallel=False, srv=None):
    """Чтение запросов и запись ответов. parallel — запросы tools/call выполняются одновременно (Claude Desktop может
    прислать несколько вызовов сразу; заполнение формы на сайте не должно задерживать чтение реестра)."""
    import threading
    import time
    lock = threading.Lock()
    pool = None
    if parallel:
        from concurrent.futures import ThreadPoolExecutor
        pool = ThreadPoolExecutor(max_workers=4)

    def write(out):
        if out is None:
            return
        with lock:
            fout.write((json.dumps(out, ensure_ascii=False) + "\n").encode("utf-8"))
            fout.flush()

    def work(msg):
        t0 = time.time()
        out = handle(msg, db_factory, srv)
        if msg.get("method") == "tools/call":
            label=(msg.get('params') or {}).get('name')
            if _commercial():
                from .mcp_policy import CATALOG
                label=label if isinstance(label,str) and label in CATALOG else "unknown"
            _log(f"{label}: {time.time() - t0:.1f} с"
                 + (" (ошибка)" if out and (out.get("error") or (out.get("result") or {}).get("isError")) else ""))
        write(out)

    for raw in iter(fin.readline, b""):
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line.decode("utf-8"))
        except ValueError:
            write({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "неверный JSON"}})
            continue
        if isinstance(msg, list):
            outs = [x for x in (handle(m, db_factory, srv) for m in msg) if x is not None]
            write(outs or None)
        elif pool is not None and msg.get("method") == "tools/call":
            pool.submit(work, msg)
        else:
            work(msg)
    if pool is not None:
        pool.shutdown(wait=True)


def main(srv=None):
    srv = srv or COURT
    _log_state["name"] = _log_file_name(srv.name)
    fin, fout = _streams()
    # всё, что модули программы могут напечатать (в том числе при загрузке ниже), уходит в журнал этого сервера,
    # а не в канал протокола
    sys.stdout = sys.stderr = _LogStream()
    mode = ""
    try:                                     # весь код — сразу, пока файл программы не подменён обновлением
        from . import preload as PL
        # без принудительной загрузки (контракт W3-A2, раздел 6: запуск через запускатель и настройка «no-preload»)
        # модули загружаются по мере вызова инструментов; import courtmon.mcp_server сам по себе лёгкий (OPT-W4C-01)
        if getattr(PL, "required", lambda: True)():
            PL.preload(include_ui=False)
        else:
            mode = " (без предзагрузки кода)"
    except Exception:  # noqa
        pass
    _log(f"сервер {srv.name} запущен{mode}")
    import threading
    local = threading.local()

    def factory():                        # своё подключение к базе в каждом потоке
        if getattr(local, "db", None) is None:
            local.db = _db()
        return local.db
    try:
        serve(fin, fout, factory, parallel=True, srv=srv)
    except Exception:  # noqa
        _log(traceback.format_exc())
        return 1
    _log(f"сервер {srv.name} остановлен")
    return 0
