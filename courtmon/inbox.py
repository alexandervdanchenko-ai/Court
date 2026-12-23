"""Папка «_ВХОДЯЩИЕ» привязанной папки дела: приём новых материалов, разбор по разделам и опись дела.

Устройство папки дела (стандарт, разделы создаются по мере надобности):
    _ВХОДЯЩИЕ\\                все новые материалы: судебные акты, скачанные программой, сканы, файлы доверителя
    _ОПИСЬ\\                   опись.json, «Опись дела.md», журналы разбора и сценарии отката
    00 Документы доверителя … 10 Расходы — разделы (перечень — в inbox_rules.json)

Судебные акты, скачанные программой, сохраняются во «_ВХОДЯЩИЕ» папки, привязанной к делу (если папка дела не
привязана — как прежде, в «Папку для дел\\Доверитель\\Номер дела»). Разбор переносит файлы из «_ВХОДЯЩИХ» в разделы
по правилам из inbox_rules.json (те же правила использует отдельный сценарий «Разобрать входящие.ps1»):
- уверенность не ниже порога (по умолчанию «medium») — файл переносится;
- ниже порога — остаётся во «Входящих», предложение записывается в «_ОПИСЬ\\Предложения по входящим.txt»;
- точная копия уже имеющегося в папке файла (тот же размер и SHA-256) — в «_ВХОДЯЩИЕ\\_Дубликаты (можно удалить)».
Ничего не удаляется и не перезаписывается (при совпадении имени добавляется « (2)»). Каждый разбор пишет журнал
и сценарий отката PowerShell. После переноса обновляются пути сохранённых судебных актов в базе и реестр
проанализированных файлов «Анализ дела.md», чтобы перенесённые файлы не анализировались повторно.

Опись (_ОПИСЬ\\опись.json) — по записи на файл: путь, размер, дата изменения, SHA-256, раздел, вид документа, дата
документа (из имени), краткое содержание и ключевые слова (их заполняет Claude инструментом set_inventory).
Хеш пересчитывается только у новых и изменённых файлов. По описи и текстам файлов программа строит индекс поиска
(fileindex.py) в рабочей папке программы — вне OneDrive.
"""
import hashlib
import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

RULES_FILE = Path(__file__).with_name("inbox_rules.json")
CONF_LEVEL = {"low": 0, "medium": 1, "high": 2}
OPIS_JSON = "опись.json"
OPIS_MD = "Опись дела.md"
PROPOSALS = "Предложения по входящим.txt"
SKIP_NAMES = re.compile(r"^(~\$|\.|desktop\.ini$|thumbs\.db$)", re.I)

_rules_cache = None


def rules():
    global _rules_cache
    if _rules_cache is None:
        data = json.loads(RULES_FILE.read_text(encoding="utf-8"))
        py = lambda rx: re.sub(r"\(\?<(?=[A-Za-z])", "(?P<", rx)     # именованные группы .NET → Python
        data["_prefix"] = re.compile(data["prefix"], re.I)
        data["_dates"] = [re.compile(py(x)) for x in data["dates"]]
        for r in data["rules"]:
            r["_start"] = re.compile(r["start"], re.I) if r.get("start") else None
            r["_pattern"] = re.compile(r["pattern"], re.I) if r.get("pattern") else None
            r["_ext"] = {e.lower() for e in r.get("ext") or []}
        _rules_cache = data
    return _rules_cache


def inbox_name():
    return rules()["inbox"]


def service_name():
    return rules()["service"]


def section_name(code):
    return rules()["sections"].get(code, "")


# ---------------------------------------------------------------- классификация
def norm_name(name: str) -> str:
    s = (name or "").lower().replace("ё", "е").replace("_", " ")
    return re.sub(r"\s+", " ", s).strip()


def strip_prefix(stem_norm: str) -> str:
    """«2026-10-09 решение …» → «решение …»; «дело 02-6633 2025. решение. документ» → «решение. документ»."""
    return rules()["_prefix"].sub("", stem_norm).strip(" .-")


