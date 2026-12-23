"""Local-pilot judicial boundaries. Production builds are unchanged.

The optional local seed configuration does not restrict the public registry.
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
    if not isinstance(value,list):raise PilotError("Некорректный список начальных карточек.")
    rows=[]
    for item in value:
        if not isinstance(item,dict) or set(item)!={"number","url"} or not isinstance(item["number"],str) or not NUMBER.fullmatch(item["number"]):
            raise PilotError("Укажите собственный номер апелляционного дела и точную ссылку.")
        rows.append(Selected(item["number"],_url(item["url"])))
    if len({r.number for r in rows})!=len(rows) or len({r.url for r in rows})!=len(rows):
        raise PilotError("Повторяющиеся начальные дела.")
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
        raise PilotError("Некорректный локальный список начальных дел.") from None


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


def public_url(value):
    """Public judicial origins only, no credentials or private portal paths."""
    if not isinstance(value,str) or any(ord(v)<32 for v in value) or "\\" in value:
        raise PilotError("Некорректная публичная ссылка суда.")
    try:
        p=urlsplit(value); host=(p.hostname or "").lower()
        if (p.scheme!="https" or p.username or p.password or p.port not in (None,443)
                or not host or p.fragment):
            raise ValueError()
        path=p.path.lower()
        from urllib.parse import unquote
        decoded=unquote(path)
        if "%" in decoded or "\\" in decoded or ".." in decoded.split("/"):
            raise ValueError()
        if host in HOSTS:
            if not (decoded=="/" or decoded=="" or decoded=="/search"
                    or re.fullmatch(r"/(?:mgs|(?:rs|ms)/[-a-z0-9_]+)(?:/services/cases(?:/.*)?)?",decoded)
                    or re.fullmatch(r"/(?:mgs|(?:rs|ms)/[-a-z0-9_]+)/cases/docs/content/[-a-z0-9]+",decoded)):
                raise ValueError()
        elif host in ("sudrf.ru","www.sudrf.ru") or host.endswith(".sudrf.ru"):
            if host.split(".")[0] in ("ej","ej2","lk","login","auth","esia","ejustice","cabinet"):
                raise ValueError()
            if any(seg in decoded.split("/") for seg in ("lk","auth","login","cabinet","esia","appeals","petition")):
                raise ValueError()
            from urllib.parse import parse_qs
            modules=parse_qs(p.query,keep_blank_values=True).get("name",[])
            if any(mod.lower() in ("appeals","appeal","petition","feedback","auth","user","lk","login","cabinet") for mod in modules):
                raise ValueError()
        elif host in ("vsrf.ru","www.vsrf.ru"):
            if not (decoded in ("","/") or decoded=="/lk/practice/claims" or decoded.startswith("/lk/practice/claims/")):
                raise ValueError()
        elif host in ("ksrf.ru","www.ksrf.ru"):
            if not (decoded in ("","/") or decoded=="/petition/currentstatus.php"):
                raise ValueError()
        elif host in ("kad.arbitr.ru","ras.arbitr.ru"):
            if any(seg in decoded.split("/") for seg in ("lk","auth","login","cabinet","esia","account","profile","submit")):
                raise ValueError()
        else:
            raise ValueError()
        return value
    except (ValueError,TypeError):
        raise PilotError("Разрешены только общедоступные адреса судебных систем.") from None


def automatic_public_downloads():
    return not enabled() or configuration()[1]


def validate_related_uid(card, expected):
    """UID search is exact; unknown/different UID cannot be attached automatically."""
    from .kartoteki import normalize_uid
    expected=normalize_uid(expected or "")
    return bool(expected and normalize_uid(card.uid or "")==expected)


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
