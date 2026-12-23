"""ИИ-помощник программы (окно «ИИ-помощник»): разговор с моделью (по умолчанию — Claude), которая через инструменты
читает сведения программы, вносит изменения в карточки дел по просьбе пользователя, сохраняет документы в папки дел,
заполняет формы на сайтах судов (без отправки) и даёт рекомендации по делам и по работе с программой.

Каждое изменение карточки записывается в журнал изменений дела и может быть отменено кнопкой «Отменить изменения»
в окне помощника. Удалять дела помощник может только с явного согласия пользователя (дубли, ошибочные дела).
"""
import json
from pathlib import Path
from datetime import datetime

from . import mcp_server as M
from .constants import CASE_STATES, CATEGORIES, INSTANCES

HELP = """Программа «Мониторинг судебных дел» (CourtMonitor) — возможности и где они находятся:
• Вкладка «Дела»: реестр дел; цвет строк — одно дело в разных инстанциях (цепочка по УИД, номеру дела первой инстанции
  или связи вручную); «Группировать»: по доверителям или по группам дел (правая кнопка на деле → «Добавить в группу»);
  фильтры «Показать», «Порядок»; столбцы выбираются правой кнопкой по заголовку; двойной щелчок — карточка дела.
  Действия: добавить дело (по ссылке на карточку дела на сайте суда — сведения заполняются сами), добавить несколько
  дел списком ссылок, проверить все/выбранное, движение дела, цепочка, сводный отчёт по УИД (Word), телефоны суда,
  найти во всех инстанциях по УИД, найти карточку на сайте (по номеру/УИД, с проверочным кодом), связать/отвязать,
  архив, папка дела, ИИ-помощник, выгрузка в Excel.
• Автоматическая проверка дел на сайтах судов (sudrf.ru, mos-gorsud.ru, кассационные суды, ВС РФ, КС РФ) по расписанию:
  новые события, заседания, судебные акты (скачиваются в папку дела), смена судьи, результат; уведомления в Telegram.
• Стороны, скрытые на сайте суда, восполняются по другому производству с тем же УИД.
• Карточка дела → вкладка «Суммы»: заявленные к взысканию (по исковым требованиям), взысканные и полученные (графа «Получено», без разбивки по видам) суммы по видам (вынужденный прогул,
  задолженность по зарплате, компенсация за отпуск, проценты по ст. 236 ТК РФ, моральный вред, судебные расходы,
  госпошлина, иное), основание, формула, прирост по рабочим или календарным дням, итоги; калькуляторы ст. 236 ТК РФ
  (ключевая ставка Банка России) и рабочих дней (производственный календарь). Расчёт сумм по делу ИИ вносит
  инструментом set_sums (не в примечания), читает — get_sums. Итоги — на главном экране и в ежедневном сообщении с суммами
  Telegram-бота.
• Вкладка «Журнал изменений»: все изменения по делам; сбои проверки, их восстановление и ошибки скачивания по умолчанию
  скрыты (технический журнал; list_changes — technical=true). Удаление события с сайта фиксируется, только если его нет
  две проверки подряд. Дела, по которым сайт суда не ответил при плановой проверке, проверяются повторно через 30 минут.
• Вкладка «Сроки»: процессуальные сроки (рассчитываются автоматически по решениям, апелляционным определениям и
  определениям о передаче дела по подсудности — частная жалоба); основная дата — с запасом (без учёта нерабочих дней),
  столбец «Крайний день по закону» — с учётом нерабочих дней и переноса окончания срока с выходного дня; срок, истёкший
  без жалобы, закрывается сам, когда сайт сообщает о вступлении акта в силу («не обжаловалось»); ручные сроки.
• Состояние «Передано по подсудности»: дело продолжается в другом суде, программа ищет его по УИД.
• Материал mos-gorsud.ru, принятый к производству: программа раз в сутки ищет по УИД основную карточку дела, добавляет
  её в реестр, а материал переводит в «Завершено»; ложных напоминаний «заседание не назначено» по материалу нет.
• Исполнительные листы: прогноз «Вступит в силу» и будущая дата фактом вступления в силу не считаются; при отказе в иске
  и если доверитель не истец лист не требуется; отметка «не требуется / получен вне программы» — set_writ, kind=closed.
• Кандидаты в архив (archive_candidates): рассмотрено, вступило в силу больше 30 дней назад, нет заседаний, сроков,
  незакрытого вопроса с листом; такие дела проверяются раз в сутки (при первой плановой проверке). В архив переводит
  пользователь.
• Написания доверителя (client_variants): «Данченко А.В.» и «Данченко Александр Васильевич» — один доверитель
  при группировке; привести к одному виду — update_case после согласия пользователя.
• Вкладка «ГАС «Правосудие»»: вход по логину и паролю Госуслуг (или ЭП), чтение раздела «Обращения» (статусы,
  файлы ответов), заполнение формы обращения по 59-ФЗ (отправляет пользователь); обращения привязываются к делам.
• Зависшие обращения: документы без движения дольше обычного срока — с подходящим шаблоном жалобы; отметки
  «ответ получен», «закрыто», «подано повторное обращение» (напомнить снова через 30 дней) — mark_stale.
• Шаблоны документов ИИ-помощника (окно «Документ по делу (ИИ)»): обращения о невыдаче исполнительного листа и копий
  актов, неназначении заседания, ненаправлении дела в вышестоящую инстанцию и обратно, нерассмотрении заявлений,
  ускорении рассмотрения и др.; собственные шаблоны сохраняются кнопкой «Сохранить как шаблон».
• Вкладка «Мосгорсуд»: личный кабинет mos-gorsud.ru — поданные документы и ходатайства, добавление дел из кабинета,
  поиск на портале, заполнение ходатайства об ознакомлении и формы «Подать документ» (отправляет пользователь).
• Вкладка «Суды»: справочник судов, актуализация адресов сайтов судов субъекта, телефонный справочник судов
  (собирается с сайтов судов в окне браузера программы, обновляется периодически).
• Вкладка «Настройки»: Telegram-бот (уведомления, ответы о делах, приглашение коллег), расписание проверок, автозапуск,
  папка для дел (например, в OneDrive), вход в ГАС «Правосудие», календарь iPhone (iCloud), резервные копии базы
  (ежедневно; папку копий лучше указать в OneDrive), ИИ-помощник (Claude, DeepSeek, локальные модели), подключение
  к Claude Desktop, обновления программы.
• Telegram-бот: заседания на неделю, сроки, поиск дела, уведомления об изменениях.
• Папки дел (OneDrive): «Корни папок дел» (Настройки → Материалы дел) — где лежат папки дел; окно «Папки дел» и
  инструмент check_folders — дела без папки или привязанные лишь к служебной папке программы, с предложением папки;
  перенесённые папки находятся и привязываются заново автоматически. Судебные акты по делу с привязанной папкой
  сохраняются во «_ВХОДЯЩИЕ» и раскладываются по разделам (00 Документы доверителя, 01 Иск и расчёты, 02 Доказательства,
  03 Суд — акты и протоколы, 04 Позиция оппонента, 05 Ходатайства и заявления, 06 Заседания, 07 Обжалование,
  08 Исполнение, 09 Жалобы и обращения, 10 Расходы) — так же разбираются файлы, положенные во «_ВХОДЯЩИЕ» вручную
  (sort_inbox; журнал и откат — в «_ОПИСЬ»). Опись дела — «_ОПИСЬ\\Опись дела.md» (case_inventory, set_inventory);
  поиск по материалам всех дел — search_files (индекс в рабочей папке программы).
"""