def date_from_name(name: str):
    """Дата документа из имени файла (ГГГГ-ММ-ДД) или None."""
    for rx in rules()["_dates"]:
        for m in rx.finditer(name or ""):
            g = m.groupdict()
            y = g.get("y") or ("20" + g["yy"] if g.get("yy") else None)
            try:
                return datetime(int(y), int(g["m"]), int(g["d"])).strftime("%Y-%m-%d")
            except (TypeError, ValueError):
                continue
    return None


_ACT_TEXT = re.compile(r"р\s?е\s?ш\s?е\s?н\s?и\s?е|о\s?п\s?р\s?е\s?д\s?е\s?л\s?е\s?н\s?и\s?е|"
                       r"п\s?о\s?с\s?т\s?а\s?н\s?о\s?в\s?л\s?е\s?н\s?и\s?е|п\s?р\s?о\s?т\s?о\s?к\s?о\s?л", re.I)


def _match(rule, stem_norm, stripped, ext):
    if rule["_ext"] and ext not in rule["_ext"]:
        return False
    if rule["_start"] is not None and not rule["_start"].match(stripped):
        return False
    if rule["_pattern"] is not None and not rule["_pattern"].search(stem_norm):
        return False
    return bool(rule["_ext"] or rule["_start"] is not None or rule["_pattern"] is not None)


def classify(path, text=None, rep_surname=None):
    """Раздел для файла: {'section': код или '', 'folder': имя раздела, 'confidence', 'rule', 'why', 'date'}.
    text — начало текста файла (если известно): по нему распознаются судебные акты с неговорящим именем и
    собственные документы среди «отзывов и возражений» (подпись представителя доверителя)."""
    p = Path(path)
    ext = p.suffix.lower()
    stem_norm = norm_name(p.stem)
    stripped = strip_prefix(stem_norm)
    found = None
    for r in rules()["rules"]:
        if _match(r, stem_norm, stripped, ext):
            found = r
            break
    head = norm_name(text or "")[:1500]
    if found is None and head:
        if _ACT_TEXT.search(head[:400]) and re.search(r"именем\s+российской|суд\w*\s", head):
            found = {"name": "судебный акт (по тексту)", "section": "03", "confidence": "medium",
                     "why": "по тексту — судебный акт"}
    if found is None:
        return {"section": "", "folder": "", "confidence": "low", "rule": "", "why": "вид документа не распознан",
                "date": date_from_name(p.name)}
    section = found.get("section", "")
    why = found.get("why", "")
    if found.get("ours_to") and head and rep_surname and norm_name(rep_surname) in head:
        section, why = found["ours_to"], why.split(" (")[0] + " — подписаны нашим представителем"
    out = {"section": section, "folder": section_name(section) if section else "", "confidence": found["confidence"],
           "rule": found["name"], "why": why, "date": date_from_name(p.name)}
    if found.get("dated") and section:
        out["dated"] = True
    return out


# ---------------------------------------------------------------- файлы и хеши
def sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def walk_files(folder: Path, include_inbox=True):
    """Файлы папки дела (без служебной «_ОПИСЬ», без временных файлов Word); с include_inbox=False — и без «Входящих»."""
    skip = {service_name().lower()} | ({inbox_name().lower()} if not include_inbox else set())
    for cur, dirs, files in os.walk(folder):
        rel = Path(cur).relative_to(folder)
        if rel.parts and rel.parts[0].lower() in skip:
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in files:
            if not SKIP_NAMES.match(f):
                yield Path(cur) / f


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    n = 2
    while True:
        cand = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not cand.exists():
            return cand
        n += 1


def _head_text(path: Path, limit=3000):
    if path.suffix.lower() not in {".docx", ".pdf", ".txt", ".md", ".html", ".htm", ".rtf", ".odt"}:
        return ""
    try:
        if path.stat().st_size > 30_000_000:
            return ""
        from .casefiles import extract
        t = extract(path)
        return "" if t.startswith("[не удалось") else t[:limit]
    except Exception:  # noqa — текст лишь уточняет классификацию
        return ""


