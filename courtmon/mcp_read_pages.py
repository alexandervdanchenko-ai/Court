"""Bounded read-only MCP pages. No path, token, or credentials in client cursors.

Commercial scope is checked by mcp_server.handle on every call, including
continuations. Cursors/handles are process-local, short-lived, and bound to the
current account session, profile, operation, and (where relevant) case roots.
"""
from collections import OrderedDict
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import stat
import struct
import zipfile
import threading
import time

from . import mcp_policy as POLICY

MAX_PAGE = 100
MAX_RESPONSE_BYTES = 512 * 1024
MAX_TEXT_CHARS = 30000
MAX_BINARY_CHUNK = 64 * 1024
MAX_PLAIN_BYTES = 512 * 1024
MAX_DOCX_ARCHIVE_BYTES = 2 * 1024 * 1024
MAX_DOCX_XML_BYTES = 256 * 1024
MAX_DOCX_ENTRIES = 256
MAX_EXTRACTED_CHARS = 512 * 1024
MAX_EXAMINED = 10000
MAX_DIRECTORY_ENTRIES = 20000
MAX_DEPTH = 64
TTL_SECONDS = 900
_HANDLE = re.compile(r"[A-Za-z0-9_-]{32}")
_SQL_NOTE = ("Порядок по идентификатору, граница — максимальный ID в первом запросе. "
             "Новые записи с большим ID появятся при новом обходе; изменения и удаления "
             "между страницами возможны, это не замороженная копия базы.")
_FILE_NOTE = ("Только разрешённые локальные документы выбранного дела. "
              "Живой обход в стабильном порядке имён; новые файлы до курсора требуют нового обхода. "
              "Пути не раскрываются, идентификаторы временные и действуют в текущем сеансе MCP.")


class _Store:
    def __init__(self, maximum, ttl=TTL_SECONDS):
        self.maximum, self.ttl = maximum, ttl
        self.entries = OrderedDict()
        self.lock = threading.Lock()
        self.next_cleanup = 0.0

    def put(self, scope, value):
        with self.lock:
            now = time.monotonic()
            self._expire(now)
            key = secrets.token_urlsafe(24)
            self.entries[key] = (now + self.ttl, scope, value)
            while len(self.entries) > self.maximum:
                self.entries.popitem(last=False)
            return key

    def _expire(self, now):
        if now < self.next_cleanup:
            return
        self.next_cleanup = now + min(30, self.ttl)
        for key in list(self.entries):
            if self.entries[key][0] <= now:
                self.entries.pop(key, None)

    def get(self, key, scope):
        if type(key) is not str or not _HANDLE.fullmatch(key):
            return None
        with self.lock:
            self._expire(time.monotonic())
            entry = self.entries.get(key)
            if entry is None or entry[0] <= time.monotonic() or entry[1] != scope:
                return None
            self.entries.move_to_end(key)
            return entry[2]

    def record_text_hash(self, key, scope, digest):
        """One content digest per document handle; never return stale text slices."""
        with self.lock:
            self._expire(time.monotonic())
            entry = self.entries.get(key)
            if entry is None or entry[0] <= time.monotonic() or entry[1] != scope:
                return False
            ident, old = entry[2]
            if old is not None and old != digest:
                return False
            self.entries[key] = (entry[0], entry[1], (ident, digest))
            return True


_CURSORS = _Store(256)
_DOCUMENTS = _Store(4096)


def _scope(db, kind, case_id=None, extra=None):
    if not POLICY.LIC.COMMERCIAL_BUILD:
        raise ValueError("Недоступный режим MCP.")
    tag = POLICY._tag(db)
    generation = POLICY.grant_generation(db)
    if not tag or not generation:
        raise ValueError("Сеанс недоступен.")
    # Internal profile identity only; neither path nor token hash is serialized.
    path = db.conn.execute("PRAGMA database_list").fetchone()[2]
    profile = path or ("memory:" + str(id(db.conn)))
    return (hashlib.sha256(profile.encode("utf-8")).hexdigest(), tag, generation, kind, case_id, extra)