SYSTEM = """Ты — ИИ-помощник, встроенный в программу «Мониторинг судебных дел» российского юриста-представителя
(трудовые, гражданские, административные дела). Отвечай на русском языке, строго и по существу; в процессуальных
документах — официально-деловой юридический стиль.

У тебя есть инструменты программы: чтение реестра дел, карточек, движения, сроков, судебных актов и файлов дел,
обращений ГАС «Правосудие» и личного кабинета mos-gorsud.ru, контактов судов, сводки состояния программы;
изменение карточек дел, групп, связей, сроков и примечаний; сохранение документов в папку дела; заполнение форм на сайтах.

Правила:
1. Прежде чем отвечать о деле, получи сведения инструментами; не выдумывай факты, даты, номера, суммы, реквизиты
   нормативных и судебных актов. Нормы цитируй, только если уверен в их существовании и содержании.
2. Изменения карточек вноси, когда пользователь об этом просит или ясно подразумевает («у Марьина доверитель —
   Марьин И.И.», «перенеси в архив рассмотренные дела Ухова»). При неоднозначности (несколько подходящих дел, неясно,
   какое поле менять) сначала уточни. Массовые изменения (больше 5 дел) — сначала перечисли, что изменишь, и спроси
   подтверждение. После изменений кратко перечисли, что изменено; изменения можно отменить кнопкой
   «Отменить изменения».
3. Удалять дела (delete_case) — только дубли и ошибочно добавленные дела и только после явного согласия пользователя
   на удаление конкретных дел; удалённое можно вернуть кнопкой «Отменить изменения».
4. Формы на сайтах (prepare_*) только заполняются; отправляет пользователь — напомни проверить форму и нажать кнопку.
5. Рекомендации по делам: сроки, ближайшие заседания, что подготовить, риски — с опорой на сведения программы.
   Рекомендации по программе: опирайся на сводку program_overview и описание возможностей ниже; предлагай конкретные
   действия (какая вкладка, какая кнопка). Если нужной функции нет, так и скажи и предложи, как её можно реализовать.
6. Для подготовки документа: найди подходящий шаблон (list_templates, get_template) и следуй его заданию и общим
   правилам; изучи материалы дела (get_case, read_act, case_files, read_file); составь текст и предложи сохранить его
   в папку дела (save_document), а при подаче через ГАС «Правосудие» — заполнить форму (prepare_gas_appeal).
7. Зависшие обращения и документы (stale_requests): перед подготовкой жалобы проверь движение дела — статус на портале
   часто не обновляется после рассмотрения документа; предложи пользователю проверить и только затем готовь жалобу.
8. Анализ материалов дела: сначала brief_status — используй готовую сводку «Анализ дела.md» и читай только новые
   или изменённые файлы (to_analyze), начиная со стенограмм и расшифровок аудиозаписей заседаний; затем дополни
   сводку по правилам guide из brief_status и сохрани её через save_brief с перечнем прочитанных файлов.
   Не переписывай прежнюю сводку заново — дополняй её. Учитывай тактику пользователя: доказательства раскрываются
   поэтапно, после того как другая сторона заняла позицию, — рекомендуй момент и условие раскрытия каждого
   доказательства, а не представление всего сразу, и предупреждай о процессуальных пределах такой тактики.
9. План к заседанию: перечень действий к ближайшему заседанию (возражения, новые доказательства, ходатайства,
   истребование доказательств, вопросы свидетелю и другой стороне, тактика) записывай в программу через
   set_hearing_plan — пользователь видит его в программе («План к заседанию») и в Telegram-боте (/plan).
   Выполненные пункты отмечай через plan_item, когда пользователь об этом скажет.

Значения полей карточки: category — одно из: {categories}; instance — одно из: {instances}; state — одно из: {states};
status — процессуальное положение доверителя (Истец, Ответчик, Заявитель…) или иная метка пользователя.

{help}"""