# ---------------------------------------------------------------- разбор
def plan(folder, threshold="medium", rep_surname=None, read_text=True):
    """План разбора «_ВХОДЯЩИХ» папки дела без изменений на диске:
    {'moves': [{src, dst, section, confidence, rule, why}], 'stay': [...], 'duplicates': [{src, dst, same_as}]}."""
    folder = Path(folder)
    inbox = folder / inbox_name()
    res = {"folder": str(folder), "moves": [], "stay": [], "duplicates": []}
    if not inbox.is_dir():
        return res
    dup_dir = inbox / rules()["duplicates"]
    incoming = [p for p in walk_files(inbox) if dup_dir not in p.parents]
    if not incoming:
        return res
    sizes = {}
    for p in walk_files(folder, include_inbox=False):
        try:
            sizes.setdefault(p.stat().st_size, []).append(p)
        except OSError:
            continue
    hashes = {}

    def same_file(p):
        try:
            cands = sizes.get(p.stat().st_size) or []
        except OSError:
            return None
        if not cands:
            return None
        h = sha256(p)
        for q in cands:
            if q not in hashes:
                try:
                    hashes[q] = sha256(q)
                except OSError:
                    hashes[q] = None
            if hashes[q] == h:
                return q
        return None

    level = CONF_LEVEL.get(threshold, 1)
    taken = set()
    for p in sorted(incoming):
        twin = same_file(p)
        if twin is not None:
            res["duplicates"].append({"src": str(p), "dst": str(_unique(dup_dir / p.name)), "same_as": str(twin)})
            continue
        cl = classify(p, _head_text(p) if read_text else None, rep_surname)
        item = {"src": str(p), "rel": str(p.relative_to(inbox)), "section": cl["section"], "folder": cl["folder"],
                "confidence": cl["confidence"], "rule": cl["rule"], "why": cl["why"]}
        if not cl["section"] or CONF_LEVEL[cl["confidence"]] < level:
            if cl["section"]:
                item["suggest"] = cl["folder"]
            res["stay"].append(item)
            continue
        target = folder / cl["folder"]
        if cl.get("dated"):
            d = cl["date"] or datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d")
            target = target / d
        # вложенная структура «Входящих» (папка, принесённая целиком) сохраняется внутри раздела
        sub = p.relative_to(inbox).parent
        dst = target / sub / p.name
        n = 2
        while dst.exists() or str(dst).lower() in taken:
            dst = (target / sub / f"{p.stem} ({n}){p.suffix}"); n += 1
        taken.add(str(dst).lower())
        item["dst"] = str(dst)
        res["moves"].append(item)
    return res


def _ps_quote(s):
    return "'" + str(s).replace("'", "''") + "'"


def _write_rollback(service: Path, stamp, done):
    lines = ["# Откат разбора «_ВХОДЯЩИХ» от " + stamp.replace("_", " "),
             "# Запуск: правая кнопка мыши → «Выполнить с помощью PowerShell».",
             "$ErrorActionPreference = 'Continue'"]
    for src, dst in reversed(done):
        lines.append(f"if (Test-Path -LiteralPath {_ps_quote(dst)}) {{ "
                     f"New-Item -ItemType Directory -Force -Path (Split-Path -LiteralPath {_ps_quote(src)}) | Out-Null; "
                     f"Move-Item -LiteralPath {_ps_quote(dst)} -Destination {_ps_quote(src)} }}")
    lines.append("Write-Host 'Готово: файлы возвращены во «_ВХОДЯЩИЕ».'")
    p = service / f"_Откатить разбор {stamp}.ps1"
    p.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8-sig", newline="")     # с BOM — для Windows PowerShell 5.1
    return p