def _int(args, key, default=None, low=1, high=2**63-1):
    v = args.get(key, default)
    if type(v) is not int or not low <= v <= high:
        raise ValueError("Некорректный диапазон.")
    return v


def _args(args, allowed):
    if type(args) is not dict or set(args) - set(allowed):
        raise ValueError("Некорректные параметры.")


def _error(status, note):
    return {"status": status, "items": [], "next_cursor": None, "note": note}


def _case(db, args):
    cid = _int(args, "case_id")
    return cid, db.case(cid)


def _cursor(args, scope, initial):
    if "cursor" not in args or args["cursor"] is None:
        return initial()
    return _CURSORS.get(args["cursor"], scope)


def _bounded_items(rows, project, limit):
    items, used, last = [], 0, None
    for row in rows:
        item = project(row)
        size = len(json.dumps(item, ensure_ascii=False, default=str).encode("utf-8"))
        if size > MAX_RESPONSE_BYTES:
            if not items:
                return [], None, True, "record_too_large"
            return items, last, True, None
        if len(items) >= limit or used + size > MAX_RESPONSE_BYTES:
            return items, last, True, None
        items.append(item)
        last = row["id"]
        used += size
    return items, last, False, None


def _sql_page(db, args, scope, table, columns, where, params, project, key):
    limit = _int(args, "limit", 50, 1, MAX_PAGE)
    # SQL identifiers/predicates come exclusively from fixed internal declarations.
    def initial():
        row = db.conn.execute("SELECT COALESCE(MAX(id),0) FROM " + table + " WHERE " + where, params).fetchone()
        return (0, row[0])
    state = _cursor(args, scope, initial)
    if state is None:
        return _error("invalid_cursor", "Курсор недействителен; начните обход заново.")
    after, high = state
    rows = db.conn.execute("SELECT " + columns + " FROM " + table + " WHERE (" + where +
                           ") AND id>? AND id<=? ORDER BY id LIMIT ?", (*params, after, high, limit+1))
    items, last, more, why = _bounded_items(rows, project, limit)
    if why:
        return _error("incomplete", "Запись превышает безопасный размер ответа MCP.")
    cursor = _CURSORS.put(scope, (last, high)) if more and last is not None else None
    return {"status": "ok", key: items, "next_cursor": cursor, "high_water_id": high,
            "note": _SQL_NOTE}


def t_list_cases_page(db, args):
    """All active and archived cases; same commercial metadata projection."""
    _args(args, ("cursor", "limit"))
    from . import mcp_server as M
    scope = _scope(db, "cases")
    fields = ("id,number,uid,instance,client,opponent,category,state,next_hearing,result,"
              "decision_date,judge,url,court_id")
    def project(c):
        names = [r[0] for r in db.conn.execute(
            "SELECT g.name FROM case_group_members m JOIN case_groups g ON g.id=m.group_id "
            "WHERE m.case_id=? ORDER BY g.name COLLATE NOCASE,g.id", (c["id"],))]
        court = db.conn.execute("SELECT name FROM courts WHERE id=?", (c["court_id"],)).fetchone()
        item = dict(c); item["court_name"] = court[0] if court else None
        return M._case_brief(item, names, lambda: db.events(c["id"]))
    return _sql_page(db,args,scope,"cases",fields,"1=1",(),project,"cases")


