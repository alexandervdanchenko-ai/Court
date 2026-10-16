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
            ".eml", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".srt", ".vtt"}
TRANSCRIPT_RE = re.compile(r"стенограм|расшифров|транскрип|аудиозап|аудиопрот|"
                           r"протокол\w*\s+(с[/.]?\s*з|судебн\w*\s+засед|засед)|\.srt$|\.vtt$", re.I)

GUIDE = """ПРАВИЛА СВОДКИ «Анализ дела.md»

Структура (разделы дополняются, прежние сведения не теряются; у каждого факта — источник: файл, страница, дата):
1. Реквизиты: суд, номер, УИД, судья, инстанция; стороны и третьи лица; доверитель и его процессуальное положение.
2. Суть спора и требования (суммы, расчёт, период). Суммы требований и взысканные решением суммы вносятся также
   в вкладку «Суммы» карточки дела (инструменты get_sums, set_sums — не в примечания): зарплата, средний заработок, моральный вред,
   другие выплаты, компенсация по ст. 236 ТК РФ; растущие требования (средний заработок за вынужденный прогул,
   задолженность по зарплате) — с датой начала и ставкой, без даты окончания (считаются по сегодня).
3. Позиции: доверителя и другой стороны — по иску, отзыву, возражениям, объяснениям в заседаниях.
4. Доказательства — три перечня:
   4.1. Представлены в суд — что подтверждают.
   4.2. Имеются, но в суд пока не представлены — по каждому: какие требования и доводы подкрепляет; может ли ослабить
        позицию по отдельным требованиям и как это нейтрализовать; какой довод другой стороны опровергает; при каком
        условии (после отзыва, после конкретного довода, после показаний свидетеля) и на какой стадии его раскрыть.
   4.3. Отсутствуют — что, у кого и каким способом получить или истребовать.
5. Процессуальная хронология.
6. Заседания — по протоколам, стенограммам и расшифровкам аудиозаписей: участники; что заявлено; вопросы суда и что
   они показывают о его позиции; объяснения и признания другой стороны; противоречия в её позиции; показания
   свидетелей; причины отложения; что суд предложил представить и к какому сроку.
7. Риски и слабые места.
8. Тактика к следующему заседанию (дата и время): формулировки «В следующем заседании целесообразно…» — что
   раскрыть и что пока удержать и в ответ на какие доводы; какие ходатайства заявить и в какой момент; вопросы
   другой стороне и свидетелям (последовательность и цель каждого блока: закрепить факт, выявить противоречие);
   вероятные действия другой стороны и ответ на них.
9. План действий к заседанию — тот же перечень записывается в программу инструментом set_hearing_plan.
10. Вопросы к доверителю.
11. Сведения о сторонах — заполняются не в сводке, а в карточке «Стороны спора» программы (инструмент set_party):
    по каждому участнику (истец, ответчик, третьи лица, представитель) — из материалов дела (иск, отзыв, доверенность,
    трудовой договор, выписка ЕГРЮЛ, судебные акты): role, kind (person|ip|org|gov), last_name, first_name,
    middle_name или org_name (полное наименование), birth_date, birth_place, reg_address, legal_address, stay_address,
    post_address, work_place, inn, snils, passport, passport_issued, ogrnip, ogrn, kpp, phone, email,
    power_of_attorney (для представителя); доверителя отметить (is_client: 1). Записи, уже имеющиеся в карточке (brief_status → parties), дополнять по party_id,
    а не дублировать. Неизвестное не выдумывать: оставить пустым и указать в разделе 10 «Вопросы к доверителю»,
    каких обязательных сведений не хватает (missing_required).

Тактика представления доказательств (установка пользователя — исходи из неё). Пользователь сознательно раскрывает
доказательства поэтапно: с иском — минимум, необходимый для соблюдения требований к форме, содержанию и приложениям
искового заявления (ст. 131, 132 ГПК РФ); остальные — после отзыва или возражений, когда другая сторона заняла
определённую позицию; часть — в последний момент, даже если доказательства есть на руках, поскольку одни из них могут
ослабить позицию по отдельным требованиям, а другие опровергают позицию другой стороны. Поэтому не рекомендуй
представить всё сразу; по каждому нераскрытому доказательству указывай момент и условие раскрытия. Одновременно
указывай процессуальные пределы этой тактики:
– доказательства должны быть представлены до окончания рассмотрения дела по существу в суде первой инстанции:
  в апелляции новые доказательства принимаются, только если лицо обосновало невозможность их представления в суде
  первой инстанции по причинам, не зависящим от него (абз. 2 ч. 1 ст. 327.1 ГПК РФ); кассационный суд не устанавливает
  новые обстоятельства и не оценивает новые доказательства (ч. 3 ст. 390 ГПК РФ);
– если суд предложил представить доказательства к определённому сроку, их непредставление позволяет рассмотреть
  дело по имеющимся доказательствам (ср. ч. 2 ст. 150 ГПК РФ); такие поручения суда отмечай в плане со сроком;
– представление доказательств в заседании обычно влечёт ходатайство другой стороны об отложении для ознакомления —
  учитывай это, когда важна скорость (дела о восстановлении на работе рассматриваются до истечения месяца,
  ч. 2 ст. 154 ГПК РФ);
– систематическое удержание доказательств может быть оценено как недобросовестное пользование процессуальными
  правами (ч. 1 ст. 35 ГПК РФ) — предупреждай, где этот риск реален;
– в арбитражном процессе лица вправе ссылаться только на доказательства, раскрытые до начала заседания (ч. 3 ст. 65
  АПК РФ); в административном судопроизводстве суд вправе истребовать доказательства по своей инициативе (ч. 1
  ст. 63 КАС РФ) — тактику поэтапного раскрытия для этих видов производства оценивай отдельно;
– в трудовых спорах учитывай распределение бремени доказывания (например, законность увольнения доказывает
  работодатель — п. 23 постановления Пленума Верховного Суда РФ от 17.03.2004 № 2): это часто позволяет дождаться
  доказательств работодателя и лишь затем раскрывать свои.

Стенограммы и расшифровки аудиозаписей заседаний (в to_analyze отмечены transcript: true) читай в первую очередь и
полностью; по ним обновляй разделы 6, 8, 9 и план в программе. Расшифровка не заменяет протокол: если в протоколе
нет существенных сведений, которые есть в аудиозаписи, рекомендуй замечания на протокол (ст. 231 ГПК РФ: пять дней
со дня подписания протокола) и укажи, какие именно.

Нормы и разъяснения приводи только те, в существовании и содержании которых уверен; при сомнении — отметь, что
требуется проверка по СПС."""
SKIP_DIRS = {"_Материалы_MD", ".git", "__pycache__", "_ОПИСЬ"}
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
        if TRANSCRIPT_RE.search(key):
            item["transcript"] = True
        if r is None:
            new.append(item)
        elif r.get("size") != size or r.get("modified") != mtime:
            changed.append(dict(item, analyzed=r.get("analyzed")))
        elif r.get("status") in ("scan", "error"):
            unreadable.append(dict(item, status=STATUS_TITLES.get(r.get("status"), r.get("status"))))
        else:
            done.append(key)
    # файл, перенесённый в другую подпапку (разбор «Входящих», вручную), не анализируется повторно: то же имя,
    # размер и дата изменения, что у выбывшей из папки записи реестра
    sig = {(Path(k).name.lower(), r.get("size"), r.get("modified")): k for k, r in reg.items() if k not in files}
    still = []
    for item in new:
        k = sig.pop((Path(item["file"]).name.lower(), item["size"], item["modified"]), None)
        if k is None:
            still.append(item)
        else:
            done.append(item["file"])
    new = still
    new.sort(key=lambda x: not x.get("transcript")); changed.sort(key=lambda x: not x.get("transcript"))
    gone = [k for k in reg if k not in files and k in sig.values()]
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
    for k in [k for k in reg if k not in files]:      # записи о перенесённых файлах — на новые места
        r = reg[k]
        for nk, path in files.items():
            if nk not in reg and path.name.lower() == Path(k).name.lower() and _stamp(path) == (r.get("size"), r.get("modified")):
                reg[nk] = reg.pop(k)
                break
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