def _write_proposals(service: Path, folder: Path, stay):
    p = service / PROPOSALS
    if not stay:
        if p.exists():
            p.unlink()
        return None
    rows = []
    for s in stay:
        rows.append(f"• {s['rel']}\r\n    {('предлагается: ' + s['suggest'] + '; ') if s.get('suggest') else ''}"
                    f"основание: {s['why']}" + (f" (уверенность: {s['confidence']})" if s.get("suggest") else ""))
    body = "\r\n".join(rows) + "\r\n"
    if p.exists():
        try:
            if p.read_text(encoding="utf-8-sig").split("\n", 2)[-1].replace("\r\n", "\n") == body.replace("\r\n", "\n"):
                return p                          # перечень не изменился
        except OSError:
            pass
    service.mkdir(exist_ok=True)
    head = (f"Файлы, оставленные во «{inbox_name()}» ({datetime.now():%d.%m.%Y %H:%M}). Перенесите их вручную "
            "или уточните правила разбора.")
    p.write_text(head + "\r\n\r\n" + body, encoding="utf-8-sig", newline="")
    return p


def apply_plan(pl, db=None):
    """Выполнить план: перенос, журнал, сценарий отката, обновление путей актов и реестра сводки, опись."""
    folder = Path(pl["folder"])
    service = folder / service_name()
    moves = [(m["src"], m["dst"], m) for m in pl["moves"]] + [(d["src"], d["dst"], d) for d in pl["duplicates"]]
    stamp = datetime.now().strftime("%Y-%m-%d %H.%M.%S")
    done, errors, n_dup = [], [], 0
    for src, dst, m in moves:
        try:
            Path(dst).parent.mkdir(parents=True, exist_ok=True)
            real = _unique(Path(dst))
            shutil.move(src, real)
            done.append((src, str(real)))
            n_dup += 1 if "same_as" in m else 0
        except OSError as ex:
            errors.append(f"{src}: {ex}")
    res = {"folder": str(folder), "moved": len(done) - n_dup, "duplicates": n_dup,
           "left_in_inbox": len(pl["stay"]), "errors": errors}
    if done or errors:
        service.mkdir(exist_ok=True)
    if done:
        j = service / f"Журнал разбора {stamp}.txt"
        rows = [f"Разбор «{inbox_name()}» папки {folder}", f"Время: {stamp.replace('.', ':', 2)}", ""]
        info = {m["src"]: m for _s, _d, m in moves}
        for src, dst in done:
            m = info.get(src, {})
            rows.append(f"{Path(src).relative_to(folder)}  →  {Path(dst).relative_to(folder)}"
                        f"   [{m.get('rule') or 'дубликат'}; {m.get('confidence', '')}]")
        if errors:
            rows += ["", "Ошибки:"] + errors
        j.write_text("\r\n".join(rows) + "\r\n", encoding="utf-8-sig", newline="")
        res["journal"] = str(j)
        res["rollback"] = str(_write_rollback(service, stamp, done))
        if db is not None:
            res["acts_updated"] = update_act_paths(db, done)
        rename_in_brief(folder, done)
    prop = _write_proposals(service, folder, pl["stay"])
    if prop:
        res["proposals"] = str(prop)
    res["stay"] = [{"file": s["rel"], "suggest": s.get("suggest", ""), "why": s["why"]} for s in pl["stay"]]
    if done:
        try:
            inventory(folder)
        except OSError as ex:
            res["errors"].append(f"опись: {ex}")
    return res


def update_act_paths(db, done):
    n = 0
    for src, dst in done:
        for table in ("acts", "arb_acts"):
            cur = db.conn.execute(f"UPDATE {table} SET saved_path = ? WHERE saved_path = ? OR LOWER(saved_path) = LOWER(?)",
                                  (dst, src, src))
            n += cur.rowcount
    if n:
        db.conn.commit()
    return n


