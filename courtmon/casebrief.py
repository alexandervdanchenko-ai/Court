"""Сводка по делу в Markdown («Анализ дела.md» в папке дела) и реестр проанализированных файлов.

При первом анализе материалов дела ИИ-помощник (или Claude Desktop) составляет одну сводку со всеми сведениями,
а программа записывает в конец файла реестр проанализированных файлов: путь, размер, дата изменения, результат
чтения. При следующем анализе помощник получает сводку и только новые или изменённые файлы — уже прочитанные
файлы повторно не анализируются. Реестр хранится в том же файле (таблица для человека и строка с данными для
программы), поэтому сводку можно открывать, читать и править в любом редакторе Markdown.
"""
import json
import re
from datetime import datetime
from pathlib import Path

BRIEF_NAME = "Анализ дела.md"
REG_HEAD = "## Реестр проанализированных файлов"
REG_RE = re.compile(r"<!--\s*courtmon-registry:\s*(\{.*?\})\s*-->", re.S)
TEXT_EXT = {".docx", ".doc", ".pdf", ".txt", ".md", ".html", ".htm", ".rtf", ".odt", ".xlsx", ".xls", ".csv", ".msg",
            ".eml", ".jpg", ".jpeg", ".png", ".tif", ".tiff"}
SKIP_DIRS = {"_Материалы_MD", ".git", "__pycache__"}
STATUS_TITLES = {"ok": "прочитан", "scan": "скан — текст не извлечён", "error": "не прочитан", "skip": "не относится к делу"}


def brief_path(c) -> Path:
    from .monitor import case_folder
    return case_folder(c) / BRIEF_NAME


def existing_brief(c):
    """Путь к сводке, если она уже есть (папка дела не создаётся)."""
    from .monitor import safe_name
    from .paths import cases_root
    own = (c["folder"] if "folder" in c.keys() else "") or ""
    folder = Path(own) if own and Path(own).exists() else \
        cases_root() / safe_name(c["client"] or "Без доверителя") / safe_name(c["number"] or c["uid"] or f"дело {c['id']}")
    p = folder / BRIEF_NAME
    return p if p.exists() else None


def _stamp(p: Path):
    st = p.stat()
    return st.st_size, datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")


def _key(folder: Path, p: Path) -> str:
    try:
        return str(p.resolve().relative_to(folder.resolve()))
    except ValueError:
        return str(p.resolve())


def materials(db, c):
    """Файлы дела: из папки дела (кроме сводки и служебных) и судебные акты, сохранённые программой в других папках."""
    from .monitor import case_folder
    folder = case_folder(c)
    out = {}
    for p in sorted(folder.rglob("*")):
        if not p.is_file() or p.name == BRIEF_NAME or p.name.startswith(("~$", ".")):
            continue
        if any(part in SKIP_DIRS for part in p.relative_to(folder).parts):
            continue
        if p.suffix.lower() in TEXT_EXT:
            out[_key(folder, p)] = p
    for r in db.conn.execute("SELECT saved_path FROM acts WHERE case_id = ? AND COALESCE(saved_path, '') != ''", (c["id"],)):
        p = Path(r["saved_path"])
        if p.exists():
            out.setdefault(_key(folder, p), p)
    return folder, out


def split(text):
    """(текст сводки без реестра, реестр {ключ: запись})."""
    text = text or ""
    m = REG_RE.search(text)
    reg = {}
    if m:
        try:
            reg = json.loads(m.group(1)).get("files", {})
        except ValueError:
            reg = {}
    i = text.find(REG_HEAD)
    if i >= 0:      # раздел реестра вырезается целиком; текст, дописанный после него, сохраняется
        tail = text[m.end():] if m and m.start() > i else ""
        text = text[:i].rstrip() + ("\n\n" + tail.strip() if tail.strip() else "")
    body = REG_RE.sub("", text).rstrip()
    return body, reg


def read(db, c):
    p = brief_path(c)
    if not p.exists():
        return p, "", {}
    body, reg = split(p.read_text(encoding="utf-8", errors="replace"))
    return p, body, reg


def status(db, c):
    """Состояние анализа: сводка, новые, изменённые, уже проанализированные и непрочитанные файлы."""
    p, body, reg = read(db, c)
    folder, files = materials(db, c)
    new, changed, done, unreadable = [], [], [], []
    for key, path in files.items():
        size, mtime = _stamp(path)
        r = reg.get(key)
        item = {"file": key, "path": str(path), "size": size, "modified": mtime}
        if r is None:
            new.append(item)
        elif r.get("size") != size or r.get("modified") != mtime:
            changed.append(dict(item, analyzed=r.get("analyzed")))
        elif r.get("status") in ("scan", "error"):
            unreadable.append(dict(item, status=STATUS_TITLES.get(r.get("status"), r.get("status"))))
        else:
            done.append(key)
    gone = [k for k in reg if k not in files]
    return {"brief_path": str(p), "brief_exists": p.exists(), "brief": body,
            "brief_updated": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M") if p.exists() else None,
            "to_analyze": new + changed, "new": len(new), "changed": len(changed), "already_analyzed": len(done),
            "unreadable": unreadable, "removed_from_folder": gone, "folder": str(folder)}


def registry_md(reg):
    rows = [REG_HEAD, "",
            "Файлы, сведения из которых учтены в сводке. При следующем анализе повторно читаются только новые и "
            "изменённые файлы. Служебная строка в конце файла — для программы, её не нужно править.", "",
            "| № | Файл | Размер, КБ | Изменён | Результат | Проанализирован |", "|---|---|---|---|---|---|"]
    for i, (k, r) in enumerate(sorted(reg.items(), key=lambda x: x[0].lower()), 1):
        rows.append(f"| {i} | {k.replace('|', '/')} | {max(1, (r.get('size') or 0) // 1024)} | {r.get('modified', '')} | "
                    f"{STATUS_TITLES.get(r.get('status'), r.get('status', ''))} | {r.get('analyzed', '')} |")
    data = json.dumps({"version": 1, "files": reg}, ensure_ascii=False, separators=(",", ":"))
    return "\n".join(rows) + f"\n\n<!-- courtmon-registry: {data} -->\n"


def save(db, c, markdown, analyzed=(), unreadable=(), skipped=()):
    """Записать сводку и пополнить реестр. analyzed / unreadable / skipped — пути файлов (как в status: «file»
    или полный путь). Возвращает путь к сводке и сведения о реестре."""
    p, _old_body, reg = read(db, c)
    folder, files = materials(db, c)
    by_path = {str(v.resolve()).lower(): k for k, v in files.items()}
    today = datetime.now().strftime("%Y-%m-%d %H:%M")
    unknown = []
    for status_, items in (("ok", analyzed), ("scan", unreadable), ("skip", skipped)):
        for f in items or ():
            key = f if f in files else by_path.get(str(Path(f).resolve()).lower()) if Path(f).is_absolute() else None
            if key is None:
                cand = [k for k in files if k.lower().endswith(str(f).replace("/", "\\").lower())
                        or k.lower().endswith(str(f).lower())]
                key = cand[0] if len(cand) == 1 else None
            if key is None:
                unknown.append(f)
                continue
            size, mtime = _stamp(files[key])
            reg[key] = {"size": size, "modified": mtime, "status": status_, "analyzed": today}
    body, _ = split(markdown)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body.rstrip() + "\n\n" + registry_md(reg), encoding="utf-8")
    return {"saved": str(p), "registry_files": len(reg), "not_found": unknown}