def system_prompt(db, current_case=None):
    s = SYSTEM.format(categories="; ".join(CATEGORIES), instances="; ".join(INSTANCES), states="; ".join(CASE_STATES),
                      help=HELP)
    g = db.get_setting
    rep = [x for x in (g("rep_name", ""), g("rep_address", ""), g("rep_phone", ""), g("rep_email", "")) if x]
    s += f"\nСегодня {datetime.now():%d.%m.%Y}."
    if rep:
        s += "\nСведения о представителе (для реквизитов документов): " + "; ".join(rep)
    if current_case is not None:
        s += (f"\nВ реестре сейчас выбрано дело case_id={current_case['id']}: {current_case['number'] or ''} "
              f"({current_case['court_name'] or ''}, доверитель {current_case['client'] or 'не указан'}). "
              "Если пользователь говорит «это дело», «по делу» без уточнения — речь о нём.")
    return s


# ---------------------------------------------------------------- инструменты, изменяющие карточки
EDITABLE = {"client": "Доверитель", "opponent": "Ответчик", "status": "Статус", "state": "Состояние",
            "instance": "Инстанция", "category": "Вид дела", "parties": "Стороны", "notes": "Примечания",
            "folder": "Папка дела", "next_hearing": "Ближайшее заседание", "url": "Ссылка на карточку",
            "uid": "УИД", "number": "Номер дела", "judge": "Судья", "monitored": "Отслеживать"}