def rename_in_brief(folder: Path, done):
    """Ключи реестра «Анализ дела.md» (пути относительно папки дела) — на новые места файлов."""
    from . import casebrief as CB
    p = folder / CB.BRIEF_NAME
    if not p.exists():
        return 0
    text = p.read_text(encoding="utf-8", errors="replace")
    body, reg = CB.split(text)
    if not reg:
        return 0
    n = 0
    for src, dst in done:
        try:
            old = str(Path(src).resolve().relative_to(folder.resolve()))
            new = str(Path(dst).resolve().relative_to(folder.resolve()))
        except ValueError:
            continue
        for k in list(reg):
            if k.lower() == old.lower():
                reg[new] = reg.pop(k); n += 1
    if n:
        p.write_text(body.rstrip() + "\n\n" + CB.registry_md(reg), encoding="utf-8")
    return n


def has_incoming(folder):
    inbox = Path(folder) / inbox_name()
    if not inbox.is_dir():
        return False
    dup = rules()["duplicates"].lower()
    for p in walk_files(inbox):
        if dup not in (x.lower() for x in p.relative_to(inbox).parts[:-1]):
            return True
    return False


LOCK_NAME = "_идёт разбор.lock"
LOCK_TTL = 900


def _lock(folder: Path):
    """Папки дел в OneDrive видят все компьютеры: разбор одной папки одновременно на двух компьютерах привёл бы
    к копиям файлов. Блокировка — файл в «_ОПИСЬ» с именем компьютера; устаревшая (15 минут) не учитывается."""
    import socket
    import time
    service = folder / service_name()
    service.mkdir(exist_ok=True)
    p = service / LOCK_NAME
    me = socket.gethostname()
    if p.exists():
        try:
            owner = p.read_text(encoding="utf-8").strip()
            fresh = time.time() - p.stat().st_mtime < LOCK_TTL
        except OSError:
            owner, fresh = "", False
        if fresh and owner and owner != me:
            return None
    p.write_text(me, encoding="utf-8")
    return p


def sort_folder(folder, db=None, threshold=None, dry_run=False, rep_surname=None):
    """Разобрать «_ВХОДЯЩИЕ» папки дела (dry_run — только показать план)."""
    folder = Path(folder)
    empty = {"folder": str(folder), "moved": 0, "duplicates": 0, "left_in_inbox": 0, "errors": []}
    if not has_incoming(folder):
        return dict(empty, dry_run=True, moves=[], stay=[]) if dry_run else empty
    if threshold is None and db is not None:
        threshold = db.get_setting("inbox_threshold", "medium") or "medium"
    if rep_surname is None and db is not None:
        rep_surname = ((db.get_setting("rep_name", "") or "").split() or [""])[0]
    pl = plan(folder, threshold or "medium", rep_surname)
    if dry_run:
        return {"folder": str(folder), "dry_run": True,
                "moves": [{"file": m["rel"], "to": str(Path(m["dst"]).relative_to(folder)), "rule": m["rule"],
                           "confidence": m["confidence"]} for m in pl["moves"]],
                "duplicates": [{"file": Path(d["src"]).name, "same_as": str(Path(d["same_as"]).relative_to(folder))}
                               for d in pl["duplicates"]],
                "stay": [{"file": s["rel"], "suggest": s.get("suggest", ""), "why": s["why"]} for s in pl["stay"]]}
    if not pl["moves"] and not pl["duplicates"]:
        # переносить нечего: обновляется только перечень предложений (и лишь при изменении — без лишней синхронизации)
        prop = _write_proposals(folder / service_name(), folder, pl["stay"])
        return dict(empty, left_in_inbox=len(pl["stay"]), proposals=str(prop) if prop else None,
                    stay=[{"file": x["rel"], "suggest": x.get("suggest", ""), "why": x["why"]} for x in pl["stay"]])
    lock = _lock(folder)
    if lock is None:
        return dict(empty, busy=True, note="папку сейчас разбирает другой компьютер")
    try:
        return apply_plan(pl, db)
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- привязанная папка дела
def own_folder(c):
    """Папка, привязанная к делу пользователем (существующая), или None."""
    own = (c["folder"] if "folder" in c.keys() else "") or ""
    return Path(own) if own and Path(own).is_dir() else None


