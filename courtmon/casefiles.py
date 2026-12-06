"""Материалы дела: извлечение текста из файлов папки дела и сведений программы для анализа моделью."""
import re
import zipfile
from datetime import datetime
from pathlib import Path

# bs4, lxml и pypdf загружаются при первом чтении файла соответствующего вида (план 2.3, Н15, W4-B)

SUPPORTED = {".docx", ".pdf", ".txt", ".md", ".html", ".htm", ".rtf", ".odt"}


def list_files(folder, limit=300):
    p = Path(folder)
    if not p.exists():
        return []
    files = [f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in SUPPORTED and not f.name.startswith("~$")]
    files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    return files[:limit]


def _docx(path):
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf8", errors="ignore")
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<w:tab/>", "\t", xml)
    return re.sub(r"<[^>]+>", "", xml)


def _odt(path):
    with zipfile.ZipFile(path) as z:
        xml = z.read("content.xml").decode("utf8", errors="ignore")
    xml = re.sub(r"</text:p>|</text:h>", "\n", xml)
    return re.sub(r"<[^>]+>", "", xml)


def _pdf(path):
    from pypdf import PdfReader
    r = PdfReader(str(path))
    return "\n".join((pg.extract_text() or "") for pg in r.pages)


def _rtf(path):
    t = path.read_bytes().decode("cp1251", errors="ignore")
    t = re.sub(r"\\'([0-9a-f]{2})", lambda m: bytes([int(m.group(1), 16)]).decode("cp1251", errors="ignore"), t)
    t = re.sub(r"\\par[d]?", "\n", t)
    return re.sub(r"\\[a-z]+-?\d* ?|[{}]", "", t)


def extract(path):
    """Текст файла; для сканов PDF без текстового слоя возвращается пустая строка."""
    path = Path(path)
    ext = path.suffix.lower()
    try:
        if ext == ".docx":
            t = _docx(path)
        elif ext == ".odt":
            t = _odt(path)
        elif ext == ".pdf":
            t = _pdf(path)
        elif ext in (".html", ".htm"):
            from bs4 import BeautifulSoup
            t = BeautifulSoup(path.read_bytes(), "lxml").get_text("\n")
        elif ext == ".rtf":
            t = _rtf(path)
        else:
            raw = path.read_bytes()
            try:
                t = raw.decode("utf-8")
            except UnicodeDecodeError:
                t = raw.decode("cp1251", errors="ignore")
    except Exception as ex:  # noqa
        return f"[не удалось прочитать файл: {ex}]"
    return re.sub(r"\n\s*\n+", "\n\n", t).strip()


def case_summary(db, c):
    """Сведения программы о деле и всей его цепочке (все инстанции): реквизиты, стороны, движение, акты."""
    from .chains import members
    ms, _ = members(db, c["id"])
    out = []
    for m in ms:
        out.append(f"=== {m['instance'] or 'Инстанция'}: {m['court_name'] or ''}, дело № {m['number'] or '—'} ===")
        for label, key in (("УИД", "uid"), ("Вид дела", "category"), ("Судья", "judge"), ("Доверитель", "client"),
                           ("Процессуальный статус доверителя", "status"), ("Стороны", "parties"),
                           ("Состояние", "state"), ("Дата поступления", "entry_date"),
                           ("Дата рассмотрения", "decision_date"), ("Ссылка на карточку", "url"), ("Примечания", "notes")):
            if m[key]:
                out.append(f"{label}: {m[key]}")
        evs = db.events(m["id"])
        if evs:
            out.append("Движение дела:")
            for e in evs:
                out.append(f"- {e['event_date']} {e['event_time'] or ''} {e['name']}" + (f" — {e['result']}" if e["result"] else ""))
    return "\n".join(out)


def acts_texts(db, c):
    from .chains import members
    ms, _ = members(db, c["id"])
    res = []
    for m in ms:
        for a in db.acts(m["id"]):
            p = Path(a["saved_path"] or "")
            if p.exists():
                res.append((f"Судебный акт: {a['name']} ({m['instance']}, дело {m['number']})", extract(p)))
    return res


def build_context(db, c, files, limit):
    """Собирает материалы в пределах limit символов: сведения программы, акты, затем выбранные файлы."""
    parts = [("Сведения о деле из программы мониторинга", case_summary(db, c))]
    parts += acts_texts(db, c)
    for f in files:
        parts.append((f"Файл из папки дела: {Path(f).name} (изменён {datetime.fromtimestamp(Path(f).stat().st_mtime):%d.%m.%Y})",
                      extract(f)))
    text, used, cut = "", [], []
    for title, body in parts:
        block = f"\n\n##### {title}\n{body}"
        if len(text) + len(block) <= limit:
            text += block; used.append(title)
        else:
            room = limit - len(text)
            if room > 2000:
                text += block[:room] + "\n[… текст сокращён из-за ограничения объёма …]"
                used.append(title + " (частично)")
            cut.append(title)
    return text.strip(), used, cut
