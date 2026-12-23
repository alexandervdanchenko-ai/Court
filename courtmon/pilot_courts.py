"""Local-pilot judicial boundaries. Production builds are unchanged.

Only a local, manually supplied two-card configuration admits public court GETs.
No real judicial account credentials, browser session, submission or filing.
"""
from dataclasses import dataclass
import json
from pathlib import Path
import re
import stat
import time
from urllib.parse import urljoin,urlsplit
import uuid

HOSTS=frozenset(("mos-gorsud.ru","www.mos-gorsud.ru"))
DETAIL=re.compile(r"/mgs/services/cases/appeal-civil/details/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")
DOC=re.compile(r"/mgs/cases/docs/content/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")
NUMBER=re.compile(r"33-\d{1,8}/20\d{2}")
CONFIG="pilot-public-cases.json"
NOTICE="ПИЛОТ · личные кабинеты и подача документов отключены. Ничего в суд не передано."
MAX_HTML=2*1024*1024
MAX_PDF=20*1024*1024


class PilotError(RuntimeError):
    pass


def enabled():
    from . import build_config
    return bool(getattr(build_config,"LOCAL_PILOT_BUILD",False))


@dataclass(frozen=True)
class Selected:
    number:str
    url:str


def _url(value, pattern=DETAIL):
    if not isinstance(value,str) or any(ord(v)<33 for v in value) or "\\" in value:
        raise PilotError("Нужна точная публичная ссылка на карточку пилота.")
    try:
        p=urlsplit(value);m=pattern.fullmatch(p.path)
        if p.scheme!="https" or p.netloc not in HOSTS or not m or p.query or p.fragment:
            raise ValueError()
        if str(uuid.UUID(m.group(1)))!=m.group(1):raise ValueError()
    except (ValueError,TypeError):
        raise PilotError("Адрес не входит в допустимый публичный раздел Мосгорсуда.") from None
    return "https://www.mos-gorsud.ru"+p.path


def parse_config(value):
    # The array is the default no-download form. Explicit user opt-in may
    # select the object form; never infer permission from a normal check.
    download=False
    if isinstance(value,dict) and set(value)=={"cases","download_public_acts"}:
        if type(value["download_public_acts"]) is not bool:raise PilotError("Некорректное разрешение на акты.")
        download=value["download_public_acts"];value=value["cases"]
    if not isinstance(value,list) or len(value)!=2:raise PilotError("Пилот допускает ровно две карточки.")
    rows=[]
    for item in value:
        if not isinstance(item,dict) or set(item)!={"number","url"} or not isinstance(item["number"],str) or not NUMBER.fullmatch(item["number"]):
            raise PilotError("Укажите собственный номер апелляционного дела и точную ссылку.")
        rows.append(Selected(item["number"],_url(item["url"])))
    if len({r.number for r in rows})!=2 or len({r.url for r in rows})!=2:
        raise PilotError("Нужны два разных дела.")
    return tuple(rows),download


def configuration():
    if not enabled():return (),False
    from .paths import app_dir
    p=app_dir()/CONFIG
    try:
        info=p.lstat()
    except FileNotFoundError:
        return (),False
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>8192
            or getattr(info,"st_file_attributes",0)&0x400):
        raise PilotError("Файл списка пилота небезопасен.")
    try:
        with p.open("rb") as f:
            raw=f.read(8193)
        if len(raw)>8192:raise ValueError()
        return parse_config(json.loads(raw.decode("utf-8-sig")))
    except (OSError,ValueError,UnicodeError) as exc:
        raise PilotError("Некорректный локальный список двух дел пилота.") from None


