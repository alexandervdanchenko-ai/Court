"""Public KAD header and agenda fields, distinct from locally edited case data."""
from datetime import date, datetime
import json
import re

_STAGE_WORDS = {
    "\u043f\u0435\u0440\u0432\u043e\u0439": "\u043f\u0435\u0440\u0432\u0430\u044f",
    "\u0430\u043f\u0435\u043b\u043b\u044f\u0446\u0438\u043e\u043d\u043d\u043e\u0439": "\u0430\u043f\u0435\u043b\u043b\u044f\u0446\u0438\u043e\u043d\u043d\u0430\u044f",
    "\u043a\u0430\u0441\u0441\u0430\u0446\u0438\u043e\u043d\u043d\u043e\u0439": "\u043a\u0430\u0441\u0441\u0430\u0446\u0438\u043e\u043d\u043d\u0430\u044f",
    "\u043d\u0430\u0434\u0437\u043e\u0440\u043d\u043e\u0439": "\u043d\u0430\u0434\u0437\u043e\u0440\u043d\u0430\u044f",
}
_MONTHS="\u044f\u043d\u0432\u0430\u0440\u044f \u0444\u0435\u0432\u0440\u0430\u043b\u044f \u043c\u0430\u0440\u0442\u0430 \u0430\u043f\u0440\u0435\u043b\u044f \u043c\u0430\u044f \u0438\u044e\u043d\u044f \u0438\u044e\u043b\u044f \u0430\u0432\u0433\u0443\u0441\u0442\u0430 \u0441\u0435\u043d\u0442\u044f\u0431\u0440\u044f \u043e\u043a\u0442\u044f\u0431\u0440\u044f \u043d\u043e\u044f\u0431\u0440\u044f \u0434\u0435\u043a\u0430\u0431\u0440\u044f".split()
_NUMBER=re.compile(r"(?:[\u0410A][0-9]{1,3}|[0-9]{1,3}[\u0410-\u042f\u0401]{1,5})-[0-9]{1,12}/[0-9]{4}\Z")
_AGE=re.compile(r"(?:[0-9]+\s+(?:\u0433\u043e\u0434|\u0433\u043e\u0434\u0430|\u043b\u0435\u0442|\u043c\u0435\u0441\u044f\u0446|\u043c\u0435\u0441\u044f\u0446\u0430|\u043c\u0435\u0441\u044f\u0446\u0435\u0432|\u0434\u0435\u043d\u044c|\u0434\u043d\u044f|\u0434\u043d\u0435\u0439)(?:\s+|$))+")

def _text(el):
    return " ".join(el.get_text(" ",strip=True).split()) if el is not None else ""

def parse_header(card,header):
    if header is None:
        return
    for el in header.select(".js-case-header-case_num"):
        n="".join(_text(el).split()).upper()
        if _NUMBER.fullmatch(n):
            if n.startswith("A"):
                n="\u0410"+n[1:]
            if n not in card.numbers:
                card.numbers.append(n)
    desc=_text(header.select_one(".b-case-header-desc"))
    m=re.fullmatch(r"\u0420\u0430\u0441\u0441\u043c\u0430\u0442\u0440\u0438\u0432\u0430\u0435\u0442\u0441\u044f \u0432 ([\u0430-\u044f\u0451]+) \u0438\u043d\u0441\u0442\u0430\u043d\u0446\u0438\u0438",desc,re.I)
    if m and m.group(1).lower() in _STAGE_WORDS:
        card.stage=_STAGE_WORDS[m.group(1).lower()]+" \u0438\u043d\u0441\u0442\u0430\u043d\u0446\u0438\u044f"
    card.category=_text(header.select_one("#case-category"))[:512]
    entered=_text(header.select_one(".case-date"))
    parts=entered.split()
    if len(parts)==3 and parts[1] in _MONTHS:
        try:
            date(int(parts[2]),_MONTHS.index(parts[1])+1,int(parts[0]))
            if len(parts[0]) in (1,2) and len(parts[2])==4:
                card.entry_date=entered
        except ValueError:
            pass
    age=_text(header.select_one(".case-dur"))
    if _AGE.fullmatch(age) and len(age)<=128:
        card.age=age

def attach_hearing_questions(card,hearing_time):
    from . import kad
    source_card = kad._verified_card_id(card.url)
    for h in card.calendar:
        clock=hearing_time(h.time)
        if not clock or not h.instance:
            continue
        try:
            datetime.strptime(h.date,"%d.%m.%Y")
        except ValueError:
            continue
        ids={r.get("id") for r in card.instances if r.get("label")==h.instance}
        if len(ids)!=1 or not next(iter(ids)):
            continue
        instance_id=next(iter(ids))
        rows=[e for e in card.events if e.instance_id==instance_id and e.instance==h.instance and
              e.hearing_date==h.date and hearing_time(e.hearing_time)==clock]
        # Same instant with different explicitly stated rooms is unresolved.
        places={e.hearing_place for e in rows if e.hearing_place}
        if h.place:
            places.add(h.place)
        if len(places)>1:
            continue
        seen=set();subjects=[]
        for e in rows:
            key=(e.date,e.kind,e.text,e.ext_id,e.url)
            if key in seen:
                continue
            seen.add(key)
            document_id = kad._card_doc_id(e.url, source_card)
            h.questions.append({"date":e.date,"kind":e.kind,"text":e.text,"ext_id":document_id or e.ext_id,
                                "has_pdf":bool(document_id)})
            if e.kind in ("\u0418\u043d\u0444\u043e\u0440\u043c\u0430\u0446\u0438\u044f \u043e \u043f\u0440\u0438\u043d\u044f\u0442\u043e\u043c \u0441\u0443\u0434\u0435\u0431\u043d\u043e\u043c \u0430\u043a\u0442\u0435","\u0421\u043e\u0431\u044b\u0442\u0438\u0435"):
                continue
            if e.text and e.text not in subjects:
                subjects.append(e.text)
        if subjects and not h.subject:
            h.subject="; ".join(subjects)

def header_snapshot(card,current,pending):
    """Update only a confirmed card's local snapshot; never change cases.category."""
    from . import kad
    if getattr(card,"partial",True):
        return None
    try:
        if kad._verified_card_id(card.url)!=kad._verified_card_id(current["url"]) or not card.card_id:
            return None
        if kad._verified_card_id(card.url)!=card.card_id.lower():
            return None
    except (ValueError,TypeError,kad.KadError):
        return None
    if not kad.NUMBER_RE.fullmatch(current["number"] or "") or kad.normalize_number(current["number"])!=card.number:
        return None
    raw=pending.get("site_snapshot",current["site_snapshot"])
    try:
        data=json.loads(raw) if raw else {}
    except (ValueError,TypeError):
        return None
    if not isinstance(data,dict):
        return None
    old=data.get("arb_header",{})
    if not isinstance(old,dict):
        return None
    values={k:getattr(card,k) for k in ("category","stage","entry_date","age") if getattr(card,k)}
    # Missing aliases on a later response are not evidence of deletion.
    if card.numbers and card.number in card.numbers:
        aliases=old.get("numbers",[])
        if isinstance(aliases,list) and all(isinstance(n,str) for n in aliases):
            values["numbers"]=list(dict.fromkeys([*aliases,*card.numbers]))
    updated={**old,**values}
    if not updated or updated==old:
        return None
    data["arb_header"]=updated
    return json.dumps(data,ensure_ascii=False,separators=(",",":"))