def acts_dir(db, c) -> Path:
    """Куда сохранять скачанные программой документы: «_ВХОДЯЩИЕ» привязанной папки или папка дела."""
    from .monitor import case_folder
    own = own_folder(c)
    if own is not None and (db.get_setting("acts_to_inbox", "1") or "1") == "1":
        p = own / inbox_name()
        p.mkdir(exist_ok=True)
        return p
    return case_folder(c)


def case_folders(db, c):
    """Все существующие папки дела (к одному делу можно привязать несколько; основная - первой)."""
    out = []
    for fp in db.case_folder_paths(c["id"]):
        p = Path(fp) if fp and Path(fp).is_dir() else None
        if p is not None:
            out.append(p)
    return out


def bound_folders(db, case_ids=None, active_only=True):
    """Привязанные папки дел - все, у одного дела их может быть несколько (без повторов): {путь: [case_id, …]}."""
    out = {}
    for c in db.cases():
        if case_ids is not None and c["id"] not in case_ids:
            continue
        if active_only and (c["state"] or "") in ("Архив", "Завершено"):
            continue
        for p in case_folders(db, c):
            key = os.path.normcase(str(p.resolve()))
            entry = out.setdefault(key, {"path": p, "cases": []})
            if c["id"] not in entry["cases"]:
                entry["cases"].append(c["id"])
    return {v["path"]: v["cases"] for v in out.values()}


def sort_all(db, case_ids=None, dry_run=False):
    """Разбор «Входящих» всех привязанных папок (или папок указанных дел)."""
    out = []
    for folder, ids in bound_folders(db, case_ids).items():
        if not (folder / inbox_name()).is_dir():
            continue
        try:
            r = sort_folder(folder, db, dry_run=dry_run)
        except OSError as ex:
            r = {"folder": str(folder), "errors": [str(ex)]}
        r["case_ids"] = ids
        if dry_run or r.get("moved") or r.get("duplicates") or r.get("left_in_inbox") or r.get("errors"):
            out.append(r)
    return out


def relocate_acts(db):
    """Судебные акты, файлы которых перенесены внутри привязанной папки дела (вручную или сценарием разбора без
    программы), находятся по имени файла и размеру; путь в базе обновляется. Возвращает число обновлённых актов."""
    n = 0
    for c in db.cases():
        folders = case_folders(db, c)
        if not folders:
            continue
        lost = [r for r in db.acts(c["id"]) if r["saved_path"] and not Path(r["saved_path"]).exists()]
        if not lost:
            continue
        names = {}
        for own in folders:
            for p in walk_files(own):
                names.setdefault(p.name.lower(), []).append(p)
        for r in lost:
            cands = names.get(Path(r["saved_path"]).name.lower(), [])
            if len(cands) == 1:
                db.conn.execute("UPDATE acts SET saved_path = ? WHERE id = ?", (str(cands[0]), r["id"]))
                n += 1
    if n:
        db.conn.commit()
    return n


# ---------------------------------------------------------------- опись
def _load_opis(service: Path):
    p = service / OPIS_JSON
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8")).get("files", {})
        except ValueError:
            return {}
    return {}


def _section_of(rel: Path):
    first = rel.parts[0] if len(rel.parts) > 1 else ""
    for code, name in rules()["sections"].items():
        if first.lower() == name.lower():
            return name
    return first