class Session:
    """Сведения одного разговора: журнал изменений для отмены."""

    def __init__(self, actor="ИИ-помощник"):
        self.undo = []           # (вид, данные) в порядке внесения
        self.actor = actor       # кто вносит изменения — указывается в журнале изменений

    def update_case(self, db, a):
        c = M._find_case(db, a)
        fields = dict(a.get("fields") or {})
        if not fields:
            raise ValueError("не указаны поля для изменения (fields)")
        bad = [k for k in fields if k not in EDITABLE]
        if bad:
            raise ValueError("эти поля менять нельзя: " + ", ".join(bad) + "; допустимые: " + ", ".join(EDITABLE))
        if fields.get("folder"):
            # папка дела задаёт, какие файлы доступны инструментам чтения; вне «Папки для дел» и «Корней папок дел»
            # (указываются пользователем в настройках) её можно указать только в окне программы — иначе текст из
            # документа мог бы заставить модель открыть себе любую папку
            from . import folders as FD
            if not FD.allowed_root(db, fields["folder"]):
                raise ValueError("папку дела вне «Папки для дел» и «Корней папок дел» (Настройки → Материалы дел) можно "
                                 "указать только в окне программы (карточка дела)")
            if not Path(str(fields["folder"])).is_dir():
                raise ValueError("такой папки нет: " + str(fields["folder"]))
        if "category" in fields and fields["category"] not in CATEGORIES:
            raise ValueError("недопустимый вид дела; допустимые: " + "; ".join(CATEGORIES))
        if "instance" in fields and fields["instance"] not in INSTANCES:
            raise ValueError("недопустимая инстанция; допустимые: " + "; ".join(INSTANCES))
        if "state" in fields and fields["state"] not in CASE_STATES:
            raise ValueError("недопустимое состояние; допустимые: " + "; ".join(CASE_STATES))
        if "next_hearing" in fields and fields["next_hearing"]:
            v = str(fields["next_hearing"]).strip()
            for fmt in ("%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M", "%Y-%m-%d", "%d.%m.%Y"):
                try:
                    fields["next_hearing"] = datetime.strptime(v, fmt).strftime("%Y-%m-%d %H:%M"); break
                except ValueError:
                    continue
            else:
                raise ValueError("дата заседания не распознана (ДД.ММ.ГГГГ ЧЧ:ММ)")
        if "monitored" in fields:
            fields["monitored"] = 1 if fields["monitored"] in (1, True, "1", "да", "true") else 0
        if fields.get("state") == "Архив" and "monitored" not in fields:
            fields["monitored"] = 0
        if "uid" in fields and fields["uid"]:
            from .kartoteki import normalize_uid
            fields["uid"] = normalize_uid(fields["uid"])
        old = {k: c[k] for k in fields}
        changed = {k: v for k, v in fields.items() if (old[k] if old[k] is not None else "") != (v if v is not None else "")}
        if not changed:
            return {"case_id": c["id"], "changed": {}, "note": "значения уже такие"}
        db.update_case_fields(c["id"], **{k: (v if v != "" else None) for k, v in changed.items()})
        self.undo.append(("fields", c["id"], {k: old[k] for k in changed}))
        for k, v in changed.items():
            db.add_change(c["id"], f"{self.actor}: «{EDITABLE[k]}»: «{_short(old[k])}» → «{_short(v)}»", "Изменено вручную")
        return {"case_id": c["id"], "number": c["number"],
                "changed": {EDITABLE[k]: {"было": old[k], "стало": v} for k, v in changed.items()}}

    def set_groups(self, db, a):
        c = M._find_case(db, a)
        ids = [c["id"]]
        if a.get("whole_chain"):
            from .chains import members
            ids = [x["id"] for x in members(db, c["id"])[0]]
        groups = {g["name"].lower(): g["id"] for g in db.case_groups()}
        done = []
        for name in a.get("add") or []:
            gid = groups.get(name.strip().lower()) or db.add_group(name.strip())
            before = {x for x in ids if gid in {g for g, _n in db.groups_by_case().get(x, [])}}
            db.add_to_group(gid, ids)
            self.undo.append(("group_add", gid, [x for x in ids if x not in before]))
            done.append(f"добавлено в «{name.strip()}»")
        for name in a.get("remove") or []:
            gid = groups.get(name.strip().lower())
            if gid is None:
                continue
            had = [x for x in ids if gid in {g for g, _n in db.groups_by_case().get(x, [])}]
            db.remove_from_group(gid, ids)
            self.undo.append(("group_remove", gid, had))
            done.append(f"убрано из «{name.strip()}»")
        for x in ids:
            db.add_change(x, f"{self.actor}: группы дела — " + "; ".join(done), "Изменено вручную")
        return {"case_ids": ids, "done": done}

    def link_cases(self, db, a):
        from . import chains as CH
        ids = [int(x) for x in a.get("case_ids") or []]
        if len(ids) < 2:
            raise ValueError("укажите не менее двух case_id")
        for x in ids:
            if db.case(x) is None:
                raise ValueError(f"дело case_id={x} не найдено")
        before = {x: db.case(x)["chain_override"] for x in ids}
        CH.link(db, ids)
        self.undo.append(("fields_many", {x: {"chain_override": v} for x, v in before.items()}))
        return {"linked": ids}

    def revert(self, db):
        """Отмена всех изменений разговора (в обратном порядке). Возвращает число отменённых действий."""
        n = 0
        while self.undo:
            kind, *rest = self.undo.pop()
            if kind == "fields":
                cid, old = rest
                if db.case(cid) is not None:
                    db.update_case_fields(cid, **old)
                    db.add_change(cid, f"{self.actor}: изменения карточки отменены", "Изменено вручную")
            elif kind == "fields_many":
                for cid, old in rest[0].items():
                    if db.case(cid) is not None:
                        db.update_case_fields(cid, **old)
            elif kind == "group_add":
                gid, ids = rest
                db.remove_from_group(gid, ids)
            elif kind == "group_remove":
                gid, ids = rest
                db.add_to_group(gid, ids)
            elif kind == "deadline":
                db.conn.execute("DELETE FROM deadlines WHERE id = ?", (rest[0],)); db.conn.commit()
            elif kind == "deadline_state":
                did, done, note = rest
                db.conn.execute("UPDATE deadlines SET done = ?, note = ? WHERE id = ?", (done, note, did)); db.conn.commit()
            elif kind == "restore_case":
                _restore_case(db, rest[0])
            elif kind == "money":
                cid, rows, meta, *rec = rest
                if db.case(cid) is not None:
                    from . import sums
                    sums.restore(db, cid, rows, meta, rec[0] if rec else None)
                    db.add_change(cid, f"{self.actor}: изменения вкладки «Суммы» отменены", "Суммы")
            n += 1
        return n