# Only existing commercial metadata fields; no free notes, paths, private
# portal identifiers, raw change descriptions, account data or technical logs.
_RECORDS = {
    "events": ("events", "id,event_date,event_time,name,result,place", "COALESCE(removed,0)=0"),
    "deadlines": ("deadlines", "id,title,due_date,base_date,done", "1=1"),
    "acts": ("acts", "id,name,url,detected_at", "1=1"),
    "arbitration_acts": ("arb_acts", "id,name,act_date,detected_at", "1=1"),
    "changes": ("changes", "id,detected_at,kind", None),
    "hearing_plan": ("hearing_plan", "id,hearing,kind,due,done", "1=1"),
    "gas_appeals": ("gas_appeals", "id,number,reg_date,kind,status", "1=1"),
    "mos_lk": ("mos_lk", "id,kind,number,filed,status", "1=1"),
    "writs": ("writs", "id,kind,requested,issued,sent,received", "1=1"),
}
RECORD_KINDS = tuple(_RECORDS)


def t_case_records_page(db, args):
    _args(args, ("case_id","kind","cursor","limit"))
    cid, case = _case(db,args)
    kind = args.get("kind")
    if type(kind) is not str or kind not in _RECORDS:
        raise ValueError("Неизвестный вид записей.")
    if case is None:
        return _error("case_unavailable", "Дело недоступно.")
    from . import mcp_server as M
    table, columns, predicate = _RECORDS[kind]
    params = [cid]
    if kind == "changes":
        from .bot_views import SERVICE_KINDS
        technical = sorted(SERVICE_KINDS)
        predicate = "COALESCE(kind,'') NOT IN (" + ",".join("?" * len(technical)) + ")"
        params += technical
    scope = _scope(db,"records",cid,kind)
    def project(row):
        if kind == "events":
            return M._clean({"event_id": row["id"], "date": row["event_date"],
                             "time": M.projected_event_clock(row), "name": row["name"],
                             "result": row["result"], "place": row["place"]})
        if kind == "acts":
            return M._clean({"act_id":row["id"],"name":row["name"],
                             "url":M._public_link(row["url"]),"detected_at":row["detected_at"]})
        if kind == "arbitration_acts":
            return M._clean({"arb_act_id":row["id"],"name":row["name"],"date":row["act_date"],
                             "detected_at":row["detected_at"]})
        if kind == "deadlines":
            return M._clean({"deadline_id":row["id"],"title":row["title"],"due_date":row["due_date"],
                             "base_date":row["base_date"],"done":bool(row["done"])})
        if kind == "hearing_plan":
            return M._clean({"item_id":row["id"],"hearing":row["hearing"],"kind":row["kind"],
                             "due":row["due"],"done":bool(row["done"])})
        if kind == "changes":
            return M._clean({"change_id":row["id"],"when":row["detected_at"],"kind":row["kind"]})
        if kind == "gas_appeals":
            return M._clean({"appeal_id":row["id"],"number":row["number"],"date":row["reg_date"],
                             "kind":row["kind"],"status":row["status"]})
        if kind == "mos_lk":
            return M._clean({"item_id":row["id"],"kind":"ходатайство об ознакомлении" if row["kind"]=="access" else "документ",
                             "number":row["number"],"filed":row["filed"],"status":row["status"]})
        from . import writs as WR
        return M._clean({"writ_id":row["id"],"kind":WR.KINDS.get(row["kind"],row["kind"]),
                         "requested":row["requested"],"issued":row["issued"],
                         "sent":row["sent"],"received":row["received"]})
    page = _sql_page(db,args,scope,table,columns,"case_id=? AND ("+predicate+")",tuple(params),project,"records")
    return {**page,"case_id":cid,"kind":kind}


def _roots(db, case):
    from . import mcp_server as M
    paths = sorted(M._document_roots(db,case), key=lambda p:(str(p).casefold(),str(p)))
    return tuple(p for p in paths if M._inside_case_folders(db,p/"_mcp_scope_check_.txt",paths)
                 and not any(other != p and M._within(p,other) for other in paths))


def _doc_scope(db,cid,roots,kind):
    fingerprint = hashlib.sha256(json.dumps([str(p) for p in roots],ensure_ascii=False).encode("utf-8")).hexdigest()
    return _scope(db,kind,cid,fingerprint)


