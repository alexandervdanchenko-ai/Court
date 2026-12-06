"""Сводные сведения по делу во всех инстанциях (объединение по УИД и по цепочке дела) и сводный отчёт.

Объединяются все производства: дела с тем же УИД, дела, связанные по номеру дела первой инстанции или вручную
(см. chains.py). По каждому производству — все сведения карточки с сайта суда (включая вкладки «Рассмотрение
в нижестоящем суде», «Обжалование», «Исполнительные листы»), стороны, полное движение, судебные акты, сроки,
обращения через ГАС «Правосудие» и журнал изменений. Общая хронология сводит события всех инстанций в один ряд.
Сводный отчёт (Word) дополнительно включает тексты сохранённых судебных актов.
"""
import html
import json
import re
from datetime import datetime
from pathlib import Path

from . import chains as CH
from . import deadlines as DL
from .kartoteki import normalize_uid

# bs4, lxml, python-docx и monitor (а с ним requests) загружаются при первом использовании (план 2.3, Н15, W4-B)

INST_ORDER = {"Первая инстанция": 1, "Апелляция": 2, "Кассация": 3, "Верховный Суд РФ": 4, "Конституционный Суд РФ": 5}


def _d(s):
    return DL.parse_date(s)


def _event_key(ev):
    d = _d(ev["event_date"])
    return (d.isoformat() if d else "9999", ev["event_time"] or "")


def collect(db, case_id):
    """Все сведения по делу во всех инстанциях."""
    ms, basis = CH.members(db, case_id)
    uids = sorted({normalize_uid(m["uid"]) for m in ms if m["uid"]})
    # дела с тем же УИД, не вошедшие в цепочку (например, разорванная вручную связь), тоже показываются
    if uids:
        ids = {m["id"] for m in ms}
        for c in db.cases():
            if c["id"] not in ids and c["uid"] and normalize_uid(c["uid"]) in uids:
                ms.append(c)
    ms.sort(key=lambda c: (INST_ORDER.get(c["instance"] or "", 1), c["entry_date"] and _d(c["entry_date"]) or datetime.min.date(), c["id"]))
    procs = []
    for c in ms:
        try:
            snap = json.loads(c["site_snapshot"] or "{}")
        except (ValueError, TypeError):
            snap = {}
        evs = db.events(c["id"])
        gas_rows = db.conn.execute("SELECT * FROM gas_appeals WHERE case_id = ? ORDER BY id", (c["id"],)).fetchall()
        procs.append({
            "case": c, "basis": CH.BASIS.get(basis.get(c["id"]), "") if len(ms) > 1 else "",
            "info": snap.get("info", {}), "parties": [tuple(p) for p in snap.get("parties", [])],
            "events": evs, "acts": db.acts(c["id"]),
            "deadlines": db.conn.execute("SELECT * FROM deadlines WHERE case_id = ? ORDER BY due_date", (c["id"],)).fetchall(),
            "gas": gas_rows,
            "changes": db.conn.execute("SELECT * FROM changes WHERE case_id = ? ORDER BY id DESC LIMIT 40", (c["id"],)).fetchall(),
            "last_hearing": last_hearing(evs),
        })
    chrono = []
    for p in procs:
        for ev in p["events"]:
            chrono.append((_event_key(ev), p["case"], ev))
        for g in p["gas"]:
            gd = _d(g["reg_date"])
            chrono.append(((gd.isoformat() if gd else "9999", (g["reg_date"] or "")[11:]), p["case"],
                           {"event_date": (g["reg_date"] or "")[:10], "event_time": (g["reg_date"] or "")[11:16],
                            "name": f"ГАС «Правосудие»: подано — {g['kind']} (№ {g['number']})", "result": g["status"]}))
    chrono.sort(key=lambda x: x[0])
    base = next((m for m in ms if m["id"] == case_id), ms[0])
    return {"uids": uids, "procs": procs, "chrono": chrono, "base": base,
            "client": next((m["client"] for m in ms if m["client"]), ""),
            "parties": next((m["parties"] for m in ms if m["parties"]), "")}


def last_hearing(events, now=None):
    """Последнее прошедшее заседание: (datetime, событие) или None."""
    now = now or datetime.now()
    from .monitor import HEARING_RE
    best = None
    for ev in events:
        if not HEARING_RE.search(ev["name"] or ""):
            continue
        try:
            dt = datetime.strptime(f"{ev['event_date']} {ev['event_time'] or '00:00'}", "%d.%m.%Y %H:%M")
        except ValueError:
            continue
        if dt <= now and (best is None or dt > best[0]):
            best = (dt, ev)
    return best