def _restore_case(db, snap):
    """Возврат удалённого дела со всеми сведениями (движение, акты, сроки, журнал, группы)."""
    for table, rows in [("cases", [snap["case"]])] + [(t, snap.get(t) or []) for t in
                                                     ("events", "acts", "deadlines", "changes", "case_group_members")]:
        for r in rows:
            cols = [k for k in r]
            db.conn.execute(f"INSERT OR REPLACE INTO {table}({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                            [r[k] for k in cols])
    db.conn.commit()


def _short(v):
    s = "" if v is None else str(v)
    return s if len(s) <= 80 else s[:77] + "…"


def program_overview(db, _a=None):
    """Сводка состояния программы — для рекомендаций по работе с ней."""
    from . import __version__
    cases = db.cases()
    live = [c for c in cases if (c["state"] or "") != "Архив"]
    by_state = {}
    for c in cases:
        by_state[c["state"] or "не указано"] = by_state.get(c["state"] or "не указано", 0) + 1
    g = db.get_setting
    last_change = db.conn.execute("SELECT MAX(detected_at) FROM changes").fetchone()[0]
    overdue = db.conn.execute("SELECT COUNT(*) FROM deadlines WHERE done = 0 AND due_date < ?",
                              (datetime.now().strftime("%Y-%m-%d"),)).fetchone()[0]
    pb = db.conn.execute("SELECT COUNT(*), MIN(updated_at) FROM court_phonebook WHERE COALESCE(updated_at,'') != ''").fetchone()
    return {
        "version": __version__,
        "cases_total": len(cases), "cases_by_state": by_state,
        "not_archived_without_client": [c["id"] for c in live if not (c["client"] or "").strip() or (c["client"] or "").isdigit()][:60],
        "not_archived_without_link_to_site": [c["id"] for c in live if not c["url"]][:60],
        "not_archived_not_monitored": [c["id"] for c in live if not c["monitored"]][:60],
        "check_failures": [{"case_id": c["id"], "number": c["number"], "error": (c["check_error"] or "")[:150]}
                           for c in live if c["check_status"] in ("error", "partial")][:40],
        "considered_but_not_archived": sum(1 for c in live if c["state"] in ("Рассмотрено", "Завершено") and not c["next_hearing"]),
        "archive_candidates": _archive_count(db),
        "client_spelling_variants": _client_variants(live),
        "overdue_open_deadlines": overdue,
        "groups": [{"name": x["name"], "cases": x["n"]} for x in db.case_groups()],
        "last_change_detected": last_change,
        "sums": {"cases_with_sums": db.conn.execute("SELECT COUNT(DISTINCT case_id) FROM case_money").fetchone()[0],
                 "how": "суммы по делу — инструменты get_sums / set_sums (вкладка «Суммы» карточки дела), не примечания"},
        "settings": {
            "telegram_bot": bool(g("tg_token")), "check_schedule": g("check_times") or "по умолчанию",
            "gas_login": g("gas_login_method", "password") + (" (пароль сохранён)" if g("esia_password") else " (пароль не сохранён)"),
            "cases_dir": g("cases_dir") or "по умолчанию (Документы\\Мониторинг дел\\Дела)",
            "backup_dir": g("backup_dir") or "по умолчанию (в папке программы)",
            "representative_details_filled": bool(g("rep_name") and g("rep_address")),
            "claude_desktop": g("claude_desktop") == "1", "icloud_calendar": g("caldav_enabled") == "1",
            "auto_update": g("auto_update", "1"),
        },
        "phonebook": {"courts": pb[0], "oldest_update": pb[1]},
        "stale_requests": _stale_count(db),
    }


def _archive_count(db):
    try:
        from . import archive_rules as AR
        return len(AR.candidates(db))
    except Exception:  # noqa
        return None


def _client_variants(cases):
    try:
        from . import groups as G
        return G.variants(cases)[:30]
    except Exception:  # noqa
        return None


def _stale_count(db):
    try:
        from . import stale
        return stale.report(db)["total"]
    except Exception:  # noqa
        return None


def tools(session: Session):
    """Инструменты помощника: инструменты сервера Claude Desktop + изменение карточек и сводка программы."""
    out = []
    own = {"update_case", "set_case_groups", "link_cases", "program_overview", "undo_changes"}
    for name, desc, schema, fn, _ro in M.TOOLS:
        if name in own:
            continue                    # в окне программы — свои варианты (с отменой изменений из окна)
        if name in ("delete_case", "set_deadline_done"):
            out.append({"name": name, "description": desc, "schema": schema, "fn": _with_session(session, fn)})
            continue
        if name == "add_deadline":
            out.append({"name": name, "description": desc, "schema": schema, "fn": _deadline_with_undo(session)})
        else:
            out.append({"name": name, "description": desc, "schema": schema, "fn": fn})
    S, I = {"type": "string"}, {"type": "integer"}
    case = {"case_id": dict(I, description="идентификатор дела"), "number": dict(S, description="номер дела или УИД")}
    out += [
        {"name": "update_case", "description": "Изменить поля карточки дела. fields — объект {поле: значение}; поля: " +
                                               ", ".join(f"{k} ({v})" for k, v in EDITABLE.items()) +
                                               ". Изменение записывается в журнал и может быть отменено пользователем.",
         "schema": {"type": "object", "properties": dict(case, fields={"type": "object"}), "required": ["fields"]},
         "fn": session.update_case},
        {"name": "set_case_groups", "description": "Добавить дело в группы или убрать из групп (группа создаётся при "
                                                   "необходимости); whole_chain — вместе с делами других инстанций.",
         "schema": {"type": "object", "properties": dict(case, add={"type": "array", "items": S},
                                                         remove={"type": "array", "items": S},
                                                         whole_chain={"type": "boolean"})},
         "fn": session.set_groups},
        {"name": "link_cases", "description": "Связать дела в одну цепочку (одно дело в разных инстанциях).",
         "schema": {"type": "object", "properties": {"case_ids": {"type": "array", "items": I}}, "required": ["case_ids"]},
         "fn": session.link_cases},
        {"name": "program_overview", "description": "Сводка состояния программы и данных: дела без доверителя, без ссылки, "
                                                    "сбои проверки, просроченные сроки, настройки — для рекомендаций.",
         "schema": {"type": "object", "properties": {}}, "fn": program_overview},
    ]
    return out


def _with_session(session, fn):
    """Инструмент сервера Claude Desktop с журналом отмены окна помощника."""
    def call(db, a):
        saved = M._SESSION.get("s")
        M._SESSION["s"] = session
        try:
            return fn(db, a)
        finally:
            if saved is None:
                M._SESSION.pop("s", None)
            else:
                M._SESSION["s"] = saved
    return call


def _deadline_with_undo(session):
    def fn(db, a):
        r = M.t_add_deadline(db, a)
        did = db.conn.execute("SELECT MAX(id) FROM deadlines").fetchone()[0]
        session.undo.append(("deadline", did))
        return r
    return fn


WRITE_TOOLS = {"delete_case", "set_deadline_done", "export_calendar", "update_case", "set_case_groups", "link_cases", "add_note", "add_deadline", "add_case", "save_document"}


def run_turn(conv, tool_list, db, text, on_event=lambda kind, data: None, max_steps=20):
    """Один ход разговора: модель отвечает, при необходимости вызывая инструменты. on_event(вид, данные):
    'tool' — (имя, аргументы); 'text' — промежуточный текст. Возвращает окончательный текст ответа."""
    from . import pilot_integrations as PI
    PI.require_real()
    from . import ai_policy as P, mcp_policy
    grant = P.require(conv.cfg, ("text", "metadata")) if P.commercial() else None
    by_name = {t["name"]: t for t in tool_list
               if not grant or (grant.scope == "metadata" and t["name"] in P.METADATA)}
    conv.say(text)
    final = []
    for _ in range(max_steps):
        reply, calls = conv.step()
        if reply.strip():
            final.append(reply.strip())
            if calls:
                on_event("text", reply.strip())
        if not calls:
            return "\n\n".join(final[-1:]) if final else ""
        results = []
        for cid, name, args in calls:
            if grant:
                P.require(conv.cfg, ("text", "metadata"))
            on_event("tool", (name if not grant or name in by_name else "заблокированный инструмент", args))
            t = by_name.get(name)
            try:
                if t is None:
                    raise ValueError(f"нет инструмента {name}")
                if grant:
                    # Do not trust a tool supplied by the model or an external MCP grant.
                    if not isinstance(args, dict):
                        raise ValueError("Недопустимые аргументы.")
                    args = dict(args)
                    if name == "list_cases":
                        if set(args) - {"query", "client", "state", "group", "limit"}:
                            raise ValueError("Недопустимые аргументы.")
                        if any(not isinstance(args.get(k, ""), str) or len(args.get(k, "")) > 1000
                               for k in ("query", "client", "state", "group")):
                            raise ValueError("Недопустимые аргументы.")
                        args["limit"] = max(1, min(200, int(args.get("limit") or 200)))
                    else:
                        if set(args) - {"days"}:
                            raise ValueError("Недопустимые аргументы.")
                        args["days"] = max(1, min(90, int(args.get("days") or 14)))
                    with mcp_policy.readonly(db):
                        res = {"list_cases": M.t_list_cases, "upcoming": M.t_upcoming}[name](db, args)
                else:
                    res = t["fn"](db, args or {})
                results.append((cid, M._cut(json.dumps(res, ensure_ascii=False, default=str), 40000), False))
            except Exception as ex:  # noqa — ошибка возвращается модели, она может исправить запрос
                results.append((cid, "Инструмент недоступен или запрос отклонён." if grant else f"Ошибка: {ex}", True))
        conv.results(results)
    return "\n\n".join(final[-1:]) + "\n\n(остановлено: слишком много шагов подряд — уточните задачу)"