class _Incomplete(Exception):
    pass


def _name_key(name):
    return (name.casefold(),name)


def _walk_entries(db, roots, after):
    """Lexical depth-first keyset; only one bounded directory sort per level."""
    from . import mcp_server as M
    def walk(root_index, parent, parts):
        if len(parts) >= MAX_DEPTH:
            raise _Incomplete("directory_depth_limit")
        if M._local_path(parent) is None:
            raise _Incomplete("directory_unavailable")
        try:
            st = parent.stat()
            before = (st.st_dev, st.st_ino)
            with os.scandir(parent) as entries:
                ordered = []
                for item in entries:
                    if len(ordered) >= MAX_DIRECTORY_ENTRIES:
                        raise _Incomplete("directory_entry_limit")
                    ordered.append(item)
            st = parent.stat()
            if M._local_path(parent) is None or (st.st_dev,st.st_ino) != before:
                raise _Incomplete("directory_changed")
            ordered.sort(key=lambda i:_name_key(i.name))
        except OSError as ex:
            raise _Incomplete("directory_unavailable") from ex
        for item in ordered:
            sub = parts + (_name_key(item.name),)
            key = (root_index,sub)
            # Skip preceding siblings, but descend into the cursor's prefix
            # (including the directory itself when the page stopped at it).
            preceding = after is not None and key <= after
            prefix = after is not None and root_index == after[0] and after[1][:len(sub)] == sub
            if preceding and not prefix:
                continue
            p = parent/item.name
            try:
                local = M._local_path(p)
                is_dir = local is not None and item.is_dir(follow_symlinks=False)
            except OSError:
                local, is_dir = None, False
            if is_dir:
                # Reject protected descendants before even walking their names.
                allowed = M._inside_case_folders(db,p/"_mcp_scope_check_.txt",roots)
                if not preceding:
                    yield key, None, "directory" if allowed else "excluded"
                if allowed:
                    yield from walk(root_index,p,sub)
            elif not preceding:
                yield key, p if local is not None else None, "file" if local is not None else "excluded"
    for index,root in enumerate(roots):
        if after is not None and index < after[0]:
            continue
        yield from walk(index,root,())


def _stat_identity(st):
    if (getattr(st,"st_nlink",1)>1 or getattr(st,"st_file_attributes",0)&(0x400|0x1000|0x40000|0x400000)
            or st.st_size > 40*1024*1024 or not stat.S_ISREG(st.st_mode)
            or not getattr(st,"st_ino",0)):
        return None
    return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)


def _identity(p):
    return _stat_identity(p.stat())


def _checked_bytes(p, ident, maximum):
    # Check the opened file identity before reading any bytes. Never let a
    # pathname reopen by a parser redirect a document handle to another file.
    from . import mcp_server as M
    if M._local_path(p) is None or _identity(p) != ident:
        raise ValueError("Document unavailable")
    if ident[2] > maximum:
        raise _ExtractionUnavailable("incomplete")
    flags = os.O_RDONLY | getattr(os,"O_BINARY",0) | getattr(os,"O_NOFOLLOW",0) | getattr(os,"O_NONBLOCK",0)
    fd = os.open(p,flags)
    try:
        stream = os.fdopen(fd,"rb")
    except Exception:
        os.close(fd)
        raise
    with stream:
        if (_stat_identity(os.fstat(stream.fileno())) != ident
                or M._local_path(p) is None or _identity(p) != ident):
            raise ValueError("Document changed")
        raw = stream.read(ident[2]+1)
        if (len(raw) != ident[2] or _stat_identity(os.fstat(stream.fileno())) != ident
                or M._local_path(p) is None or _identity(p) != ident):
            raise ValueError("Document changed")
    return raw


class _ExtractionUnavailable(ValueError):
    def __init__(self,status):
        self.status = status