def last_hearings(db, now=None):
    """case_id -> дата и время последнего прошедшего заседания (для реестра), одним запросом."""
    now = now or datetime.now()
    from .monitor import HEARING_RE
    out = {}
    for r in db.conn.execute("SELECT case_id, name, event_date, event_time FROM events WHERE COALESCE(removed, 0) = 0"):
        if not HEARING_RE.search(r["name"] or ""):
            continue
        try:
            dt = datetime.strptime(f"{r['event_date']} {r['event_time'] or '00:00'}", "%d.%m.%Y %H:%M")
        except (ValueError, TypeError):
            continue
        if dt <= now and (r["case_id"] not in out or dt > out[r["case_id"]]):
            out[r["case_id"]] = dt
    return out


def _title(c):
    num = (c["number"] or c["uid"] or "без номера").split("~")[0].strip()
    return f"{c['instance'] or 'Инстанция не указана'}: № {num} — {c['court_name'] or 'суд не указан'}"


# ---------- показ в программе (HTML) ----------
CSS = """<style>
body { font-family: 'Segoe UI', Arial; font-size: 10pt; }
h2 { font-size: 13pt; margin: 6px 0; } h3 { font-size: 11pt; margin: 14px 0 4px 0; border-bottom: 1px solid #999; }
table { border-collapse: collapse; } td, th { border: 1px solid #bbb; padding: 2px 5px; vertical-align: top; }
th { background: #e8e8e8; } .muted { color: #666; } .inst { font-weight: bold; }
</style>"""


def _e(s):
    return html.escape(str(s or ""))


def to_html(d):
    procs = d["procs"]
    out = [CSS, f"<h2>Дело во всех инстанциях{': УИД ' + _e(', '.join(d['uids'])) if d['uids'] else ''}</h2>"]
    if d["client"]:
        out.append(f"<div>Доверитель: <b>{_e(d['client'])}</b></div>")
    if d["parties"]:
        out.append(f"<div class='muted'>{_e(d['parties'])}</div>")
    out.append("<h3>Производства</h3><table width='100%' cellspacing='0'><tr><th>Инстанция</th><th>Суд, номер</th><th>Поступило</th><th>Рассмотрено</th>"
               "<th>Результат</th><th>Судья</th><th>Заседание</th><th>Состояние</th></tr>")
    for p in procs:
        c = p["case"]
        hearing = ""
        if c["next_hearing"]:
            hearing = "назначено " + _e(DL.fmt(_d(c["next_hearing"][:10])) + c["next_hearing"][10:])
        elif p["last_hearing"]:
            hearing = "последнее " + _e(p["last_hearing"][0].strftime("%d.%m.%Y %H:%M"))
        link = f"<a href='{_e(c['url'])}'>№ {_e((c['number'] or '').split('~')[0].strip() or c['uid'])}</a>" if c["url"] else _e(c["number"])
        out.append(f"<tr><td class='inst'>{_e(c['instance'])}</td><td>{_e(c['court_name'])}<br>{link}"
                   + (f"<br><span class='muted'>связь: {_e(p['basis'])}</span>" if p["basis"] else "")
                   + f"</td><td>{_e(c['entry_date'])}</td><td>{_e(c['decision_date'])}</td><td>{_e(c['result'])}</td>"
                   f"<td>{_e(c['judge'])}</td><td>{hearing}</td><td>{_e(c['state'])}</td></tr>")
    out.append("</table>")
    # общая хронология
    out.append("<h3>Общая хронология всех инстанций</h3><table width='100%' cellspacing='0'><tr><th>Дата</th><th>Инстанция</th><th>Событие</th><th>Результат, основание</th></tr>")
    for _k, c, ev in d["chrono"]:
        out.append(f"<tr><td>{_e(ev['event_date'])} {_e(ev['event_time'])}</td><td>{_e(c['instance'])}</td>"
                   f"<td>{_e(ev['name'])}</td><td>{_e(ev['result'])}</td></tr>")
    out.append("</table>")
    # по каждому производству
    for p in procs:
        c = p["case"]
        out.append(f"<h3>{_e(_title(c))}</h3>")
        if c["url"]:
            out.append(f"<div><a href='{_e(c['url'])}'>Карточка дела на сайте суда</a></div>")
        if p["info"]:
            out.append("<table width='100%' cellspacing='0'>" + "".join(f"<tr><td class='muted' width='35%'>{_e(k)}</td><td>{_e(v)}</td></tr>" for k, v in p["info"].items()) + "</table>")
        if p["parties"]:
            out.append("<p><b>Участники:</b><br>" + "<br>".join(f"{_e(r.capitalize())}: {_e(n)}" for r, n in p["parties"]) + "</p>")
        if p["acts"]:
            out.append("<p><b>Судебные акты:</b><br>" + "<br>".join(
                (f"<a href='{_e(Path(a['saved_path']).as_uri())}'>{_e(a['name'])}</a>" if a["saved_path"] and Path(a["saved_path"]).exists()
                 else _e(a["name"])) + f" <span class='muted'>({_e((a['detected_at'] or '')[:10])})</span>" for a in p["acts"]) + "</p>")
        if p["deadlines"]:
            out.append("<p><b>Сроки:</b><br>" + "<br>".join(
                f"{_e(x['title'])} — до {_e(DL.fmt(_d(x['due_date'])))}" + (" (выполнено)" if x["done"] else "")
                + (f" <span class='muted'>{_e(x['basis'])}</span>" if x["basis"] else "") for x in p["deadlines"]) + "</p>")
        for g in p["gas"]:
            out.append(f"<p><b>ГАС «Правосудие»:</b> № {_e(g['number'])} от {_e(g['reg_date'])} — {_e(g['kind'])}: "
                       f"<b>{_e(g['status'])}</b></p>")
        if p["events"]:
            out.append("<table width='100%' cellspacing='0'><tr><th>Дата</th><th>Время</th><th>Событие</th><th>Результат, основание</th></tr>" + "".join(
                f"<tr><td>{_e(ev['event_date'])}</td><td>{_e(ev['event_time'])}</td><td>{_e(ev['name'])}</td>"
                f"<td>{_e(ev['result'])}</td></tr>" for ev in p["events"]) + "</table>")
        if not (p["info"] or p["events"]):
            out.append("<p class='muted'>Сведения с сайта суда ещё не загружены — выполните проверку дела.</p>")
    return "".join(out)