def local_folder(path):
    """No pilot case/document path can point outside its own cases root."""
    if not enabled() or path in (None,""):return path
    from .paths import app_dir
    root=app_dir().resolve()
    base=root/"Дела"
    p=Path(path)
    try:
        if base.resolve()!=base:
            raise ValueError()
        try:
            st=base.lstat()
            if stat.S_ISLNK(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400:
                raise ValueError()
        except FileNotFoundError:
            pass
        resolved=p.resolve()
        if not p.is_absolute() or resolved==base or not resolved.is_relative_to(base):
            raise ValueError()
        # A symlink/junction within the root is also rejected, including a
        # directory not yet created whose existing ancestor is an alias.
        for cur in (p,*p.parents):
            if cur==base.parent:break
            try:info=cur.lstat()
            except FileNotFoundError:continue
            if stat.S_ISLNK(info.st_mode) or getattr(info,"st_file_attributes",0)&0x400:
                raise ValueError()
        return str(resolved)
    except (OSError,ValueError,RuntimeError):
        raise PilotError("В пилоте папки дел должны находиться внутри отдельного каталога «Дела».") from None


def local_file(path):
    if not enabled() or path in (None,""):return path
    from .paths import app_dir
    root=app_dir().resolve()
    p=Path(path)
    try:
        resolved=p.resolve(strict=True)
        if not p.is_absolute() or not resolved.is_relative_to(root):raise ValueError()
        info=p.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise ValueError()
        for cur in (p,*p.parents):
            if cur==root.parent:break
            st=cur.lstat()
            if stat.S_ISLNK(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400:raise ValueError()
        return str(resolved)
    except (OSError,ValueError,RuntimeError):
        raise PilotError("Выберите отдельный учебный файл внутри локального каталога пилота.") from None


def seed_selected(db):
    rows,_=configuration()
    if not rows:return 0
    courts=[c for c in db.courts() if c["name"]=="Московский городской суд"]
    if len(courts)!=1:raise PilotError("Справочник Московского городского суда неоднозначен.")
    n=0
    for row in rows:
        found=[]
        for c in db.cases():
            try: same_url=_url(c["url"])==row.url
            except PilotError:same_url=False
            same_number=c["number"]==row.number and c["court_id"]==courts[0]["id"]
            if same_url or same_number:
                if not (same_url and same_number):raise PilotError("Номер и ссылка уже сохранённого дела пилота конфликтуют.")
                found.append(c)
        if len(found)>1:raise PilotError("Дубликат выбранной карточки пилота.")
        if found:continue
        db.save_case({"category":"Гражданское дело (ГПК РФ)","court_id":courts[0]["id"],
            "number":row.number,"url":row.url,"instance":"Апелляция","monitored":0,
            "notes":"Локальный пилот: проверка выбранной публичной карточки."})
        n+=1
    return n


def selected(url, number=""):
    canonical=_url(url)
    rows,_=configuration()
    matches=[r for r in rows if r.url==canonical and (not number or r.number==number)]
    if len(matches)!=1:
        raise PilotError("Проверка разрешена только для двух выбранных карточек Мосгорсуда из локального списка.")
    return matches[0]


def allowed_ids(db, ids):
    rows,_=configuration()
    keys={(r.number,r.url) for r in rows}
    local={}
    for c in db.cases():
        try:
            k=(c["number"],_url(c["url"]))
        except PilotError:
            continue
        if k in keys:local.setdefault(k,[]).append(c["id"])
    admitted={v[0] for v in local.values() if len(v)==1}
    unique=list(dict.fromkeys(ids))
    out=[cid for cid in unique if cid in admitted]
    return out,len(unique)-len(out)


def _fetch(url, *, pattern=DETAIL, limit=MAX_HTML, mime=("text/html","application/xhtml+xml"), transport=None):
    """Direct bounded request. Never uses browser, credentials, proxy or external redirect."""
    import requests
    canonical=_url(url,pattern)
    target=canonical
    deadline=time.monotonic()+25
    s=transport if transport is not None else requests.Session()
    try:
        s.trust_env=False
        for hop in range(2):
            s.cookies.clear()
            with s.get(target,timeout=(5,10),allow_redirects=False,stream=True,verify=True,
                       headers={"User-Agent":"CourtMonitor public case monitor",
                                "Accept":",".join(mime),"Accept-Language":"ru-RU,ru;q=0.9"}) as response:
                if _url(response.url,pattern)!=canonical or response.url!=target:
                    raise PilotError("Ответ относится к другой карточке или ссылке.")
                if response.status_code in (301,302,307,308) and hop==0:
                    nxt=urljoin(target,response.headers.get("Location",""))
                    if _url(nxt,pattern)!=canonical or urlsplit(nxt).netloc==urlsplit(target).netloc:
                        raise PilotError("Перенаправление за пределы выбранной ссылки запрещено.")
                    target=nxt
                    continue
                if response.status_code!=200:
                    raise PilotError(f"Сайт вернул HTTP {response.status_code}. Проверка остановлена.")
                kind=response.headers.get("Content-Type","").split(";",1)[0].strip().lower()
                if kind not in mime:raise PilotError("Сайт вернул неподдерживаемый тип ответа.")
                data=bytearray()
                for chunk in response.iter_content(chunk_size=65536):
                    if time.monotonic()>deadline or len(data)+len(chunk)>limit:
                        raise PilotError("Превышено допустимое время или размер ответа суда.")
                    data.extend(chunk)
                if not data or time.monotonic()>deadline:raise PilotError("Пустой ответ или превышено время ответа суда.")
                return bytes(data)
        raise PilotError("Не удалось получить выбранную ссылку.")
    except (requests.RequestException,UnicodeError,OSError) as exc:
        raise PilotError("Сайт недоступен. Повторите вручную позже.") from None
    finally:
        s.close()


def fetch_card(url,number="", *, transport=None):
    from . import mosgorsud as MG
    from .cabinet_links import case_number,norm
    from .sudrf import SudrfError
    row=selected(url,number)
    try:
        html=_fetch(row.url,transport=transport).decode("utf-8",errors="strict")
        card=MG.parse_card(html,row.url)
    except (SudrfError,UnicodeError):
        raise PilotError("Карточка не распознана или сайт запросил ручную проверку; загрузка остановлена.") from None
    if (case_number(card.number)!=case_number(row.number) or card.url!=row.url
            or card.instance!="Апелляция"
            or norm(card.court_name) not in ("московский городской суд","московский городской суд г. москвы")
            or len(card.info)<2):
        raise PilotError("Номер, суд, инстанция или сведения не подтвердились.")
    card.number=row.number
    card._pilot_verified=(row.url,row.number)
    valid=[]
    for name,url in card.acts:
        try:
            target=_url(url,DOC)
        except PilotError:
            continue
        if target not in {u for _n,u in valid}:valid.append((name,target))
    card.acts=valid
    card.inline_acts=[]
    return card


def _fingerprint(c):
    return tuple(c[k] for k in ("id","number","url","court_id","instance","site_snapshot","folder"))


def ensure_current(db,old,card):
    row=selected(old["url"],old["number"])
    if getattr(card,"_pilot_verified",None)!=(row.url,row.number):
        raise PilotError("Не подтверждена идентичность загруженной карточки пилота.")
    fresh=db.case(old["id"])
    admitted,_=allowed_ids(db,[old["id"]])
    if not admitted or fresh is None or _fingerprint(fresh)!=_fingerprint(old):
        raise PilotError("Локальная карточка изменилась во время загрузки.")
    local_folder(fresh["folder"])
    return fresh


def incomplete(db,row,card):
    if not row["site_snapshot"]:return False
    old=json.loads(row["site_snapshot"])
    if any(t not in card.tabs or t in card.empty_tabs for t in old.get("tabs",[])):return True
    if any(v and not card.info.get(k) for k,v in old.get("info",{}).items()):return True
    if {tuple(p) for p in old.get("parties",[])}-{tuple(p) for p in card.parties}:return True
    events={(e.name,e.date,e.time or "") for e in card.events}
    return any((e["name"],e["event_date"],e["event_time"] or "") not in events
               for e in db.all_events(row["id"]) if not e["removed"])


def prepare_apply(db,old,card,session,wants_download):
    from . import monitor
    if session is not None:
        session._pilot_act_scope=set()
    fresh=ensure_current(db,old,card)
    if incomplete(db,fresh,card):
        return False,monitor.record_check(db,old["id"],monitor.CHECK_PARTIAL,
                                          "Ответ пилота неполный; прежние сведения сохранены.")
    _,allowed=configuration()
    if session is not None:
        session._pilot_act_scope=set(u for _n,u in card.acts) if allowed and wants_download else set()
    return bool(allowed and wants_download and session is not None),None


def check_case(session,db,c):
    from . import monitor
    from .sudrf import SudrfError
    try:
        card=fetch_card(c["url"],c["number"])
        return monitor.apply_card(db,c,card,session)
    except PilotError as exc:
        raise SudrfError(str(exc)) from None


def download_doc(session,url,folder,name):
    """Explicit local config permission + just-verified selected-card link, PDF only."""
    from .sudrf import SudrfError
    _,allowed=configuration()
    target=_url(url,DOC)
    scope=getattr(session,"_pilot_act_scope",None)
    if not allowed or not isinstance(scope,set) or target not in scope:
        raise SudrfError("Загрузка акта не разрешена для этой выбранной карточки пилота.")
    scope.discard(target)
    folder=Path(local_folder(folder))
    try:
        data=_fetch(target,pattern=DOC,limit=MAX_PDF,mime=("application/pdf","application/octet-stream"))
        if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-2048:]:
            raise PilotError("Ответ не является полным PDF.")
        import hashlib
        dest=folder/("Акт-"+hashlib.sha256(target.encode()).hexdigest()[:20]+".pdf")
        folder.mkdir(parents=True,exist_ok=True)
        local_folder(folder)
        if dest.exists():
            info=dest.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_nlink==1 and not getattr(info,"st_file_attributes",0)&0x400:
                if dest.stat().st_size==len(data) and dest.read_bytes()==data:return dest
            raise PilotError("Локальный файл акта уже существует, не перезаписываем.")
        part=folder/("."+uuid.uuid4().hex+".part")
        try:
            import os
            with part.open("xb") as f:
                f.write(data);f.flush();os.fsync(f.fileno())
            # Atomically publish without replacing an existing document.
            os.link(part,dest)
        finally:
            part.unlink(missing_ok=True)
        return dest
    except PilotError as exc:
        raise SudrfError(str(exc)) from None


def dry_run(kind,data):
    fields={
        "gas_letter":("court","subject","text"),
        "mos_access":("court","process","number","status","title"),
        "mos_step1":("court","process","applicant_type"),
        "mos_applicant":("applicant_type",),
        "mos_step2":("doc_type",),
    }.get(kind)
    if fields is None:raise PilotError("Неизвестный учебный сценарий.")
    present=sum(bool(data.get(k)) for k in fields)
    result=[f"ПИЛОТ: локальная проверка {present} из {len(fields)} полей; сайт не вызывался."]
    if present<len(fields):result.append("!Заполните недостающие поля учебного черновика.")
    result.append("!Ничего не отправлено. Вложения не читались и не передавались.")
    return result