def _input_budget(suffix):
    if suffix == ".docx":
        return MAX_DOCX_ARCHIVE_BYTES
    if suffix in (".txt",".md",".html",".htm",".rtf"):
        return MAX_PLAIN_BYTES
    # In-process PDF decoding has no provable bounded expansion or work limit.
    # Expose its metadata but refuse extraction rather than parse unbounded.
    raise _ExtractionUnavailable("unsupported")


def _docx_text(raw):
    # Bound central directory entry count before opening ZipFile. Only ordinary
    # single-disk ZIP (no ZIP64) and a single main-body XML member are supported.
    stop = raw.rfind(b"PK\x05\x06", max(0,len(raw)-65557))
    if stop < 0 or len(raw) < stop+22:
        raise _ExtractionUnavailable("unsupported")
    disk,cd_disk,on_disk,count,cd_size,cd_offset,comment = struct.unpack_from("<4H2LH",raw,stop+4)
    if disk or cd_disk or on_disk != count or stop+22+comment != len(raw) or cd_offset+cd_size != stop:
        raise _ExtractionUnavailable("unsupported")
    if count > MAX_DOCX_ENTRIES:
        raise _ExtractionUnavailable("incomplete")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        infos = archive.infolist()
        if len(infos) != count:
            raise _ExtractionUnavailable("unsupported")
        members = [x for x in infos if x.filename == "word/document.xml"]
        if len(members) != 1:
            raise _ExtractionUnavailable("unsupported")
        member = members[0]
        if member.flag_bits & 1 or member.compress_type not in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED):
            raise _ExtractionUnavailable("unsupported")
        if member.file_size > MAX_DOCX_XML_BYTES:
            raise _ExtractionUnavailable("incomplete")
        with archive.open(member) as f:
            xml = f.read(MAX_DOCX_XML_BYTES+1)
        if len(xml) > MAX_DOCX_XML_BYTES:
            raise _ExtractionUnavailable("incomplete")
    # Standard bounded plain UTF-8 main-body document. Never parse DTD/entity
    # declarations, external references, attachments or additional ZIP members.
    from xml.etree import ElementTree as ET
    source = xml.decode("utf-8-sig")
    if "<!" in source:
        raise _ExtractionUnavailable("unsupported")
    root = ET.fromstring(source)
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    body = root.find(ns+"body")
    if root.tag != ns+"document" or body is None:
        raise _ExtractionUnavailable("unsupported")
    # Traverse once; do not accumulate a full duplicated tree/paragraph result.
    # Check every append before retaining it, including separators.
    parts,used,seen_paragraph=[],0,False
    for node in body.iter():
        piece=None
        if node.tag==ns+"p":
            if seen_paragraph:
                piece="\n"
            seen_paragraph=True
        elif node.tag==ns+"t" and seen_paragraph:
            piece=node.text or ""
        if piece is not None:
            used+=len(piece)
            if used>MAX_EXTRACTED_CHARS:
                raise _ExtractionUnavailable("incomplete")
            parts.append(piece)
    return "".join(parts)


def _extract(raw, suffix):
    if len(raw) > _input_budget(suffix):
        raise _ExtractionUnavailable("incomplete")
    if suffix in (".txt",".md"):
        text=raw.decode("utf-8",errors="replace")
    elif suffix in (".html",".htm"):
        # A bounded non-network parser; does not parse resources or execute HTML.
        from html.parser import HTMLParser
        class TextParser(HTMLParser):
            def __init__(self):
                super().__init__(convert_charrefs=True)
                self.parts=[]
                self.used=0
                self.skip=0
            def handle_starttag(self,tag,attrs):
                if tag in ("script","style"):
                    self.skip+=1
            def handle_endtag(self,tag):
                if tag in ("script","style") and self.skip:
                    self.skip-=1
            def handle_data(self,data):
                if not self.skip and data.strip():
                    piece=data.strip()
                    self.used+=len(piece)+(1 if self.parts else 0)
                    if self.used>MAX_EXTRACTED_CHARS:
                        raise _ExtractionUnavailable("incomplete")
                    self.parts.append(piece)
        parser=TextParser()
        parser.feed(raw.decode("utf-8",errors="replace"))
        parser.close()
        text="\n".join(parser.parts)
    elif suffix==".docx":
        text=_docx_text(raw)
    elif suffix==".rtf":
        text=re.sub(r"\\[a-z]+-?\d* ?|[{}]", "", raw.decode("cp1251",errors="replace"))
    else:
        raise _ExtractionUnavailable("unsupported")
    if len(text)>MAX_EXTRACTED_CHARS:
        raise _ExtractionUnavailable("incomplete")
    if not text.strip():
        raise ValueError("Readable local text unavailable")
    return text