# ---------- сводный отчёт (Word) ----------
def act_text(path):
    try:
        raw = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(raw, "lxml")
    for t in soup(["script", "style"]):
        t.decompose()
    text = soup.get_text("\n", strip=True)
    return re.sub(r"\n{3,}", "\n\n", text)


def to_docx(d, path, include_acts=True):
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt
    from .docgen import _page_number
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin, sec.right_margin, sec.top_margin, sec.bottom_margin = Mm(20), Mm(10), Mm(20), Mm(20)
    st = doc.styles["Normal"]
    st.font.name = "Times New Roman"; st.font.size = Pt(12)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
    st.paragraph_format.space_after = Pt(2)
    for name in ("Heading 1", "Heading 2", "Heading 3"):
        hs = doc.styles[name]; hs.font.name = "Times New Roman"; hs.font.color.rgb = None
        hs.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
    _page_number(sec)

    def table(headers, rows, widths=None):
        t = doc.add_table(rows=1, cols=len(headers))
        t.style = "Table Grid"
        for i, h in enumerate(headers):
            cell = t.rows[0].cells[i]; cell.text = h
            for r in cell.paragraphs[0].runs:
                r.bold = True; r.font.size = Pt(10)
        for row in rows:
            cells = t.add_row().cells
            for i, v in enumerate(row):
                cells[i].text = str(v or "")
                for pp in cells[i].paragraphs:
                    for r in pp.runs:
                        r.font.size = Pt(10)
        if widths:
            for row in t.rows:
                for i, w in enumerate(widths):
                    row.cells[i].width = Mm(w)
        return t

    t = doc.add_paragraph(); t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = t.add_run("СВОДНЫЙ ОТЧЁТ ПО ДЕЛУ ВО ВСЕХ ИНСТАНЦИЯХ"); r.bold = True; r.font.size = Pt(14)
    if d["uids"]:
        p = doc.add_paragraph(f"УИД: {', '.join(d['uids'])}"); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p = doc.add_paragraph(f"Составлен {datetime.now():%d.%m.%Y %H:%M} по сведениям сайтов судов, сохранённым программой "
                          "«Мониторинг судебных дел»."); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if d["client"]:
        doc.add_paragraph(f"Доверитель: {d['client']}")
    if d["parties"]:
        doc.add_paragraph(f"Стороны: {d['parties']}")

    doc.add_heading("1. Производства", level=2)
    table(["Инстанция", "Суд, номер дела", "Поступило", "Рассмотрено", "Результат", "Судья"],
          [(p["case"]["instance"], f"{p['case']['court_name'] or ''}\n№ {p['case']['number'] or ''}\n{p['case']['url'] or ''}",
            p["case"]["entry_date"], p["case"]["decision_date"], p["case"]["result"], p["case"]["judge"]) for p in d["procs"]],
          [25, 60, 20, 20, 40, 25])

    doc.add_heading("2. Общая хронология всех инстанций", level=2)
    table(["Дата", "Инстанция", "Событие", "Результат, основание"],
          [(f"{ev['event_date']} {ev['event_time'] or ''}".strip(), c["instance"], ev["name"], ev["result"]) for _k, c, ev in d["chrono"]],
          [24, 24, 70, 72])

    n = 3
    for pr in d["procs"]:
        c = pr["case"]
        doc.add_heading(f"{n}. {_title(c)}", level=2); n += 1
        if c["url"]:
            doc.add_paragraph(f"Карточка на сайте суда: {c['url']}")
        if pr["info"]:
            doc.add_paragraph("Сведения карточки дела:").runs[0].bold = True
            table(["Сведение", "Значение"], list(pr["info"].items()), [60, 130])
        if pr["parties"]:
            doc.add_paragraph("Участники:").runs[0].bold = True
            for role, name in pr["parties"]:
                doc.add_paragraph(f"{role.capitalize()}: {name}")
        if pr["events"]:
            doc.add_paragraph("Движение дела:").runs[0].bold = True
            table(["Дата", "Время", "Событие", "Результат, основание"],
                  [(ev["event_date"], ev["event_time"], ev["name"], ev["result"]) for ev in pr["events"]], [22, 14, 74, 80])
        if pr["deadlines"]:
            doc.add_paragraph("Процессуальные сроки:").runs[0].bold = True
            for x in pr["deadlines"]:
                doc.add_paragraph(f"{x['title']} — до {DL.fmt(_d(x['due_date']))}" + (" (выполнено)" if x["done"] else "")
                                  + (f"; {x['basis']}" if x["basis"] else "") + (f"; {x['note']}" if x["note"] else ""))
        for g in pr["gas"]:
            doc.add_paragraph("Обращение через ГАС «Правосудие»:").runs[0].bold = True
            doc.add_paragraph(f"№ {g['number']} от {g['reg_date']}, {g['court']}; {g['kind']}; статус: {g['status']}")
            try:
                for h in json.loads(g["history"] or "[]"):
                    doc.add_paragraph(f"{h['time']} — {h['status']}" + (f" ({h['comment']})" if h.get("comment") else "")
                                      + ("; файлы: " + ", ".join(f["name"] for f in h.get("files", [])) if h.get("files") else ""))
            except (ValueError, TypeError):
                pass
        if pr["acts"]:
            doc.add_paragraph("Судебные акты:").runs[0].bold = True
            for a in pr["acts"]:
                doc.add_paragraph(f"{a['name']} (опубликован, выявлен {(a['detected_at'] or '')[:10]})"
                                  + (f"; файл: {a['saved_path']}" if a["saved_path"] else ""))
        if pr["changes"]:
            doc.add_paragraph("Журнал изменений (последние записи):").runs[0].bold = True
            for ch in pr["changes"]:
                doc.add_paragraph(f"{ch['detected_at']} — {ch['description']}")

    if include_acts:
        texts = [(pr["case"], a) for pr in d["procs"] for a in pr["acts"] if a["saved_path"] and Path(a["saved_path"]).exists()]
        if texts:
            doc.add_page_break()
            doc.add_heading("Приложение. Тексты судебных актов", level=2)
            for i, (c, a) in enumerate(texts, 1):
                doc.add_heading(f"{i}. {a['name']} — {c['instance']}, {c['court_name'] or ''}, № {c['number'] or ''}", level=3)
                for para in act_text(a["saved_path"]).split("\n"):
                    if para.strip():
                        doc.add_paragraph(para.strip())
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path


def report_path(db, case_id, d=None):
    from .monitor import case_folder, safe_name
    d = d or collect(db, case_id)
    key = d["uids"][0] if d["uids"] else (d["base"]["number"] or f"дело {case_id}").split("~")[0].strip()
    try:
        folder = case_folder(d["base"])
    except Exception:  # noqa
        from .paths import app_dir
        folder = app_dir() / "Сводные отчёты"
    return folder / safe_name(f"Сводный отчёт {key} {datetime.now():%Y-%m-%d}.docx")


def make_report(db, case_id, path=None, include_acts=True):
    d = collect(db, case_id)
    path = path or report_path(db, case_id, d)
    return to_docx(d, path, include_acts)
