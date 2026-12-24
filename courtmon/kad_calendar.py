"""Local-only KAD calendar evidence, not act publication dates or inferred disputes."""
from datetime import datetime, timedelta
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit
from . import kad

_ADMIN_KINDS={"\u0418\u043d\u0444\u043e\u0440\u043c\u0430\u0446\u0438\u044f \u043e \u043f\u0440\u0438\u043d\u044f\u0442\u043e\u043c \u0441\u0443\u0434\u0435\u0431\u043d\u043e\u043c \u0430\u043a\u0442\u0435","\u0421\u043e\u0431\u044b\u0442\u0438\u0435"}
def _identity(url,number):
    cid=kad._verified_card_id(url)
    return (cid,kad.normalize_number(number)) if cid and kad.NUMBER_RE.fullmatch(number or "") else None

def _date(value):
    try:
        return datetime.strptime(value,"%d.%m.%Y").date().isoformat()
    except (ValueError,TypeError):
        return None

def _text(value):
    return " ".join((value or "").split()) if isinstance(value,str) else ""

def _doc_id(url,card_id):
    try:
        u=urlsplit(url)
        if u.scheme!="https" or u.netloc.lower()!="kad.arbitr.ru" or u.fragment:
            return ""
        m=re.match(r"/(?:Kad/)?PdfDocument/([0-9a-f-]{36})/([0-9a-f-]{36})/",u.path,re.I)
        return m.group(2).lower() if m and m.group(1).lower()==card_id else ""
    except (ValueError,TypeError):
        return ""