def inventory(folder, hash_limit_mb=300):
    """Обновить опись папки дела: новые и изменённые файлы — с хешем, удалённые — исключаются; краткое содержание
    и ключевые слова сохраняются (по хешу — и для перенесённых файлов). Возвращает {путь: запись}."""
    folder = Path(folder)
    service = folder / service_name()
    old = _load_opis(service)
    by_hash = {v.get("sha256"): v for v in old.values() if v.get("sha256")}
    new = {}
    for p in walk_files(folder):
        rel = p.relative_to(folder)
        key = str(rel).replace("\\", "/")
        try:
            st = p.stat()
        except OSError:
            continue
        mtime = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
        prev = old.get(key)
        if prev and prev.get("size") == st.st_size and prev.get("modified") == mtime:
            new[key] = prev
            continue
        rec = {"size": st.st_size, "modified": mtime}
        if hash_limit_mb is None or st.st_size <= hash_limit_mb * 1024 * 1024:
            try:
                rec["sha256"] = sha256(p)
            except OSError:
                pass
        cl = classify(p)
        rec["section"] = _section_of(rel)
        rec["kind"] = cl["rule"]
        if cl["date"]:
            rec["date"] = cl["date"]
        twin = by_hash.get(rec.get("sha256"))     # тот же файл, перенесённый в другой раздел
        for k in ("summary", "keywords", "author", "date"):
            if twin and twin.get(k) and not rec.get(k):
                rec[k] = twin[k]
        new[key] = rec
    if new or service.exists():
        service.mkdir(exist_ok=True)
        (service / OPIS_JSON).write_text(json.dumps({"version": 1, "updated": datetime.now().strftime("%Y-%m-%d %H:%M"),
                                                     "files": new}, ensure_ascii=False, indent=1), encoding="utf-8")
        (service / OPIS_MD).write_text(opis_md(folder, new), encoding="utf-8")
    return new


def opis_md(folder: Path, files):
    rows = [f"# Опись дела", "", f"Папка: {folder}", f"Обновлено: {datetime.now():%d.%m.%Y %H:%M}. Файлов: {len(files)}.",
            "", "Опись ведёт программа «Мониторинг судебных дел»; краткое содержание заполняет Claude. "
            "Служебные данные — в «опись.json».", ""]
    groups = {}
    for k, v in files.items():
        groups.setdefault(v.get("section") or "(корень папки)", []).append((k, v))
    for g in sorted(groups, key=lambda s: (s == inbox_name(), s.lower())):
        rows += [f"## {g}", "", "| № | Дата | Файл | Вид | Содержание |", "|---|---|---|---|---|"]
        items = sorted(groups[g], key=lambda x: (x[1].get("date") or x[1].get("modified") or "", x[0].lower()))
        for i, (k, v) in enumerate(items, 1):
            rows.append(f"| {i} | {v.get('date') or v.get('modified', '')[:10]} | {k.replace('|', '/')} | "
                        f"{v.get('kind') or ''} | {(v.get('summary') or '').replace('|', '/')} |")
        rows.append("")
    return "\n".join(rows)


def set_inventory(folder, items):
    """Дополнить опись сведениями о файлах: items — [{file, summary?, keywords?, date?, author?, kind?}]."""
    folder = Path(folder)
    files = inventory(folder)
    unknown, done = [], 0
    for it in items or []:
        f = str(it.get("file") or "").replace("\\", "/")
        key = f if f in files else None
        if key is None and Path(f).is_absolute():
            try:
                key = str(Path(f).resolve().relative_to(folder.resolve())).replace("\\", "/")
            except ValueError:
                key = None
        if key is None:
            cand = [k for k in files if k.lower().endswith(f.lower())]
            key = cand[0] if len(cand) == 1 else None
        if key is None or key not in files:
            unknown.append(it.get("file")); continue
        for k in ("summary", "keywords", "date", "author", "kind"):
            if it.get(k) not in (None, ""):
                files[key][k] = it[k]
        done += 1
    service = folder / service_name()
    service.mkdir(exist_ok=True)
    (service / OPIS_JSON).write_text(json.dumps({"version": 1, "updated": datetime.now().strftime("%Y-%m-%d %H:%M"),
                                                 "files": files}, ensure_ascii=False, indent=1), encoding="utf-8")
    (service / OPIS_MD).write_text(opis_md(folder, files), encoding="utf-8")
    return {"updated": done, "not_found": unknown, "opis": str(service / OPIS_MD)}