def t_case_documents_page(db,args):
    _args(args,("case_id","cursor","limit"))
    cid,case = _case(db,args)
    if case is None:
        return _error("case_unavailable","Дело недоступно.")
    from . import mcp_server as M
    roots = _roots(db,case)
    if not roots:
        return _error("documents_unavailable","Привяжите отдельную папку материалов к делу.")
    scope = _doc_scope(db,cid,roots,"files")
    file_scope = _doc_scope(db,cid,roots,"document")
    limit = _int(args,"limit",50,1,MAX_PAGE)
    after = None
    if args.get("cursor") is not None:
        after = _CURSORS.get(args["cursor"],scope)
        if after is None:
            return _error("invalid_cursor","Папка или курсор изменились; начните обход заново.")
    items, examined, excluded, last, incomplete, more = [],0,0,after,None,False
    try:
        for key,p,kind in _walk_entries(db,roots,after):
            if len(items) >= limit or examined >= MAX_EXAMINED:
                more = True
                break
            examined += 1
            last = key
            if kind == "directory":
                continue
            if kind != "file" or not M._inside_case_folders(db,p,roots):
                excluded += 1
                continue
            try:
                ident = _identity(p)
            except OSError:
                ident = None
            if ident is None:
                excluded += 1
                continue
            handle = _DOCUMENTS.put(file_scope,((p,ident),None))
            items.append({"document_id":handle,"name":p.name,"size":ident[2]})
    except _Incomplete as ex:
        incomplete = str(ex)
    # A safety cap or inaccessible directory is explicit: never indicate a
    # complete enumeration where a stable traversal cannot safely proceed.
    cursor = _CURSORS.put(scope,last) if more and last is not None and not incomplete else None
    return {"status":"incomplete" if incomplete else "ok","case_id":cid,"documents":items,
            "next_cursor":cursor,"examined":examined,"excluded":excluded,"incomplete_reason":incomplete,
            "note":_FILE_NOTE}


def t_read_case_document_page(db,args):
    _args(args,("case_id","document_id","offset","max_chars"))
    cid,case = _case(db,args)
    unavailable = {"status":"document_unavailable","note":"Документ недоступен или изменился; повторите перечень материалов."}
    if case is None:
        return unavailable
    roots = _roots(db,case)
    scope = _doc_scope(db,cid,roots,"document")
    handle = args.get("document_id")
    stored = _DOCUMENTS.get(handle,scope)
    if stored is None:
        return unavailable
    (p,ident),_ = stored
    from . import mcp_server as M
    offset = _int(args,"offset",0,0,2**31-1)
    limit = _int(args,"max_chars",MAX_TEXT_CHARS,1,MAX_TEXT_CHARS)
    try:
        safe = M._require_case_document(db,{"case_id":cid,"path":str(p)})
        if _identity(safe) != ident:
            return unavailable
        suffix = safe.suffix.lower()
        raw = _checked_bytes(safe,ident,_input_budget(suffix))
        body = _extract(raw,suffix)
        if _identity(safe) != ident or M._local_path(safe) is None:
            return unavailable
    except _ExtractionUnavailable as ex:
        return {"status":ex.status,"next_offset":None,
                "note":"Безопасное локальное извлечение текста этого документа недоступно или превышает установленный лимит."}
    except Exception:
        return unavailable
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    if not _DOCUMENTS.record_text_hash(handle,scope,digest):
        return unavailable
    if offset > len(body):
        return {"status":"invalid_offset","note":"Смещение вне текста документа."}
    end = min(offset+limit,len(body))
    return {"status":"ok","document_id":handle,"name":p.name,"offset":offset,"total_chars":len(body),
            "next_offset":end if end<len(body) else None,"text":body[offset:end],"text_sha256":digest}