def _key(date,clock,room,instance_id,instance,source_id=""):
    payload=[date,clock,room,instance_id,instance,source_id]
    return sha256(json.dumps(payload,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()[:32]

def collect(card):
    """Combine source appointment evidence only; never use an act's publication day."""
    entries={}
    instances={r["id"]:r.get("label","") for r in card.instances if r.get("id")}
    def add(day,clock,room,iid,label,question=None,source_id=""):
        d=_date(day)
        if not d:
            return
        clock=kad.hearing_time(clock) or None
        room=_text(room);iid=_text(iid);label=_text(label)
        # Exact known clock + explicit proceeding is a slot; unknown clock
        # or proceeding cannot justify combining separate source questions.
        anchor="" if clock and iid else source_id
        key=_key(d,clock,room,iid,label,anchor)
        row=entries.setdefault(key,{"key":key,"date":d,"time":clock,"room":room,
                                    "instance_id":iid,"instance":label,"questions":[],"status":"open"})
        if question and question not in row["questions"]:
            row["questions"].append(question)
    for e in card.events:
        if not e.hearing_date:
            continue
        iid=_text(e.instance_id)
        label=instances.get(iid,"")
        if not label or label!=_text(e.instance):
            iid="";label=_text(e.instance)
        document_id = kad.source_document_id(e.url, card.card_id.lower())
        q={"kind":_text(e.kind),"text":_text(e.text),
           "source_event_id":kad._source_id(e.source_event_id),
           "source_row_data_id":kad._source_id(e.source_row_data_id),
           "legacy_row_key":_text(e.ext_id),
           "document_id":document_id}
        # Preserve the old LOCAL slot anchor and its fallback hash so this
        # source-evidence correction does not change existing calendar UIDs.
        # ext_id is a document/row key, not an official event/dispute ID.
        legacy={"kind":q["kind"],"text":q["text"],"source_event_id":_text(e.ext_id),
                "document_id":_doc_id(e.url,card.card_id.lower())}
        source=legacy["source_event_id"] or legacy["document_id"] or sha256(json.dumps(legacy,ensure_ascii=False).encode()).hexdigest()[:24]
        add(e.hearing_date,e.hearing_time,e.hearing_place,iid,label,q,source)
    # Missing room can corroborate an otherwise exact known slot only
    # when there is one candidate room. Contradictory rooms remain visible
    # but unconfirmed, not declared to be separate hearings.
    for key,row in list(entries.items()):
        if not row["time"] or not row["instance_id"] or row["room"]:
            continue
        candidates=[x for x in entries.values() if x["room"] and x["date"]==row["date"] and
                    x["time"]==row["time"] and x["instance_id"]==row["instance_id"]]
        if len(candidates)==1:
            target=candidates[0]
            target["questions"].extend(q for q in row["questions"] if q not in target["questions"])
            del entries[key]
    for row in entries.values():
        conflicts=[x for x in entries.values() if x["date"]==row["date"] and
                   x["time"]==row["time"] and x["instance_id"]==row["instance_id"]]
        if len(conflicts)>1:
            row["status"]="unconfirmed"
    for r in card.instances:
        if not r.get("next"):
            continue
        d,t,room=kad._hearing_parts(r["next"])
        if any(x["date"]==_date(d) and x["time"]==(kad.hearing_time(t) or None) and
               x["instance_id"]==r.get("id") and (not room or x["room"]==_text(room)) for x in entries.values()):
            continue
        add(d,t,room,r.get("id"),r.get("label"),source_id="header")
    # Calendars may expose appointment-only rows not present in chronology.
    # Do not duplicate proven slots or assign unknown production identity.
    for h in card.calendar:
        d=_date(h.date);t=kad.hearing_time(h.time) or None;room=_text(h.place);label=_text(h.instance)
        if any(x["date"]==d and x["time"]==t and (not label or x["instance"]==label) and
               (not room or not x["room"] or x["room"]==room) for x in entries.values()):
            continue
        ids=[i for i,lbl in instances.items() if lbl==label and label]
        add(h.date,h.time,h.place,ids[0] if len(ids)==1 else "",label,source_id="calendar")
    return list(entries.values())

def _read(raw,identity):
    try:
        data=json.loads(raw) if raw else {}
        if not isinstance(data,dict):
            return None
        obj=data.get("arb_hearings")
        if not isinstance(obj,dict) or obj.get("version")!=1 or [obj.get("card_id"),obj.get("number")]!=list(identity):
            return None
        rows=obj.get("items")
        if not isinstance(rows,list):
            return None
        for r in rows:
            if not isinstance(r,dict) or not re.fullmatch(r"[a-f0-9]{32}",r.get("key","")) or r.get("status") not in {"open","unconfirmed"}:
                return None
            if not all(isinstance(r.get(k),str) for k in ("date","room","instance_id","instance")) or r.get("time") is not None and (not isinstance(r["time"],str) or kad.hearing_time(r["time"])!=r["time"]):
                return None
            datetime.strptime(r["date"],"%Y-%m-%d")
            if not isinstance(r.get("questions"),list) or not all(isinstance(q,dict) and all(isinstance(q.get(k),str) for k in ("kind","text","source_event_id","document_id")) for q in r["questions"]):
                return None
        if len({r["key"] for r in rows})!=len(rows):
            return None
        return rows
    except (ValueError,TypeError,KeyError):
        return None

def snapshot(card,current,pending):
    identity=_identity(current["url"],current["number"])
    if not identity or identity!=_identity(card.url,card.number) or card.card_id.lower()!=identity[0] or card.partial:
        return None
    raw=pending.get("site_snapshot",current["site_snapshot"])
    try:
        data=json.loads(raw) if raw else {}
    except (ValueError,TypeError):
        return None
    if not isinstance(data,dict):
        return None
    previous=_read(raw,identity)
    items=collect(card)
    if previous is not None:
        known={x["key"] for x in items}
        # A missing slot is not proof of cancellation. Keep it visibly
        # unconfirmed until a later explicit source or age cutoff.
        items.extend({**x,"status":"unconfirmed"} for x in previous if x["key"] not in known)
    elif not items:
        # Legacy profile may have a useful scalar nearest hearing.
        return None
    value={"version":1,"card_id":identity[0],"number":identity[1],"items":items}
    if value==data.get("arb_hearings"):
        return None
    data["arb_hearings"]=value
    return json.dumps(data,ensure_ascii=False,separators=(",",":"))

def rows_for_case(case):
    keys=case.keys()
    identity=_identity(case["url"],case["number"])
    if not identity or "site_snapshot" not in keys:
        return None
    return _read(case["site_snapshot"],identity)

def project(case,rows,ref,who,cutoff):
    from .display import court_short
    out=[]
    for r in rows:
        day=datetime.strptime(r["date"],"%Y-%m-%d")
        if day.date()<cutoff:
            continue
        clock=r["time"]
        questions=[q for q in r["questions"] if q["text"] and q["kind"] not in _ADMIN_KINDS]
        subjects=list(dict.fromkeys(q["text"] for q in questions))
        label="\u0417\u0430\u0441\u0435\u0434\u0430\u043d\u0438\u0435"
        if subjects:
            label+=": "+"; ".join(subjects)
        label+=" \u00b7 "+case["number"]
        if not clock:
            label+=" (\u0432\u0440\u0435\u043c\u044f \u043d\u0435 \u0443\u043a\u0430\u0437\u0430\u043d\u043e)"
        uncertain=r["status"]!="open" or case["check_status"] in ("partial","error")
        # No inferred separate dispute identity: multiple published questions
        # share a slot only with exact source proceeding, time and room.
        desc=[who,r["instance"],"\u041d\u043e\u043c\u0435\u0440 \u0434\u0435\u043b\u0430: "+case["number"]]
        desc.extend("\u0412\u043e\u043f\u0440\u043e\u0441 \u043f\u043e \u043a\u0430\u0440\u0442\u043e\u0447\u043a\u0435: "+q["text"]+
                    (" (\u0434\u043e\u043a\u0443\u043c\u0435\u043d\u0442 "+q["document_id"]+")" if q["document_id"] else "")
                    for q in questions)
        if uncertain:
            label+=" (\u0442\u0440\u0435\u0431\u0443\u0435\u0442\u0441\u044f \u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0430)"
        desc.append(case["url"])
        court=r["instance"].split(",",1)[0] if r["instance"] else court_short(case["court_name"] or "")
        item={"uid":f"hearing-{ref}-kad-{r['key']}@courtmonitor-local","kind":"hearing",
              "case_ref":ref,"source_identity":"kad_appointment","procedural_type":"hearing",
              "status":"unconfirmed" if uncertain else "open","summary":label,
              "description":"\n".join(x for x in desc if x),
              "location":court+(", "+r["room"] if r["room"] else ""),
              "last_checked":case["last_ok"],"check_status":case["check_status"]}
        if clock:
            t=datetime.strptime(clock,"%H:%M")
            dt=day.replace(hour=t.hour,minute=t.minute)
            item.update(start=dt,end=dt+timedelta(hours=1))
        else:
            item["all_day"]=day.date()
        out.append(item)
    return out
