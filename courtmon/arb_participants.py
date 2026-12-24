"""Public KAD participant rows: names alone are not identities."""
import json
import re
from collections import Counter

_INN = re.compile(r"\b\u0418\u041d\u041d\s*[:\u2116]?\s*(\d{12}|\d{10})(?!\d)", re.I)

def text(value):
    return " ".join((value or "").split())

def name_key(row):
    return tuple(text(v).casefold().replace("\u0451", "\u0435") for v in row[:2])

def parse(soup, roles):
    scope = soup.select_one("#gr_case_partps") or soup
    out, proven = [], set()
    for css, role in roles.items():
        for td in scope.select(f"tbody td.{css}, tr td.{css}"):
            for li in td.select("li"):
                if li.find_parent("li") is not None:
                    continue
                a = li.select_one("a")
                raw = text(li.get_text(" ", strip=True))
                name = text(a.get_text(" ", strip=True)) if a else text(_INN.sub("", raw))
                if not name or name.casefold() in {"\u0434\u0430\u043d\u043d\u044b\u0435 \u0441\u043a\u0440\u044b\u0442\u044b", "\u0434\u0430\u043d\u043d\u044b\u0435 \u043e\u0442\u0441\u0443\u0442\u0441\u0442\u0432\u0443\u044e\u0442"}:
                    continue
                found = set(_INN.findall(raw))
                inn = next(iter(found)) if len(found)==1 else ""
                row = (role, name, inn)
                key = (*name_key(row), inn)
                # Repeated FIO without explicit ID can represent different persons.
                if inn and key in proven:
                    continue
                if inn:
                    proven.add(key)
                out.append(row)
    return out

def _snapshot(raw):
    if not raw:
        return {}
    try:
        data=json.loads(raw)
    except (ValueError,TypeError):
        return None
    return data if isinstance(data,dict) else None

def _old_rows(data):
    rows=data.get("arb_parties", [])
    if not isinstance(rows,list):
        return None
    if not all(isinstance(r,list) and len(r)==3 and all(isinstance(v,str) for v in r) for r in rows):
        return None
    return [tuple(r) for r in rows]

def proposed_fields(card, current):
    """Preserve prior fields when source is incomplete or identity ambiguous."""
    rows=list(card.parties)
    if not rows:
        return {}
    previous=current["parties"] or ""
    raw=current["site_snapshot"]
    data=_snapshot(raw)
    if data is None:
        return {}
    old=_old_rows(data)
    if old is None:
        return {}
    if previous and getattr(card,"partial",True):
        return {}
    if old:
        # A local edit after the last stored snapshot is not ours to overwrite.
        if previous != "; ".join(f"{r}: {n}" for r,n,_ in old):
            return {}
        # Count actual rows so an ambiguous namesake cannot silently disappear.
        if Counter(name_key(r) for r in old)-Counter(name_key(r) for r in rows):
            return {}
        for prior in old:
            if not prior[2]:
                continue
            if any(name_key(r)==name_key(prior) and r[2]==prior[2] for r in rows):
                continue
            matches=[i for i,r in enumerate(rows) if name_key(r)==name_key(prior)]
            # Reuse known INN only for one unambiguous exact role/name row.
            if len(matches)==1 and sum(name_key(r)==name_key(prior) for r in old)==1 and not rows[matches[0]][2]:
                idx=matches[0]
                rows[idx]=(*rows[idx][:2],prior[2])
            else:
                return {}
    elif previous:
        # Legacy summaries are not structured. Do not remove prior visible
        # entries when the new list is smaller; do not mistake a local edit
        # for verified site data.
        prior_parts=Counter(text(v) for v in previous.split(";") if text(v))
        next_parts=Counter(f"{r}: {n}" for r,n,_ in rows)
        if prior_parts-next_parts:
            return {}
    pt="; ".join(f"{r}: {n}" for r,n,_ in rows)
    fields={}
    if pt!=previous:
        fields["parties"]=pt
    encoded=[list(r) for r in rows]
    if data.get("arb_parties")!=encoded:
        data["arb_parties"]=encoded
        fields["site_snapshot"]=json.dumps(data,ensure_ascii=False,separators=(",",":"))
    return fields