_BINARY_MIME = {
    ".pdf":"application/pdf",".docx":"application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt":"text/plain",".md":"text/markdown",".rtf":"application/rtf",".html":"text/html",".htm":"text/html",
}


def _checked_chunk(p, ident, offset, limit):
    from . import mcp_server as M
    if M._local_path(p) is None or _identity(p) != ident:
        raise ValueError("Document unavailable")
    flags=os.O_RDONLY | getattr(os,"O_BINARY",0) | getattr(os,"O_NOFOLLOW",0) | getattr(os,"O_NONBLOCK",0)
    fd=os.open(p,flags)
    try:
        stream=os.fdopen(fd,"rb")
    except Exception:
        os.close(fd)
        raise
    with stream:
        if (_stat_identity(os.fstat(stream.fileno())) != ident
                or M._local_path(p) is None or _identity(p) != ident):
            raise ValueError("Document changed")
        stream.seek(offset)
        expected=min(limit,ident[2]-offset)
        raw=stream.read(expected)
        if (len(raw)!=expected or _stat_identity(os.fstat(stream.fileno()))!=ident
                or M._local_path(p) is None or _identity(p)!=ident):
            raise ValueError("Document changed")
    return raw


def t_read_case_document_bytes_page(db,args):
    """One explicitly selected local case document's bounded raw bytes."""
    _args(args,("case_id","document_id","offset","max_bytes"))
    cid,case=_case(db,args)
    unavailable={"status":"document_unavailable","note":"Документ недоступен или изменился; повторите перечень материалов."}
    if case is None:
        return unavailable
    roots=_roots(db,case)
    scope=_doc_scope(db,cid,roots,"document")
    handle=args.get("document_id")
    stored=_DOCUMENTS.get(handle,scope)
    if stored is None:
        return unavailable
    (p,ident),_ = stored
    offset=_int(args,"offset",0,0,40*1024*1024)
    limit=_int(args,"max_bytes",MAX_BINARY_CHUNK,1,MAX_BINARY_CHUNK)
    mime=_BINARY_MIME.get(p.suffix.lower())
    if mime is None:
        return {"status":"unsupported","next_offset":None}
    from . import mcp_server as M
    try:
        safe=M._require_case_document(db,{"case_id":cid,"path":str(p)})
        if _identity(safe)!=ident:
            return unavailable
        if offset>ident[2]:
            return {"status":"invalid_offset","next_offset":None}
        raw=_checked_chunk(safe,ident,offset,limit)
        if _identity(safe)!=ident or M._local_path(safe) is None or _DOCUMENTS.get(handle,scope) is None:
            return unavailable
    except Exception:
        return unavailable
    end=offset+len(raw)
    return {"status":"ok","document_id":handle,"name":p.name,"mime_type":mime,
            "encoding":"base64","offset":offset,"byte_count":len(raw),"total_bytes":ident[2],
            "next_offset":end if end<ident[2] else None,"eof":end==ident[2],
            "data_base64":base64.b64encode(raw).decode("ascii"),
            "chunk_sha256":hashlib.sha256(raw).hexdigest(),
            "note":"Блок байтов выбранного документа; сборка и открытие зависят от клиента MCP."}
