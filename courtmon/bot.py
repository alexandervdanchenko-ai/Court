"""Telegram-бот: доступ для нескольких пользователей и групп, поиск по реестру и на сайтах судов,
управление мониторингом, уведомления и утренняя сводка."""
import hmac
import json
import re
import secrets
import threading
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from . import kartoteki as K
from . import chains, monitor, sudrf
from .bot_views import (link, grouped_changes, hearing_lines, case_buttons, case_card, cases_by_state, chain_buttons, chain_card, chain_line, e,
                        events_text, group_chains, hearings, hearing_time_label,
                        msk_now, parse_period, search_cases, summary_text, xlsx_cases,
                        xlsx_rows)
from .constants import CATEGORIES
from .db import Database
from .parsing_input import detect
from .paths import app_dir, db_path
from .tg_api import TgApi, TgError, scrub

LIMIT = 10

COMMANDS = [
    ("find", "Поиск по сохранённым делам: /find Иванов"),
    ("hearings", "Заседания: /hearings сегодня | завтра | неделя | 01.10-07.10"),
    ("cases", "Дела по состоянию"),
    ("changes", "Изменения: /changes 3 (за 3 дня)"),
    ("summary", "Сводка сейчас"),
    ("failed", "Дела со сбоями проверки"),
    ("deadlines", "Процессуальные сроки на 30 дней"),
    ("gas", "Обращения в ГАС «Правосудие»"),
    ("brief", "Сводка «Анализ дела»: /brief номер или фамилия"),
    ("plan", "План к заседаниям (7 дней) или /plan номер"),
    ("writs", "Исполнительные листы: задержка, не запрошены"),
    ("money", "Суммы: осталось получить, заявлено к взысканию"),
    ("ics", "Календарь: ссылка-подписка и файл .ics"),
    ("web", "Веб-версия программы: адрес для телефона"),
    ("search", "Поиск на сайтах судов (с капчей)"),
    ("saved", "Сохранённые запросы поиска"),
    ("kp", "Поиск в КонсультантПлюс: /kp ст. 236 ТК РФ"),
    ("docs", "Поиск по документам дел: /docs приказ об увольнении"),
    ("add", "Добавить дело: /add ссылка | УИД | номер"),
    ("check", "Проверить все дела сейчас"),
    ("mute", "Отключить уведомления в этом чате"),
    ("unmute", "Включить уведомления в этом чате"),
    ("invite", "Код приглашения коллеги (владелец)"),
    ("invite_client", "Код для доверителя: /invite_client Фамилия (владелец)"),
    ("users", "Пользователи и группы (владелец)"),
    ("help", "Справка"),
]

HELP = """<b>Мониторинг судебных дел — справка</b>

<b>Сохранённые дела</b>
/find <i>текст</i> — поиск по доверителю, номеру, УИД, суду, сторонам, примечаниям (в личном чате можно просто написать текст)
/docs <i>текст</i> - поиск по содержимому документов в папках дел, включая распознанные сканы (до 10 результатов)
/hearings — заседания на неделю; также: <i>сегодня, завтра, месяц, 01.10, 01.10-15.10</i>
/cases — дела по состоянию (в производстве, приостановлено, рассмотрено, давно не проверялись, все)
/changes <i>N</i> — изменения за N дней (по умолчанию 1)
/summary — сводка: заседания, изменения, сбои проверки
/gas — обращения, поданные через ГАС «Правосудие», и их статусы
/ics — календарь заседаний и сроков: ссылка-подписка (обновляется сама) и разовый файл .ics
/web — адрес веб-версии программы для телефона (только владельцу, в личном чате)
/deadlines — процессуальные сроки на 30 дней вперёд (и просроченные)
/brief — сводки «Анализ дела» (только в личном чате); /brief <i>номер или фамилия</i> — сводка по делу текстом и файлом .md
/writs — исполнительные листы: задержка выдачи, акт вступил в силу, а лист не запрошен, запрошенные
/plan — что подготовить к заседаниям ближайших 7 дней; /plan <i>номер</i> — план по делу (пункты можно отмечать выполненными)
/money — суммы: осталось получить по решениям и заявлено к взысканию (зарплата, средний заработок, моральный вред, ст. 236)
/failed — дела, по которым сайт суда не ответил или отдал сведения не полностью (⚠️)

<b>Сайты судов</b>
/search — поиск в картотеках (гражданские, административные, уголовные, материалы; первая инстанция, апелляция, кассация) по фамилии/наименованию, ИНН, ОГРН, номеру, УИД, номеру дела 1-й инстанции, с периодом; если сайт требует капчу — бот пришлёт её, ответьте цифрами
Дело в разных инстанциях показывается одной цепочкой: «I инстанция → апелляция → кассация»; кнопка «Найти другие инстанции» ищет его по УИД
/saved — сохранённые запросы: повторный поиск показывает только новые дела
/add <i>ссылка | УИД | номер</i> — добавить дело в мониторинг; несколько ссылок — каждая с новой строки (после ссылки можно через «;» указать доверителя и статус)
/check — проверить все дела сейчас

<b>КонсультантПлюс</b>
/kp <i>запрос</i> — поиск в СПС КонсультантПлюс: документы с действующей редакцией, фрагмент текста с найденными словами и ссылка (нужны логин и пароль API в настройках программы)

<b>Уведомления</b>: об изменениях — сразу; сводка — ежедневно утром.
/mute, /unmute — отключить/включить уведомления в этом чате.

<b>Доступ</b> (владелец): /invite — одноразовый код для коллеги (действует 48 часов); /users — список и удаление.
/invite_client <i>Фамилия</i> — код для доверителя: он увидит только свои дела (суд, заседания, движение, результат)
и будет получать уведомления об изменениях по ним.
В группе: владелец отправляет /allowgroup, после чего бот доступен всем участникам группы; /denygroup — отозвать.
В группе команды пишутся с кнопками меню или так: /find@бот текст."""
from .author import CREDIT as _CREDIT
HELP += f"\n\n<i>Программа «Мониторинг судебных дел» (CourtMonitor). {_CREDIT}.</i>"


# An allowed bot destination can receive a one-time minimized hearing file.
# Never reuse the full local export or an existing unverified Gist URL.
_COMMERCIAL_ICS_MENU = "Календарь: разовый файл заседаний"
_COMMERCIAL_ICS_HELP = '/ics - разовый файл подтвержденных заседаний для разрешенного чата. Владелец выбирает состав в настройках Telegram программы; по умолчанию минимум. Внутренние сроки, личные сведения и ссылки не передаются. Подписка на календарь настраивается на ПК.'
_COMMERCIAL_ICS_CAPTION = "Разовый календарь по последним успешным проверкам: только подтвержденные заседания с указанным временем; без имен, внутренних сроков, заметок и ссылок. Файл не обновляется. Подписку на календарь настройте на компьютере."
_COMMERCIAL_ICS_EMPTY = "Нет подтвержденных будущих заседаний с указанным временем для безопасного экспорта. Подписка на календарь настраивается на компьютере."
_COMMERCIAL_ICS_TITLE = "Судебное заседание"
_COMMERCIAL_ICS_NAME = "Судебные заседания"


def _bot_commands():
    from . import license as LIC
    if not LIC.COMMERCIAL_BUILD:
        return COMMANDS
    return [(name, _COMMERCIAL_ICS_MENU if name == "ics" else text)
            for name, text in COMMANDS]


def _help_text():
    from . import license as LIC
    if not LIC.COMMERCIAL_BUILD:
        return HELP
    return "\n".join(_COMMERCIAL_ICS_HELP if line.startswith("/ics ") else line
                      for line in HELP.split("\n"))


def _commercial_hearing_ics(db, chat_id, *, today=None, details=False):
    """Only reconstruct a whitelist of fields from confirmed court rows."""
    import hashlib
    from urllib.parse import urlsplit
    from . import calendar_sync as CAL
    now = today if today is not None else datetime.now(CAL.MSK).replace(tzinfo=None)
    events = []
    seen = set()
    for item in CAL.collect_internal(db, today=now, past_days=0):
        if (item.get("kind") != "hearing" or item.get("status") != "open" or
                item.get("source_identity") not in ("local_row", "kad_appointment") or
                item.get("procedural_type") not in ("hearing", "preliminary") or
                item.get("check_status") != "ok"):
            continue
        checked = item.get("last_checked")
        start = item.get("start")
        source_uid = item.get("uid")
        if (not isinstance(checked, str) or not checked or
                type(start) is not datetime or start.tzinfo is not None or
                start < now or not isinstance(source_uid, str) or not source_uid):
            continue
        try:
            datetime.fromisoformat(checked)
        except ValueError:
            continue
        url = CAL._public_case_url(item.get("url"))
        if not url:
            continue
        # The official court host only; never export the raw URL, identifiers,
        # editable court/case names, parties, notes, result, or local UID.
        host = urlsplit(url).hostname or ""
        if not re.fullmatch(r"[a-z0-9.-]{1,253}", host):
            continue
        identity = hashlib.sha256(
            (str(chat_id) + "|" + source_uid).encode("utf-8")).hexdigest()
        if identity in seen:
            continue
        seen.add(identity)
        summary = _COMMERCIAL_ICS_TITLE
        location = host
        if details:
            from .telegram_ics_scope import verified_detail
            number, court = verified_detail(db, item, host)
            if number:
                summary += " " + number
            if court:
                location = court + " (" + host + ")"
        events.append({"uid": identity + "@courtmonitor",
                       "start": start, "end": start + timedelta(hours=1),
                       "summary": summary, "location": location})
    return CAL.calendar_text(events, _COMMERCIAL_ICS_NAME).encode("utf-8") if events else None


SEARCH_CRITERIA = [
    ("name", "Фамилия / наименование"),
    ("inn", "ИНН участника"),
    ("ogrn", "ОГРН участника"),
    ("ogrnip", "ОГРНИП участника"),
    ("number", "Номер дела"),
    ("uid", "УИД дела"),
    ("number_i", "Номер дела 1-й инстанции (апелляция)"),
]
PERIODS = [("any", "Без ограничения"), ("y0", "С начала года"), ("12m", "За 12 месяцев"), ("own", "Указать период")]


LOG_LIMIT = 2 * 1024 * 1024   # при превышении bot.log переименовывается в bot.log.1 (хранится одна прежняя копия)


def log(text):
    try:
        from . import actionlog
        actionlog.record("Фоновая служба: " + str(text)[:500])
    except Exception:  # noqa
        pass
    try:
        p = app_dir() / "bot.log"
        if p.exists() and p.stat().st_size > LOG_LIMIT:
            old = p.with_name("bot.log.1")
            if old.exists():
                old.unlink()
            p.rename(old)
        with p.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {scrub(text)}\n")
    except Exception:
        pass


# Коды привязки и приглашений: 12 знаков из 31 (без похожих 0/O, 1/I/L) — около 10^18 вариантов вместо 10^8
# у прежних восьмизначных кодов; перебор дополнительно ограничен (не более FAIL_LIMIT неверных кодов за час).
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LEN = 12
FAIL_LIMIT = 5             # неверных кодов от одного пользователя за час


def new_code(n=CODE_LEN):
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(n))


def norm_code(code):
    """Код без пробелов и дефисов, заглавными; знаки вне алфавита кодов (кириллица и т. п.) — пустая строка."""
    c = re.sub(r"[\s-]", "", code or "").upper()
    return c if re.fullmatch(r"[A-Z0-9]{1,64}", c) else ""


class Bot:
    def __init__(self, token, on_status=None, proxy="", api_base=""):
        self.api = TgApi(token, proxy, api_base)
        self.token = token
        self.on_status = on_status or (lambda s: None)
        self.stop_flag = threading.Event()
        self.thread = None
        self.db = None
        self.state = {}          # chat_id -> состояние диалога
        self.username = ""
        self.lock = threading.Lock()
        self._fails = {}         # user_id -> [время неверного кода, …] (ограничение перебора кодов)

    # ---------- запуск и остановка ----------
    def start(self):
        me = self.api.me()
        self.username = me.get("username", "")
        self.api.delete_webhook()
        try:
            self.api.set_commands(_bot_commands())
        except TgError:
            pass
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        return self.username

    def stop(self):
        self.stop_flag.set()

    def _loop(self):
        """Цикл получения сообщений. Любая ошибка записывается в bot.log, цикл продолжается."""
        try:
            self.db = Database(db_path())
        except Exception:
            log("Бот: не удалось открыть базу: " + traceback.format_exc())
            self.on_status("Бот остановлен: не удалось открыть базу данных (подробности в bot.log)")
            return
        offset = None
        conflicts = 0
        self.on_status(self.status_text())
        while not self.stop_flag.is_set():
            try:
                ups = self.api.updates(offset, timeout=25)
            except TgError as ex:
                if "не принял токен" in str(ex):
                    log(f"getUpdates: {ex}")
                    self.on_status(f"Бот остановлен: {ex}")
                    return
                if str(ex).startswith("Конфликт"):
                    # бот уже работает в другой копии программы (обычно на другом компьютере с общей базой):
                    # эта копия не мешает ей и проверяет раз в 5 минут, не освободился ли бот
                    conflicts += 1
                    if conflicts == 2:
                        log("Бот работает в другой копии программы (на другом компьютере) — здесь он ожидает и "
                            "подключится сам, когда та копия будет закрыта")
                    self.on_status("Бот работает на другом компьютере — здесь он подключится, когда там программа "
                                   "будет закрыта")
                    self.stop_flag.wait(15 if conflicts < 2 else 300)
                    continue
                conflicts = 0
                log(f"getUpdates: {ex}")
                self.on_status(f"Ошибка связи с Telegram, повтор через 15 с: {ex}")
                time.sleep(15)
                continue
            except Exception:
                log("getUpdates: " + traceback.format_exc())
                time.sleep(15)
                continue
            if conflicts:
                conflicts = 0
                self.on_status(self.status_text())
            for u in ups:
                if self.stop_flag.is_set():
                    break
                offset = u["update_id"] + 1
                from . import license as LIC
                try:
                    with LIC.paid_operation(self.db):
                        self.handle(u)
                except LIC.LicenseDenied:
                    self.stop_flag.set()
                    break
                except Exception:
                    log(traceback.format_exc())
                    try:
                        chat = (u.get("message") or (u.get("callback_query") or {}).get("message") or {}).get("chat", {})
                        if chat.get("id"):
                            self.api.send(chat["id"], "Произошла ошибка при обработке команды; подробности записаны "
                                                      "в журнал программы (bot.log).")
                    except Exception:
                        pass
        self.on_status("Бот остановлен")

    def status_text(self):
        if any(u["role"] == "owner" for u in self.db.tg_users()):
            n = len(self.db.tg_users()) + len(self.db.tg_groups())
            return f"Бот @{self.username} работает. Подключено пользователей и групп: {n}."
        return (f"Бот @{self.username} работает, но владелец ещё не привязан. Откройте @{self.username} в Telegram "
                f"и отправьте: /start {self.db.get_setting('tg_pair_code', '')}")

    # ---------- доступ ----------
    def is_owner(self, user_id):
        u = self.db.tg_user(user_id)
        return bool(u and u["role"] == "owner")

    def allowed(self, chat, user_id):
        if chat["type"] == "private":
            return self.db.tg_user(user_id) is not None
        return self.db.tg_group(chat["id"]) is not None

    # ---------- разбор входящих ----------
    def handle(self, u):
        if "callback_query" in u:
            return self.on_callback(u["callback_query"])
        m = u.get("message")
        if m and "document" in m:
            from . import telegram_channel
            if telegram_channel.receive_document(self, m):
                return
        if not m or "text" not in m:
            return
        chat, frm = m["chat"], m.get("from", {})
        text = m["text"].strip()
        cmd, arg = "", text
        if text.startswith("/"):
            head, _, arg = text.partition(" ")
            cmd, _, target = head[1:].partition("@")
            if target and self.username and target.lower() != self.username.lower():
                return
            cmd = cmd.lower(); arg = arg.strip()

        user = self.db.tg_user(frm.get("id")) if chat["type"] == "private" else None
        if user is not None and user["role"] == "client":      # доверитель — только свои дела
            from . import bot_clients
            return bot_clients.handle(self, chat, user, cmd, arg, text if not cmd else "")
        if cmd == "start":
            return self.cmd_start(chat, frm, arg)
        if cmd == "allowgroup":
            return self.cmd_allowgroup(chat, frm)
        if not self.allowed(chat, frm.get("id")):
            if chat["type"] == "private":
                self.api.send(chat["id"], "Доступ к боту не предоставлен. Попросите владельца выдать код приглашения "
                                          "и отправьте его так: /start КОД")
            return
        cid = chat["id"]
        st = self.state.get(cid)

        if cmd in ("stop", "cancel"):
            self.state.pop(cid, None)
            return self.api.send(cid, "Действие отменено.")
        text_modes = ("find", "add", "add_court", "add_client", "search_value", "search_period",
                      "search_court", "captcha", "save_title", "kp", "docs")
        if st and st.get("mode") in text_modes and (not cmd or cmd == "skip"):
            return self.on_state_reply(chat, frm, st, text if not cmd else "/skip")
        if cmd and st:
            self.state.pop(cid, None)

        handlers = {
            "help": lambda: self.api.send(cid, _help_text()), "find": lambda: self.cmd_find(cid, arg),
            "case": lambda: self.cmd_find(cid, arg), "hearings": lambda: self.cmd_hearings(cid, arg),
            "cases": lambda: self.cmd_cases(cid),
            "failed": lambda: self.send_case_list(cid, cases_by_state(self.db, "failed"), "Сбои проверки"),
            "deadlines": lambda: self.cmd_deadlines(cid),
            "gas": lambda: self.api.send(cid, __import__("courtmon.bot_views", fromlist=["x"]).gas_text(self.db)),
            "ics": lambda: self.cmd_ics(cid, chat, frm),
            "web": lambda: self.cmd_web(chat, frm),
            "changes": lambda: self.cmd_changes(cid, arg),
            "brief": lambda: __import__("courtmon.bot_briefs", fromlist=["x"]).handle(self, chat, cid, arg),
            "plan": lambda: __import__("courtmon.bot_briefs", fromlist=["x"]).handle_plan(self, chat, cid, arg),
            "writs": lambda: self.api.send(cid, *__import__("courtmon.bot_briefs", fromlist=["x"]).writs_text(self.db)),
            "money": lambda: self.api.send(cid, __import__("courtmon.bot_greeting", fromlist=["x"]).greeting_text(self.db)),
            "summary": lambda: self.api.send(cid, summary_text(self.db, with_plan=chat["type"] == "private")),
            "search": lambda: self.cmd_search(cid), "saved": lambda: self.cmd_saved(cid),
            "kp": lambda: self.cmd_kp(cid, arg),
            "docs": lambda: self.cmd_docs(cid, arg),
            "add": lambda: self.cmd_add(chat, frm, arg), "check": lambda: self.cmd_check(cid),
            "mute": lambda: self.cmd_mute(cid, 1), "unmute": lambda: self.cmd_mute(cid, 0),
            "invite": lambda: self.cmd_invite(cid, frm), "users": lambda: self.cmd_users(cid, frm),
            "invite_client": lambda: self.cmd_invite_client(cid, frm, arg),
            "denygroup": lambda: self.cmd_denygroup(chat, frm),
        }
        if cmd in handlers:
            return handlers[cmd]()
        if not cmd and chat["type"] == "private":
            return self.cmd_find(cid, text)
        if cmd:
            self.api.send(cid, "Неизвестная команда. Справка: /help")

    # ---------- регистрация ----------
    def cmd_start(self, chat, frm, code):
        uid, name = frm.get("id"), " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x) or frm.get("username", "")
        if chat["type"] != "private":
            return
        if self.db.tg_user(uid):
            return self.api.send(chat["id"], f"Здравствуйте, {e(name)}! Доступ уже предоставлен.\n\n" + _help_text())
        owners = [u for u in self.db.tg_users() if u["role"] == "owner"]
        pair = norm_code(self.db.get_setting("tg_pair_code"))
        code = norm_code(code)
        if not owners and not code:
            return self.api.send(chat["id"], "Бот ещё не привязан к владельцу. Откройте программу на компьютере: "
                                             "«Настройки» → «Telegram-бот» — там указан код привязки. Отправьте сюда: /start КОД")
        if code and self._too_many_fails(uid):
            return self.api.send(chat["id"], "Слишком много неверных кодов. Повторите попытку через час.")
        if code and not owners and pair and hmac.compare_digest(code.encode(), pair.encode()):
            self.db.tg_add_user(uid, name, "owner")
            self.db.set_setting("tg_pair_code", "")
            self.on_status(self.status_text())
            return self.api.send(chat["id"], "Вы зарегистрированы как <b>владелец</b> бота.\n\n" + _help_text())
        inv = self.db.tg_invite(code) if code else None
        role = self.db.tg_use_invite(code, uid) if code else None
        if role:
            client = inv["client"] if inv is not None and "client" in inv.keys() else None
            self.db.tg_add_user(uid, name, role, client)
            self.on_status(self.status_text())
            if role == "client":
                from . import bot_clients
                self.notify_owner(f"К боту подключился доверитель {e(name)} (дела: {e(client or '')}).")
                return self.api.send(chat["id"], "Доступ предоставлен.\n\n" + bot_clients.HELP)
            self.notify_owner(f"К боту подключился пользователь {e(name)}.")
            return self.api.send(chat["id"], "Доступ предоставлен.\n\n" + _help_text())
        if code:
            self._fails.setdefault(uid, []).append(time.time())
        self.api.send(chat["id"], "Код не принят. Отправьте /start и код приглашения, выданный владельцем.")

    def _too_many_fails(self, uid):
        """Ограничение перебора кодов: не более FAIL_LIMIT неверных кодов от пользователя за последний час
        (общего ограничения нет: иначе посторонний мог бы им заблокировать подключение коллег)."""
        hour = time.time() - 3600
        for k in list(self._fails):
            self._fails[k] = [t for t in self._fails[k] if t > hour]
            if not self._fails[k]:
                del self._fails[k]
        return len(self._fails.get(uid, [])) >= FAIL_LIMIT

    def cmd_invite(self, cid, frm):
        if not self.is_owner(frm.get("id")):
            return self.api.send(cid, "Выдавать приглашения может только владелец.")
        code = new_code()
        self.db.tg_new_invite(code)
        self.api.send(cid, f"Код приглашения (одноразовый, действует 48 часов):\n<code>{code}</code>\n\n"
                           f"Коллеге нужно открыть @{e(self.username)} и отправить:\n<code>/start {code}</code>")

    def cmd_invite_client(self, cid, frm, arg):
        if not self.is_owner(frm.get("id")):
            return self.api.send(cid, "Выдавать приглашения может только владелец.")
        client = (arg or "").strip()
        if not client:
            return self.api.send(cid, "Укажите доверителя так, как он записан в реестре: /invite_client Иванов И.И.")
        from . import bot_clients
        n = len(bot_clients.cases_of(self.db, client))
        code = new_code()
        self.db.tg_new_invite(code, "client", client)
        self.api.send(cid, f"Код для доверителя <b>{e(client)}</b> (дел в реестре: {n}; одноразовый, действует 48 часов):\n"
                           f"<code>{code}</code>\n\nДоверителю нужно открыть @{e(self.username)} и отправить:\n"
                           f"<code>/start {code}</code>\n\nОн увидит только свои дела: суд, судья, состояние, заседания, "
                           "движение дела и результат; внутренние сведения программы ему не показываются.")

    def cmd_users(self, cid, frm):
        if not self.is_owner(frm.get("id")):
            return self.api.send(cid, "Список пользователей доступен только владельцу.")
        lines, rows = ["<b>Пользователи</b>"], []
        for u in self.db.tg_users():
            role = {"owner": "владелец", "client": f"доверитель ({e(u['client'] or '')})"}.get(u["role"], "коллега")
            lines.append(f"• {e(u['name'])} — {role}"
                         + (" (уведомления выкл.)" if u["muted"] else ""))
            if u["role"] != "owner":
                rows.append([{"text": f"Удалить: {u['name'][:30]}", "callback_data": f"du:{u['user_id']}"}])
        groups = self.db.tg_groups()
        lines.append("\n<b>Группы</b>" if groups else "\nГрупп нет.")
        for g in groups:
            lines.append(f"• {e(g['title'])}" + (" (уведомления выкл.)" if g["muted"] else ""))
            rows.append([{"text": f"Отключить группу: {g['title'][:25]}", "callback_data": f"dg:{g['chat_id']}"}])
        self.api.send(cid, "\n".join(lines), buttons=rows or None)

    def cmd_allowgroup(self, chat, frm):
        if chat["type"] == "private":
            return self.api.send(chat["id"], "Эту команду нужно отправить в группе, куда добавлен бот.")
        if not self.is_owner(frm.get("id")):
            return self.api.send(chat["id"], "Разрешить работу в группе может только владелец бота.")
        self.db.tg_add_group(chat["id"], chat.get("title", "группа"))
        self.api.send(chat["id"], "Бот разрешён в этой группе. Уведомления об изменениях и утренняя сводка "
                                  "будут приходить сюда.\n\n" + _help_text())

    def cmd_denygroup(self, chat, frm):
        if chat["type"] == "private" or not self.is_owner(frm.get("id")):
            return
        self.db.tg_remove_group(chat["id"])
        self.api.send(chat["id"], "Доступ бота в этой группе отозван.")

    def cmd_mute(self, cid, muted):
        self.db.tg_set_muted(cid, muted)
        self.api.send(cid, "Уведомления в этом чате отключены." if muted else "Уведомления в этом чате включены.")

    def notify_owner(self, text):
        for u in self.db.tg_users():
            if u["role"] == "owner":
                try:
                    self.api.send(u["user_id"], text)
                except TgError:
                    pass

    # ---------- реестр ----------
    def cmd_deadlines(self, cid):
        from .bot_views import deadline_lines
        lines = deadline_lines(self.db, 30)
        self.api.send(cid, "<b>Процессуальные сроки на 30 дней</b>\n" + "\n".join(lines) if lines
                      else "Невыполненных процессуальных сроков на ближайшие 30 дней нет.")

    def send_case_list(self, cid, cases, title, empty="Ничего не найдено."):
        """Результаты выводятся цепочками: одно дело во всех инстанциях — одна запись."""
        if not cases:
            return self.api.send(cid, empty)
        groups, _ = group_chains(self.db, cases)
        if len(groups) == 1:
            ms = groups[0]
            if len(ms) == 1:
                return self.api.send(cid, case_card(self.db, ms[0]), buttons=case_buttons(ms[0]))
            text, ms = chain_card(self.db, ms[-1]["id"])
            return self.api.send(cid, text, buttons=chain_buttons(ms))
        if len(groups) > LIMIT:
            flat = [c for g in groups for c in g]
            self.api.document(cid, xlsx_cases(flat), f"{title[:40]} {datetime.now():%Y-%m-%d}.xlsx",
                              caption=f"{title}: дел (цепочек) — {len(groups)}, перечень — в файле.")
        lines, btn = [f"<b>{e(title)}</b> ({len(groups)})"], []
        for i, ms in enumerate(groups[:LIMIT], 1):
            lines.append(f"{i}. {chain_line(ms)}")
            btn.append({"text": f"{i}. {(ms[-1]['number'] or ms[-1]['uid'] or '')[:20]}",
                        "callback_data": f"ch:{ms[-1]['id']}" if len(ms) > 1 else f"cs:{ms[0]['id']}"})
        self.api.send(cid, "\n".join(lines), buttons=[btn[i:i + 2] for i in range(0, len(btn), 2)])

    def cmd_find(self, cid, arg):
        if not arg:
            self.state[cid] = {"mode": "find"}
            return self.api.send(cid, "Что ищем? Ответьте на это сообщение: фамилия доверителя или стороны, номер, УИД, суд.",
                                 force_reply=True)
        self.send_case_list(cid, search_cases(self.db, arg), f"Поиск «{arg}»")

    def cmd_kp(self, cid, arg):
        """Поиск в СПС КонсультантПлюс (API): документы с действующей редакцией, фрагмент текста и ссылка."""
        from . import bot_consultant
        if not arg:
            self.state[cid] = {"mode": "kp"}
            return self.api.send(cid, bot_consultant.search_text(self.db, ""), force_reply=True)
        self.api.send(cid, bot_consultant.search_text(self.db, arg))

    def cmd_docs(self, cid, arg):
        """Поиск по содержимому документов в папках дел («Поиск по документам» и опись дел)."""
        if not arg:
            self.state[cid] = {"mode": "docs"}
            return self.api.send(cid, "Что ищем в документах дел? Ответьте на это сообщение: слова или фраза "
                                      "(например, «приказ об увольнении за прогул»).", force_reply=True)
        self.api.send(cid, docs_text(self.db, arg))

    def cmd_web(self, chat, frm):
        """Адрес веб-версии — только владельцу и только в личном чате (по адресу открывается страница входа)."""
        u = self.db.tg_user(frm.get("id"))
        if chat["type"] != "private" or not u or u["role"] != "owner":
            return self.api.send(chat["id"], "Адрес веб-версии выдаётся только владельцу в личном чате с ботом.")
        stable = self.db.get_setting("web_stable_url", "")
        url = stable or self.db.get_setting("web_url", "")
        if not url:
            return self.api.send(chat["id"], "Веб-версия не запущена: включите её в программе на компьютере — "
                                             "«Настройки» → «Веб-версия для телефона».")
        if stable:
            return self.api.send(chat["id"], "🌐 <b>Веб-версия программы</b> — постоянный адрес:\n" + e(url)
                                 + "\n\nНа iPhone: откройте ссылку в Safari → «Поделиться» → «На экран „Домой“». "
                                   "Адрес не меняется при обновлении программы и перезагрузке компьютера.")
        at = self.db.get_setting("web_url_at", "")
        self.api.send(chat["id"], "🌐 <b>Веб-версия программы</b>\n" + e(url)
                      + (f"\nадрес получен {e(at)}" if at else "")
                      + "\n\nЭтот адрес временный и меняется при перезапуске туннеля. Чтобы адрес был постоянным "
                        "(для значка на экране «Домой»), задайте его в программе: «Настройки» → «Веб-версия для "
                        "телефона» → «Постоянный адрес».")

    def cmd_ics(self, cid, chat=None, frm=None):
        from . import license as LIC
        if LIC.COMMERCIAL_BUILD:
            from . import telegram_ics_scope as S
            if not chat or chat.get("id") != cid:
                return
            admitted = S.message_grant(self.db, chat, frm or {})
            if admitted is None:
                return
            detailed = admitted.scope == S.DETAILS
            body = _commercial_hearing_ics(self.db, cid, details=detailed)
            # Do not send previously prepared data after a grant/scope/account changes.
            if S.message_grant(self.db, chat, frm or {}) != admitted:
                return
            if body is None:
                return self.api.send(cid, _COMMERCIAL_ICS_EMPTY)
            caption = "Разовый календарь по последним успешным проверкам. Номер дела и название суда добавлены только при подтверждённом совпадении с карточкой. Без имён, внутренних сроков, заметок и ссылок. Файл не обновляется." if detailed else _COMMERCIAL_ICS_CAPTION
            return self.api.document(cid, body, "court-hearings.ics", caption=caption)
        from . import calendar_sync as CAL
        url = CAL.feed_url(self.db) if CAL.feed_enabled(self.db) else ""
        if url:
            self.api.send(cid, "<b>Календарь по подписке</b> — заседания и сроки обновляются сами:\n"
                               f"<code>{e(url)}</code>\n\nСкопируйте ссылку (нажмите на неё). {e(CAL.IPHONE_HOWTO)}")
        self.api.document(cid, CAL.ics_bytes(self.db), "Судебные дела.ics",
                          caption=("Разовый файл (без обновлений): в Telegram на iPhone нажмите «Поделиться» → «Почта» и "
                                   "отправьте письмо себе; в письме нажмите на вложение — Календарь предложит «Добавить все». "
                                   + ("" if url else "Чтобы календарь обновлялся сам, включите «Календарь по ссылке» "
                                                    "в настройках программы.")))

    def cmd_hearings(self, cid, arg):
        p = parse_period(arg)
        if not p:
            return self.api.send(cid, "Не понял период. Примеры: /hearings сегодня, /hearings 01.10, /hearings 01.10-15.10")
        start, end = p
        hs = hearings(self.db, start, end)
        label = f"{start:%d.%m.%Y}" + (f" – {(end - timedelta(days=1)):%d.%m.%Y}" if end - start > timedelta(days=1) else "")
        if not hs:
            return self.api.send(cid, f"Заседаний {label} нет.")
        if len(hs) > 25:
            self.api.document(cid, xlsx_rows(["Дата и время", "Номер дела", "Доверитель", "Суд", "Судья", "Событие", "Ссылка"],
                                             [(hearing_time_label(dt, include_year=True), c["number"], c["client"], c["court_name"], c["judge"], n, c["url"])
                                              for dt, c, n, _ in hs], "Заседания"),
                              f"Заседания {label}.xlsx", caption=f"Заседаний: {len(hs)}")
        lines = [f"<b>Заседания {label}</b> ({len(hs)})"] + hearing_lines(self.db, hs[:25])
        self.api.send(cid, "\n".join(lines))

    def cmd_cases(self, cid):
        rows = [[{"text": "В производстве", "callback_data": "st:В производстве"},
                 {"text": "Приостановлено", "callback_data": "st:Приостановлено"}],
                [{"text": "Рассмотрено", "callback_data": "st:Рассмотрено"},
                 {"text": "Обжалуется", "callback_data": "st:Обжалуется"}],
                [{"text": "Давно не проверялись", "callback_data": "st:stale"},
                 {"text": "Сбои проверки", "callback_data": "st:failed"}],
                [{"text": "Архив", "callback_data": "st:Архив"},
                 {"text": "Все дела (Excel)", "callback_data": "st:all"}]]
        self.api.send(cid, "Выберите состояние:", buttons=rows)

    def cmd_changes(self, cid, arg):
        try:
            days = max(1, min(90, int(arg))) if arg else 1
        except ValueError:
            days = 1
        since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        ch = self.db.changes_since(since)
        if not ch:
            return self.api.send(cid, f"Изменений за {days} дн. нет.")
        if len(ch) > 40:
            self.api.document(cid, xlsx_rows(["Дата", "Номер дела", "Доверитель", "Суд", "Вид", "Изменение", "Ссылка"],
                                             [(x["detected_at"], x["number"], x["client"], x["court_name"], x["kind"],
                                               x["description"], x["url"]) for x in ch], "Изменения"),
                              f"Изменения за {days} дн.xlsx", caption=f"Изменений: {len(ch)}")
        lines = [f"<b>Изменения за {days} дн.</b>"] + grouped_changes(
            self.db, [(x["case_id"], x["kind"], x["description"]) for x in ch[-40:]])
        self.api.send(cid, "\n".join(lines))

    # ---------- кнопки ----------
    def on_callback(self, q):
        msg = q.get("message") or {}
        chat = msg.get("chat", {})
        frm = q.get("from", {})
        self.api.answer(q["id"])
        if not chat or not self.allowed(chat, frm.get("id")):
            return
        cid = chat["id"]
        kind, _, val = (q.get("data") or "").partition(":")
        user = self.db.tg_user(frm.get("id")) if chat.get("type") == "private" else None
        if user is not None and user["role"] == "client":
            from . import bot_clients
            return bot_clients.on_callback(self, chat, user, kind, val)
        st = self.state.get(cid)
        if kind == "ch":
            text, ms = chain_card(self.db, int(val))
            return self.api.send(cid, text, buttons=chain_buttons(ms))
        if kind == "cc":
            ms, _ = chains.members(self.db, int(val))
            return self.run_check(cid, [x["id"] for x in ms])
        if kind == "ap":
            return self.find_appeal(cid, int(val))
        if kind == "al":
            return self.add_appeal(cid, val)
        if kind == "rp":
            return self.send_report(cid, int(val))
        if kind in ("pl", "pd"):
            from . import bot_briefs
            from . import plan as PL
            if chat.get("type") != "private":
                return self.api.send(cid, "План к заседанию показывается только в личном чате с ботом.")
            if kind == "pd":
                row = self.db.conn.execute("SELECT * FROM hearing_plan WHERE id = ?", (int(val),)).fetchone()
                if row is None:
                    return self.api.send(cid, "Пункт плана не найден.")
                PL.set_done(self.db, row["id"], not row["done"])
                val = row["case_id"]
            c = self.db.case(int(val))
            if not c:
                return self.api.send(cid, "Дело не найдено.")
            return self.api.send(cid, bot_briefs.plan_text(self.db, c), buttons=bot_briefs.plan_buttons(self.db, c))
        if kind == "br":
            from . import bot_briefs
            c = self.db.case(int(val))
            if chat.get("type") != "private":
                return self.api.send(cid, "Сводки по делам показываются только в личном чате с ботом.")
            return bot_briefs.send(self.api, self.db, cid, c) if c else self.api.send(cid, "Дело не найдено.")
        if kind in ("cs", "ev", "ac", "ck", "mt"):
            c = self.db.case(int(val))
            if not c:
                return self.api.send(cid, "Дело не найдено (возможно, удалено).")
            if kind == "cs":
                return self.api.send(cid, case_card(self.db, c), buttons=case_buttons(c))
            if kind == "ev":
                return self.api.send(cid, events_text(self.db, c))
            if kind == "ac":
                return self.send_acts(cid, c)
            if kind == "ck":
                return self.run_check(cid, [c["id"]])
            if kind == "mt":
                self.db.update_case_fields(c["id"], monitored=0 if c["monitored"] else 1)
                c = self.db.case(c["id"])
                return self.api.send(cid, "Отслеживание " + ("включено." if c["monitored"] else "выключено."),
                                     buttons=case_buttons(c))
        if kind == "st":
            cases = cases_by_state(self.db, val)
            title = {"stale": "Давно не проверялись", "all": "Все дела", "failed": "Сбои проверки (сведения могут быть неактуальны)"}.get(val, val)
            if val == "all" and cases:
                return self.api.document(cid, xlsx_cases(cases), f"Реестр дел {datetime.now():%Y-%m-%d}.xlsx",
                                         caption=f"Всего дел: {len(cases)}")
            return self.send_case_list(cid, cases, title)
        if kind == "du" and self.is_owner(frm.get("id")):
            self.db.tg_remove_user(int(val)); return self.api.send(cid, "Пользователь удалён.")
        if kind == "dg" and self.is_owner(frm.get("id")):
            self.db.tg_remove_group(int(val)); return self.api.send(cid, "Группа отключена.")
        if kind in ("sk", "sc", "sp", "sg", "sx", "sa", "ss", "sv", "sd", "ai"):
            return self.on_search_callback(chat, frm, kind, val, st)

    def send_report(self, cid, case_id):
        """Сводный отчёт по делу во всех инстанциях — файлом Word (формируется в фоне)."""
        self.api.send(cid, "Формирую сводный отчёт по делу во всех инстанциях…")

        def work():
            import tempfile
            from . import dossier
            try:
                db = Database(db_path())
                path = Path(tempfile.mkdtemp()) / dossier.report_path(db, case_id).name
                dossier.make_report(db, case_id, path)
                self.api.document(cid, path.read_bytes(), path.name,
                                  caption="Все инстанции, общая хронология и тексты сохранённых судебных актов")
            except Exception as ex:  # noqa
                log(f"Сводный отчёт: {ex}")
                self.api.send(cid, f"Не удалось сформировать отчёт: {e(ex)}")
        threading.Thread(target=work, daemon=True).start()

    def send_acts(self, cid, c):
        acts = self.db.acts(c["id"])
        if not acts:
            return self.api.send(cid, "Сохранённых судебных актов по делу нет.")
        for a in acts[-5:]:
            try:
                with open(a["saved_path"], "rb") as f:
                    self.api.document(cid, f.read(), a["saved_path"].replace("\\", "/").split("/")[-1], caption=a["name"])
            except OSError:
                self.api.send(cid, f"Файл акта «{e(a['name'])}» не найден на компьютере; ссылка: {e(a['url'])}")

    # ---------- другие инстанции ----------
    def find_appeal(self, cid, case_id):
        c = self.db.case(case_id)
        self.api.send(cid, "Ищу дело с этим УИД в первой инстанции, апелляции и кассации…")
        try:
            found, errors = monitor.find_all_instances(sudrf.Session(), self.db, c)
        except sudrf.SudrfError as ex:
            return self.api.send(cid, e(ex))
        if errors:
            self.api.send(cid, "Не удалось проверить:\n" + "\n".join("• " + e(x) for x in errors[:8]))
        if not found:
            return self.api.send(cid, "Других инстанций с этим УИД, которых ещё нет в реестре, не найдено.")
        self.state[cid] = {"mode": "appeal", "base": case_id, "found": found}
        for i, (court, url, card) in enumerate(found):
            last = card.events[-1] if card.events else None
            self.api.send(cid, f"<b>{e(card.number)}</b>{link(url)} — {e(court['name'])} ({e(card.title)})"
                               + (f"\nПоследнее событие: {e(last.date)} {e(last.name)}" + (f" — {e(last.result)}" if last.result else "") if last else ""),
                          buttons=[[{"text": "В мониторинг", "callback_data": f"al:{i}"}, {"text": "Открыть на сайте", "url": url}]])

    def add_appeal(self, cid, idx):
        st = self.state.get(cid)
        if not st or st.get("mode") != "appeal":
            return self.api.send(cid, "Результаты устарели, повторите поиск.")
        court, url, card = st["found"][int(idx)]
        new_id = monitor.add_linked_case(self.db, self.db.case(st["base"]), court, url, card)
        self.api.send(cid, "Дело добавлено в мониторинг и включено в цепочку.")
        self.run_check(cid, [new_id])

    # ---------- проверка ----------
    def cmd_check(self, cid):
        ids = [c["id"] for c in self.db.cases() if c["monitored"]]
        if not ids:
            return self.api.send(cid, "Нет дел, отмеченных для отслеживания.")
        self.run_check(cid, ids)

    def run_check(self, cid, ids):
        if not self.lock.acquire(blocking=False):
            return self.api.send(cid, "Проверка уже выполняется, дождитесь её окончания.")
        self.api.send(cid, f"Проверяю дел: {len(ids)}. Изменения придут отдельными уведомлениями.")

        def work():
            ldb = None
            try:
                from . import license as LIC
                ldb = Database(db_path())      # своё соединение с базой для этого потока
                # The command handler returns before this worker starts. Admit the worker itself.
                with LIC.paid_operation(ldb):
                    res = run_checks(ids, cancel=self.stop_flag)
                    if monitoring_stopped(ldb, self.stop_flag):
                        return
                    broadcast_changes(self.api, ldb, res, cancel=self.stop_flag)
                    from .bot_views import SERVICE_KINDS
                    real = [x for x in res["changes"] if (x[2] or "").partition(": ")[0] not in SERVICE_KINDS]
                    msg = f"Проверка завершена. Проверено: {res['checked']}, изменений: {len(real)}."
                    if res["need_card"]:
                        names = [monitor.case_label(x) for x in (ldb.case(i) for i in res["need_card"]) if x]
                        msg += ("\nНе удалось открыть карточку на сайте суда (нужна ссылка на страницу дела — "
                                "укажите её в карточке дела в программе):\n" + "\n".join(f"– {e(n)}" for n in names[:10]))
                    if not monitoring_stopped(ldb, self.stop_flag):
                        self.api.send(cid, msg)          # сбои проверки — в журнале программы, не в Telegram
            except Exception:
                log(traceback.format_exc())
            finally:
                try:
                    if ldb is not None:
                        ldb.conn.close()
                finally:
                    self.lock.release()
        threading.Thread(target=work, daemon=True).start()

    # ---------- добавление дела ----------
    def cmd_add(self, chat, frm, arg):
        cid = chat["id"]
        from . import batch
        many = batch.parse_lines(arg or "")
        if len(many) > 1:
            return self.add_batch(cid, many)
        if not arg:
            self.state[cid] = {"mode": "add"}
            return self.api.send(cid, "Ответьте ссылкой на карточку дела, УИД или номером дела.", force_reply=True)
        r = detect(arg)
        if r["kind"] == "unknown":
            return self.api.send(cid, "Не распознано. Пришлите ссылку на карточку дела, УИД (вида 50RS0021-01-2026-004051-02) или номер.")
        data = {"category": CATEGORIES[0], "number": r["number"] or "", "uid": r["uid"] or "", "url": r["url"] or "",
                "state": "В производстве", "monitored": 1}
        if r["platform"] in ("vsrf", "ksrf") and not r["url"]:
            court = next((x for x in self.db.courts() if x["platform"] == r["platform"]), None)
            if court:
                data["court_id"] = court["id"]
                data["instance"] = "Верховный Суд РФ" if r["platform"] == "vsrf" else "Конституционный Суд РФ"
                return self.ask_client(cid, data)
        if r["url"]:
            from urllib.parse import urlparse
            host = urlparse(r["url"]).netloc
            court = self.db.court_by_host(host)
            from . import mosgorsud as MG
            if not court and MG.is_card_url(r["url"]):
                try:
                    card = MG.fetch_card(sudrf.Session(), r["url"])
                except sudrf.SudrfError as ex:
                    return self.api.send(cid, f"Не удалось открыть карточку дела: {e(ex)}")
                court = self.db.mos_court(r["url"], card.court_name)
                data["number"] = data["number"] or card.number
                data["uid"] = data["uid"] or card.uid
            if not court and host.endswith("sudrf.ru"):
                try:
                    card = sudrf.parse_card(sudrf.Session().get(r["url"]), r["url"])
                except sudrf.SudrfError as ex:
                    return self.api.send(cid, f"Не удалось открыть карточку дела: {e(ex)}")
                court = self.db.ensure_court(r["url"], card)
                self.api.send(cid, f"Суд «{e(court['name'])}» ({e(court['region'])}) добавлен в справочник автоматически.")
            if not court:
                return self.api.send(cid, "По этой ссылке суд определить не удалось: поддерживаются сайты судов на sudrf.ru, "
                                          "карточки дел mos-gorsud.ru, сайты Верховного Суда (vsrf.ru) и Конституционного Суда (ksrf.ru).")
            data["court_id"] = court["id"]
            return self.ask_client(cid, data)
        self.state[cid] = {"mode": "add_court", "data": data}
        self.api.send(cid, "Ответьте частью наименования суда (например: Красногорский, Бутырский, Второй кассационный).",
                      force_reply=True)

    def add_batch(self, cid, items):
        """Несколько ссылок в одном сообщении: /add и ссылки, каждая с новой строки (можно «ссылка ; доверитель ; статус»)."""
        from . import batch
        self.api.send(cid, f"Добавляю дел: {len(items)}. Это займёт около {max(1, len(items) * 4 // 60)} мин.; итог пришлю.")

        def work():
            db = Database(db_path())
            res = batch.add_many(db, items, {"monitored": True})
            text = "<b>Пакетное добавление</b>\n" + e(batch.summary(res))
            if len(res) <= LIMIT:
                text += "\n" + "\n".join(f"• {e(n or 'дело')}{link(u)} — {e(r)}" for u, r, c, n, _ in res)
                self.api.send(cid, text)
            else:
                self.api.send(cid, text)
                self.api.document(cid, xlsx_rows(["Результат", "Суд", "Номер дела", "Ссылка"],
                                                 [(r, c, n, u) for u, r, c, n, _ in res], "Добавление"),
                                  f"Добавление дел {datetime.now():%Y-%m-%d %H-%M}.xlsx")
        threading.Thread(target=work, daemon=True).start()

    def ask_client(self, cid, data):
        self.state[cid] = {"mode": "add_client", "data": data}
        self.api.send(cid, "Укажите доверителя (ответьте на сообщение) или отправьте /skip.", force_reply=True)

    def finish_add(self, cid, data):
        new_id = self.db.save_case(data)
        self.state.pop(cid, None)
        c = self.db.case(new_id)
        self.api.send(cid, "Дело добавлено в мониторинг.\n\n" + case_card(self.db, c), buttons=case_buttons(c))
        court = self.db.court(c["court_id"]) if c["court_id"] else None
        if c["url"] or c["uid"] or (court and court["platform"] in ("vsrf", "ksrf") and c["number"]):
            self.run_check(cid, [new_id])
        else:
            if court and court["url"] and court["platform"] == "sudrf":
                self.start_site_search(cid, {"number": c["number"]}, [court["id"]], find_card_for=new_id,
                                       category=c["category"])
            else:
                self.api.send(cid, "Для проверки нужна ссылка на карточку дела или УИД: добавьте их в карточке дела в программе.")

    # ---------- ответы в диалогах ----------
    def on_state_reply(self, chat, frm, st, text):
        cid = chat["id"]
        mode = st["mode"]
        if mode == "kp":
            self.state.pop(cid, None); return self.cmd_kp(cid, "" if text == "/skip" else text)
        if mode == "docs":
            self.state.pop(cid, None); return self.cmd_docs(cid, "" if text == "/skip" else text)
        if mode == "find":
            self.state.pop(cid, None); return self.cmd_find(cid, text)
        if mode == "add":
            self.state.pop(cid, None); return self.cmd_add(chat, frm, text)
        if mode == "add_court":
            q = text.lower().replace("ё", "е")
            found = [c for c in self.db.courts() if q in c["name"].lower().replace("ё", "е")]
            if not found:
                return self.api.send(cid, "Суд не найден. Ответьте иначе или /stop.", force_reply=True)
            if len(found) == 1:
                st["data"]["court_id"] = found[0]["id"]; return self.ask_client(cid, st["data"])
            rows = [[{"text": c["name"][:60], "callback_data": f"ai:{c['id']}"}] for c in found[:10]]
            return self.api.send(cid, "Уточните суд:", buttons=rows)
        if mode == "add_client":
            if text != "/skip":
                st["data"]["client"] = text[:200]
            return self.finish_add(cid, st["data"])
        if mode == "search_value":
            return self.search_value(cid, st, text)
        if mode == "search_period":
            return self.search_own_period(cid, st, text)
        if mode == "search_court":
            q = text.lower().replace("ё", "е")
            found = [c for c in self.site_courts() if q in c["name"].lower().replace("ё", "е")]
            if not found:
                return self.api.send(cid, "Суд не найден среди судов с известным адресом сайта. Ответьте иначе или /stop.",
                                     force_reply=True)
            rows = [[{"text": c["name"][:60], "callback_data": f"sx:{c['id']}"}] for c in found[:10]]
            return self.api.send(cid, "Выберите суд:", buttons=rows)
        if mode == "captcha":
            if text == "/skip":
                st["skipped"].append(st["court_name"]); st["idx"] += 1
                return self.search_next(cid)
            return self.search_submit(cid, st, re.sub(r"\D", "", text))
        if mode == "save_title":
            return self.save_search(cid, st, text)

    # ---------- поиск на сайтах судов ----------
    def site_courts(self, only_enabled=False):
        return [c for c in self.db.courts(only_enabled=only_enabled) if c["platform"] == "sudrf" and c["url"]]

    def cmd_search(self, cid):
        self.state[cid] = {"mode": "search_menu", "criteria": {}}
        rows = [[{"text": "Гражданские", "callback_data": "sk:civil"}, {"text": "Административные (КАС)", "callback_data": "sk:admin"}],
                [{"text": "Уголовные", "callback_data": "sk:criminal"}, {"text": "Материалы (УПК)", "callback_data": "sk:material"}]]
        self.api.send(cid, "<b>Поиск на сайтах судов</b>\nВид дел (картотека):", buttons=rows)

    def on_search_callback(self, chat, frm, kind, val, st):
        cid = chat["id"]
        if kind == "ai" and st and st.get("mode") == "add_court":
            st["data"]["court_id"] = int(val); return self.ask_client(cid, st["data"])
        if kind == "sk":
            st = self.state.setdefault(cid, {"criteria": {}})
            st["category"] = K.KINDS[val]
            rows = [[{"text": t if not (val == "criminal" and k == "name") else "Фамилия лица (подсудимого)",
                      "callback_data": f"sc:{k}"}] for k, t in SEARCH_CRITERIA]
            return self.api.send(cid, "Критерий поиска:", buttons=rows)
        if kind == "sc":
            st = self.state.setdefault(cid, {"criteria": {}})
            st.update(mode="search_value", key=val)
            label = dict(SEARCH_CRITERIA)[val]
            return self.api.send(cid, f"Ответьте: {label.lower()}.", force_reply=True)
        if kind == "sv":
            return self.run_saved(cid, int(val))
        if kind == "sd":
            self.db.conn.execute("DELETE FROM saved_searches WHERE id = ?", (int(val),)); self.db.commit()
            return self.api.send(cid, "Сохранённый запрос удалён.")
        if not st:
            return self.api.send(cid, "Диалог поиска устарел. Начните заново: /search")
        if kind == "sp":
            today = msk_now()
            if val == "own":
                st["mode"] = "search_period"
                return self.api.send(cid, "Ответьте периодом поступления дел: 01.01.2026-30.09.2026", force_reply=True)
            if val == "y0":
                st["criteria"].update(entry_from=f"01.01.{today.year}", entry_to=f"{today:%d.%m.%Y}")
            elif val == "12m":
                st["criteria"].update(entry_from=f"{today - timedelta(days=365):%d.%m.%Y}", entry_to=f"{today:%d.%m.%Y}")
            return self.ask_courts(cid)
        if kind == "sg":
            courts = self.site_courts(only_enabled=True)
            if val == "msk":
                courts = [c for c in courts if c["region"] == "г. Москва" and c["level"] == "district"]
            elif val == "mo":
                courts = [c for c in courts if c["region"] == "Московская область" and c["level"] == "district"]
            elif val == "apl":
                courts = [c for c in courts if c["level"] == "regional"]
            elif val == "kas":
                courts = [c for c in courts if c["level"] == "cassation"]
            if st["criteria"].get("number_i"):
                courts = [c for c in courts if c["level"] in ("regional", "cassation")]
            elif val == "one":
                st["mode"] = "search_court"
                return self.api.send(cid, "Ответьте частью наименования суда.", force_reply=True)
            if not courts:
                return self.api.send(cid, "В этой группе нет судов с известным адресом сайта. Адреса появляются, "
                                          "когда дело суда добавлено по ссылке, или вносятся на вкладке «Суды».")
            return self.start_site_search(cid, st["criteria"], [c["id"] for c in courts])
        if kind == "sx":
            return self.start_site_search(cid, st["criteria"], [int(val)])
        if kind == "sa":
            return self.add_from_results(cid, st, int(val))
        if kind == "ss":
            st["mode"] = "save_title"
            return self.api.send(cid, "Ответьте названием запроса (например: «ООО Ромашка — все суды»).", force_reply=True)

    def search_value(self, cid, st, text):
        key = st["key"]
        v = text.strip()
        if key in ("inn", "ogrn", "ogrnip"):
            v = re.sub(r"\D", "", v)
            if len(v) not in (10, 12, 13, 15):
                return self.api.send(cid, "Проверьте число цифр (ИНН — 10 или 12, ОГРН — 13, ОГРНИП — 15).", force_reply=True)
        if key == "uid":
            v = v.upper()
        if len(v) < 3:
            return self.api.send(cid, "Слишком коротко; ответьте ещё раз.", force_reply=True)
        st["criteria"][key] = v
        st["mode"] = "search_menu"
        if key == "number_i":
            return self.start_site_search(cid, st["criteria"], [c["id"] for c in self.site_courts(True)
                                                                 if c["level"] in ("regional", "cassation")])
        if key in ("number", "uid"):
            return self.ask_courts(cid)
        rows = [[{"text": t, "callback_data": f"sp:{k}"} for k, t in PERIODS[:2]],
                [{"text": t, "callback_data": f"sp:{k}"} for k, t in PERIODS[2:]]]
        self.api.send(cid, "Ограничить период поступления дел?", buttons=rows)

    def search_own_period(self, cid, st, text):
        m = re.match(r"\s*(\d{2}\.\d{2}\.\d{4})\s*[-–—]\s*(\d{2}\.\d{2}\.\d{4})\s*$", text)
        if not m:
            return self.api.send(cid, "Формат: 01.01.2026-30.09.2026", force_reply=True)
        st["criteria"].update(entry_from=m.group(1), entry_to=m.group(2))
        st["mode"] = "search_menu"
        self.ask_courts(cid)

    def ask_courts(self, cid):
        cs = self.site_courts(True)
        n = lambda reg: len([c for c in cs if c["region"] == reg and c["level"] == "district"])
        napl = len([c for c in cs if c["level"] == "regional"])
        nkas = len([c for c in cs if c["level"] == "cassation"])
        rows = [[{"text": f"Райсуды Москвы ({n('г. Москва')})", "callback_data": "sg:msk"},
                 {"text": f"Горсуды МО ({n('Московская область')})", "callback_data": "sg:mo"}],
                [{"text": f"Апелляция ({napl})", "callback_data": "sg:apl"},
                 {"text": f"Кассация ({nkas})", "callback_data": "sg:kas"}],
                [{"text": f"Все отмеченные ({len(cs)})", "callback_data": "sg:all"},
                 {"text": "Выбрать один суд", "callback_data": "sg:one"}]]
        self.api.send(cid, "Где искать? В скобках — число судов с известным адресом сайта. "
                           "Если сайт суда требует проверочный код, бот пришлёт картинку (у кассационных судов кода нет).", buttons=rows)

    def start_site_search(self, cid, criteria, court_ids, find_card_for=None, saved_id=None, category=None):
        category = category or (self.state.get(cid) or {}).get("category") or CATEGORIES[0]
        self.state[cid] = {"mode": "captcha", "criteria": dict(criteria), "courts": court_ids, "idx": 0, "category": category,
                           "results": [], "skipped": [], "errors": [], "session": sudrf.Session(),
                           "find_card_for": find_card_for, "saved_id": saved_id, "attempts": 0}
        crit = ", ".join(f"{dict(SEARCH_CRITERIA).get(k, k)}: {v}" for k, v in criteria.items()
                         if k in dict(SEARCH_CRITERIA))
        if criteria.get("entry_from"):
            crit += f"; поступление {criteria['entry_from']}–{criteria.get('entry_to', '')}"
        self.api.send(cid, f"Ищу ({e(crit)}) в судах: {len(court_ids)}.\nНа каждую капчу ответьте цифрами; "
                           "/skip — пропустить суд, /stop — прекратить.")
        self.search_next(cid)

    def search_next(self, cid):
        st = self.state.get(cid)
        if not st:
            return
        while st["idx"] < len(st["courts"]):
            court = self.db.court(st["courts"][st["idx"]])
            st["court_name"] = court["name"]
            kart = K.for_case(self.db, st.get("category", CATEGORIES[0]), court["level"])
            if not kart:
                st["errors"].append(f"{court['name']}: картотека для этого вида дел ещё не известна")
                st["idx"] += 1
                continue
            try:
                kart = sudrf.complete_kartoteka(st["session"], court["url"], kart)
                st["kart"] = kart
                html = st["session"].get(sudrf.search_form_url(court["url"], kart))
            except sudrf.SudrfError as ex:
                st["errors"].append(f"{court['name']}: {ex}"); st["idx"] += 1; continue
            png, cap_id = sudrf.extract_captcha(html)
            st["cap_id"] = cap_id
            if png:
                self.api.photo(cid, png, caption=f"Суд {st['idx'] + 1} из {len(st['courts'])}: {court['name']}.\n"
                                                 "Ответьте цифрами с картинки.")
                return
            return self.search_submit(cid, st, None)
        self.search_done(cid, st)

    def search_submit(self, cid, st, code):
        court = self.db.court(st["courts"][st["idx"]])
        kart = st["kart"]
        url = sudrf.search_url(court["url"], kart, captcha=code,
                               captchaid=st["session"].captcha_id(st.get("cap_id")), **st["criteria"])
        try:
            rows = sudrf.parse_search(st["session"].get(url), url)
        except sudrf.SudrfError as ex:
            if "проверочный код" in str(ex) and st["attempts"] < 2:
                st["attempts"] += 1
                self.api.send(cid, "Код не принят сайтом, пришлю новую картинку.")
                return self.search_next(cid)
            st["errors"].append(f"{court['name']}: {ex}")
            rows = []
        st["attempts"] = 0
        for r in rows:
            st["results"].append((court["id"], court["name"], r))
        st["idx"] += 1
        self.search_next(cid)

    def search_done(self, cid, st):
        results = st["results"]
        if st.get("find_card_for"):
            case_id = st["find_card_for"]
            c = self.db.case(case_id)
            self.state.pop(cid, None)
            court = self.db.court(c["court_id"]) if c and c["court_id"] else None
            row = (monitor.pick_row([r for court_id, _, r in results if court_id == c["court_id"]],
                                    number=c["number"], uid=c["uid"], session=st.get("session"),
                                    court_url=court["url"]) if court and court["platform"] == "sudrf" else None)
            if not c or not monitor.bind_sudrf_search_row(self.db, c, row):
                return self.api.send(cid, "Карточку дела однозначно определить не удалось. Добавьте ссылку на неё в программе.")
            return self.run_check(cid, [case_id])
        known = set()
        if st.get("saved_id"):
            srow = self.db.conn.execute("SELECT * FROM saved_searches WHERE id = ?", (st["saved_id"],)).fetchone()
            known = set(json.loads(srow["known"] or "[]"))
            all_urls = sorted(known | {r.url for _, _, r in results})
            self.db.conn.execute("UPDATE saved_searches SET known = ?, last_run = ? WHERE id = ?",
                                 (json.dumps(all_urls), datetime.now().strftime("%Y-%m-%d %H:%M"), st["saved_id"]))
            self.db.commit()
            results = [x for x in results if x[2].url not in known]
        st["results"] = results
        monitored = {c["url"] for c in self.db.cases() if c["url"]}
        head = f"<b>Поиск завершён.</b> Найдено{' новых' if st.get('saved_id') else ''} дел: {len(results)}."
        if st["skipped"]:
            head += f"\nПропущено судов: {len(st['skipped'])}."
        if st["errors"]:
            head += "\nОшибки:\n" + "\n".join("• " + e(x) for x in st["errors"][:10])
        if len(results) > LIMIT:
            self.api.document(cid, xlsx_rows(
                ["Суд", "Номер дела", "Поступило", "Категория / стороны", "Судья", "Решение", "Дата решения", "Ссылка"],
                [(n, r.number, r.entry_date, r.parties, r.judge, r.decision, r.decision_date, r.url) for _, n, r in results],
                "Поиск"), f"Поиск {datetime.now():%Y-%m-%d %H-%M}.xlsx", caption=head.replace("<b>", "").replace("</b>", ""))
            head = f"Первые {LIMIT} результатов:"
        self.api.send(cid, head)
        for i, (court_id, name, r) in enumerate(results[:LIMIT]):
            mark = "\n✅ уже в мониторинге" if r.url in monitored else ""
            text = (f"<b>{e(r.number)}</b>{link(r.url)} — {e(name)}\nпоступило {e(r.entry_date)}; судья {e(r.judge)}\n"
                    f"{e(r.parties)}" + (f"\nРешение: {e(r.decision)} ({e(r.decision_date)})" if r.decision else "") + mark)
            btn = [[{"text": "Открыть на сайте", "url": r.url}]]
            if r.url not in monitored:
                btn[0].insert(0, {"text": "В мониторинг", "callback_data": f"sa:{i}"})
            self.api.send(cid, text, buttons=btn)
        st["mode"] = "search_results"
        if not st.get("saved_id"):
            self.api.send(cid, "Сохранить этот запрос? При повторном выполнении бот покажет только новые дела.",
                          buttons=[[{"text": "Сохранить запрос", "callback_data": "ss:1"}]])

    def add_from_results(self, cid, st, i):
        if not st or i >= len(st.get("results", [])):
            return self.api.send(cid, "Результаты поиска устарели. Повторите поиск.")
        court_id, name, r = st["results"][i]
        level = self.db.court(court_id)["level"]
        data = {"category": st.get("category", CATEGORIES[0]), "court_id": court_id, "url": r.url, "number": r.number,
                "instance": {"regional": "Апелляция", "cassation": "Кассация"}.get(level, "Первая инстанция"),
                "parties": r.parties.replace("\n", "; "), "state": "В производстве", "monitored": 1}
        self.ask_client(cid, data)

    # ---------- сохранённые запросы ----------
    def save_search(self, cid, st, title):
        self.db.conn.execute(
            "INSERT INTO saved_searches(title, params, courts, known, created_at) VALUES (?,?,?,?,?)",
            (title[:100], json.dumps(dict(st["criteria"], _category=st.get("category")), ensure_ascii=False), json.dumps(st["courts"]),
             json.dumps(sorted({r.url for _, _, r in st["results"]})), datetime.now().strftime("%Y-%m-%d %H:%M")))
        self.db.commit()
        self.state.pop(cid, None)
        self.api.send(cid, f"Запрос «{e(title)}» сохранён. Выполнить повторно: /saved")

    def cmd_saved(self, cid):
        rows = self.db.conn.execute("SELECT * FROM saved_searches ORDER BY id").fetchall()
        if not rows:
            return self.api.send(cid, "Сохранённых запросов нет. Сохранить запрос можно после поиска /search.")
        lines, btn = ["<b>Сохранённые запросы</b>"], []
        for r in rows:
            lines.append(f"• {e(r['title'])} — судов: {len(json.loads(r['courts']))}; последний запуск: {e(r['last_run'] or r['created_at'])}")
            btn.append([{"text": f"Выполнить: {r['title'][:30]}", "callback_data": f"sv:{r['id']}"},
                        {"text": "Удалить", "callback_data": f"sd:{r['id']}"}])
        self.api.send(cid, "\n".join(lines), buttons=btn)

    def run_saved(self, cid, sid):
        r = self.db.conn.execute("SELECT * FROM saved_searches WHERE id = ?", (sid,)).fetchone()
        if not r:
            return self.api.send(cid, "Запрос не найден.")
        params = json.loads(r["params"])
        self.state[cid] = {"category": params.pop("_category", None) or CATEGORIES[0]}
        self.start_site_search(cid, params, json.loads(r["courts"]), saved_id=sid)


# ---------- общие функции для программы и бота ----------
def monitoring_stopped(db, cancel=None):
    """Stop admitting new court requests when a commercial lease ends or cancellation is requested."""
    from . import license as LIC
    return ((cancel is not None and cancel.is_set())
            or (LIC.COMMERCIAL_BUILD and not LIC.background_allowed(db)))


def _check_group(ids, cancel=None, checkpoint=None):
    """Проверка дел одного сайта - последовательно, со своей сессией и соединением с базой.

    ``checkpoint`` используется только группой КАД. Ручная проверка КАД прерывает
    оставшуюся часть этой группы без отметки сбоя; уже сохранённые изменения и
    параллельные группы других сайтов не затрагиваются."""
    from .kad_captcha import KadManualRequired, KadQueueAdapter, decode_checkpoint
    db = Database(db_path())
    session = None
    try:
        session = sudrf.Session()
        if session is not None and cancel is not None:
            session.monitor_cancel = cancel
        res = {"changes": [], "errors": [], "need_card": [], "partial": [], "checked": 0, "cancelled": 0, "waiting": [],
               "browser_errors": 0}
        existing = [db.case(cid) for cid in ids]
        is_kad = False
        for c in existing:
            if not c:
                continue
            url = (c["url"] or "").lower()
            if "sudrf.ru" in url or "mos-gorsud.ru" in url:
                continue                        # как monitor.check_case: адрес карточки переопределяет платформу суда
            court = db.court(c["court_id"]) if c["court_id"] else None
            if "kad.arbitr.ru" in url or (court and court["platform"] == "kad"):
                is_kad = True
                break
        if is_kad:
            queue = KadQueueAdapter(db, ids, checkpoint=decode_checkpoint(checkpoint))
            ids = queue.case_ids
            session.kad_queue = queue
        interrupted = False
        for cid in ids:
            if interrupted or monitoring_stopped(db, cancel):
                res["cancelled"] += 1
                continue
            c = db.case(cid)
            if not c:
                continue
            label = f"{c['number'] or c['uid'] or 'без номера'} ({c['court_name'] or 'суд не указан'})"
            try:
                if monitoring_stopped(db, cancel):
                    res["cancelled"] += 1
                    continue
                changes = monitor.check_case(session, db, c)
                c = db.case(cid)  # номер мог появиться после первой загрузки
                label = f"{c['number'] or c['uid'] or 'без номера'} ({c['court_name'] or 'суд не указан'})"
                for ch in changes:
                    res["changes"].append((label, c["client"], ch, c["url"], cid))
                res["checked"] += 1
                if c["check_status"] == monitor.CHECK_PARTIAL:
                    res["partial"].append(f"{label}: {c['check_error'] or 'неполная карточка'}")
            except KadManualRequired as ex:
                for waiting_id in ex.case_ids:
                    if waiting_id not in res["waiting"]:
                        res["waiting"].append(waiting_id)
                res["manual_site"] = ex.site
                break
            except Exception as ex:  # noqa
                _saved_before_fail(res, ex, label, c, cid)
                if isinstance(ex, getattr(monitor, "MonitoringInterrupted", ())):
                    # Don't resume the old group under a newly signed session.
                    interrupted = not is_kad
                    res["cancelled"] += 1
                    continue
                needs_card = isinstance(ex, monitor.NeedsCaptcha)
                if needs_card:
                    message = monitor.NO_CARD_TEXT
                elif isinstance(ex, sudrf.SudrfError):
                    message = str(ex)
                else:
                    message = f"непредвиденная ошибка — {ex}"
                if not _fail(db, res, cid, label, c, message, getattr(ex, "ordinary_guard", None)):
                    interrupted = True
                    res["cancelled"] += 1
                    continue
                res["browser_errors"] += int(bool(getattr(session, "browser_port", None)))
                if needs_card:
                    res["need_card"].append(cid)
                else:
                    res["errors"].append(f"{label}: {message}")
        return res
    finally:
        try:
            if session is not None:
                session.s.close()
        finally:
            db.conn.close()


def _saved_before_fail(res, ex, label, c, cid):
    """Изменения, которые apply_card успел сохранить и записать в журнал до сбоя (ex.saved_changes, W5-A), -
    в итог проверки для рассылки."""
    for ch in getattr(ex, "saved_changes", None) or []:
        res["changes"].append((label, c["client"], ch, c["url"], cid))


def _fail(db, res, cid, label, c, message, guard=None):
    try:
        changes = (monitor.record_check(db, cid, monitor.CHECK_ERROR, message) if guard is None else
                   monitor.guarded_status(db, cid, monitor.CHECK_ERROR, message, guard))
        for ch in changes:
            res["changes"].append((label, c["client"], ch, c["url"], cid))
    except monitor.MonitoringInterrupted:
        return False
    except Exception:  # noqa — учёт сбоя не должен прерывать проверку остальных дел
        pass
    return True


def _site_of(db, c):
    from urllib.parse import urlparse
    url = c["url"] or ""
    if not url and c["court_id"]:
        court = db.court(c["court_id"])
        url = court["url"] if court else ""
    return urlparse(url).netloc.lower().replace("--", ".") or f"без-сайта-{c['id']}"


def run_checks(ids, workers=6, cancel=None, checkpoint=None):
    """Параллельная проверка разных сайтов; checkpoint продолжает только очередь КАД."""
    from concurrent.futures import ThreadPoolExecutor
    db = Database(db_path())
    groups = {}
    for cid in ids:
        c = db.case(cid)
        if c:
            groups.setdefault(_site_of(db, c), []).append(cid)
    res = {"changes": [], "errors": [], "need_card": [], "partial": [], "checked": 0, "sites": len(groups), "waiting": [],
           "browser_errors": 0}
    if not groups:
        return res
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(groups)))) as ex:
        for part in ex.map(lambda g: _check_group(g, cancel, checkpoint), groups.values()):
            for k in ("changes", "errors", "need_card", "waiting", "partial"):
                res[k].extend(part.get(k, []))
            res["checked"] += part["checked"]
            res["browser_errors"] += part.get("browser_errors", 0)
            if part.get("manual_site"):
                res["manual_site"] = part["manual_site"]
            if part.get("cancelled"):
                res["cancelled"] = res.get("cancelled", 0) + part["cancelled"]
    return res


def auto_chain(res, max_cases=40, cancel=None):
    """После плановой проверки: для рассмотренных (обжалуемых) дел с УИД раз в сутки ищем то же дело
    в вышестоящих инстанциях и добавляем найденное в цепочку. Капча не требуется."""
    db = Database(db_path())
    session = None
    try:
        session = sudrf.Session()
        if session is not None and cancel is not None:
            session.monitor_cancel = cancel
        today = datetime.now().strftime("%Y-%m-%d")
        done = 0
        for c in db.cases():
            if done >= max_cases or monitoring_stopped(db, cancel):
                break
            if not c["monitored"] or not (c["uid"] or c["fi_number"] or c["instance"] == "Первая инстанция") \
                    or (c["chain_checked"] or "") >= today:
                continue
            if c["state"] not in ("Рассмотрено", "Обжалуется", "Передано по подсудности") or c["instance"] in ("Верховный Суд РФ", "Конституционный Суд РФ"):
                continue
            ms, _ = chains.members(db, c["id"])
            if ms[-1]["id"] != c["id"]:
                continue   # в цепочке уже есть более высокая инстанция — ищем от неё
            done += 1
            if monitoring_stopped(db, cancel):
                break
            try:
                found, errors = monitor.find_all_instances(session, db, c)
            except sudrf.SudrfError as ex:
                found, errors = [], [str(ex)]
            if errors:
                label = c["number"] or c["uid"] or "без номера"
                res.setdefault("errors", []).extend(f"{label}: поиск инстанций неполный — {message}" for message in errors)
            for court, url, card in found:
                if monitoring_stopped(db, cancel):
                    return res
                if db.is_deleted(url):
                    continue   # дело было удалено пользователем из реестра — повторно не добавляется
                new_id = monitor.add_linked_case(db, c, court, url, card)
                label = f"{card.number} ({court['name']})"
                db.add_change(new_id, f"Дело поступило в вышестоящую инстанцию: {card.title}; добавлено в цепочку дела "
                                      f"{c['number'] or c['uid']}")
                res["changes"].append((label, c["client"], f"Найдено в вышестоящей инстанции ({card.title}); "
                                                           f"связано с делом {c['number'] or c['uid']} и поставлено на мониторинг",
                                       url, new_id))
                if monitoring_stopped(db, cancel):
                    return res
                current = db.case(new_id)
                try:
                    for ch in monitor.check_case(session, db, current):
                        pass
                except getattr(monitor, "MonitoringInterrupted", ()) as ex:
                    _saved_before_fail(res, ex, label, current, new_id)
                    return res
                except (sudrf.SudrfError, monitor.NeedsCaptcha) as ex:
                    current = db.case(new_id)
                    if current and not _fail(db, res, new_id, label, current,
                                             str(ex) or monitor.NO_CARD_TEXT, getattr(ex, "ordinary_guard", None)):
                        return res
                    res.setdefault("errors", []).append(f"{label}: новая карточка не проверена полностью — {ex}")
            # Never mark an incomplete search complete for the day; confirmed
            # matches are kept and the next scheduled cycle may fill gaps.
            if not errors and not monitoring_stopped(db, cancel):
                db.update_case_fields(c["id"], chain_checked=today)
        return res
    finally:
        try:
            if session is not None:
                session.s.close()
        finally:
            db.conn.close()


def follow_materials(res, max_cases=20, cancel=None):
    """После плановой проверки, раз в сутки: материалы mos-gorsud.ru, принятые к производству, — поиск основной карточки
    дела по УИД; найденная карточка добавляется в реестр и цепочку, карточка материала переводится в «Завершено»."""
    db = Database(db_path())
    session = sudrf.Session()
    today = datetime.now().strftime("%Y-%m-%d")
    done = 0
    for c in db.cases():
        if done >= max_cases or monitoring_stopped(db, cancel):
            break
        if not c["monitored"] or (c["state"] or "В производстве") != "В производстве" or not monitor.material_card(c) \
                or not c["uid"] or (c["chain_checked"] or "") >= today:
            continue
        if not any(monitor.MATERIAL_ACCEPT_RE.search(f"{e['name'] or ''} {e['result'] or ''}") for e in db.events(c["id"])
                   if not (e["name"] or "").startswith("Документ:")):
            continue                     # материал ещё не принят к производству
        done += 1
        siblings = monitor._uid_siblings(db, c)
        if monitoring_stopped(db, cancel):
            break
        try:
            found = [] if siblings else monitor.follow_material(session, db, c)
        except Exception as ex:  # noqa — сбой портала не должен прерывать остальные дела
            log(f"Поиск карточки дела по материалу {c['id']}: {ex}")
            res.setdefault("errors", []).append(f"{c['number'] or c['uid']}: поиск принятого материала не завершён — {ex}")
            continue
        new_ids = []
        for court, url, card in found:
            if monitoring_stopped(db, cancel):
                return res
            if db.is_deleted(url):
                continue
            new_id = monitor.add_linked_case(db, c, court, url, card)
            new_ids.append(new_id)
            db.add_change(new_id, f"Карточка дела найдена по УИД: материал {c['number'] or c['uid']} принят к производству; "
                                  f"дело поставлено на мониторинг", "Сведения о деле")
            res.setdefault("changes", []).append((f"{card.number} ({court['name']})", c["client"],
                                                  f"Сведения о деле: материал принят к производству, дело № {card.number} "
                                                  f"добавлено в реестр", url, new_id))
        if monitoring_stopped(db, cancel):
            return res
        if siblings or new_ids:
            main = db.case(new_ids[0]) if new_ids else siblings[0]
            db.update_case_fields(c["id"], state="Завершено")
            db.add_change(c["id"], f"Материал принят к производству, дело продолжается в карточке № {main['number']}: "
                                   "материал переведён в «Завершено»", "Состояние дела")
        db.update_case_fields(c["id"], chain_checked=today)
    return res


def broadcast_changes(api, db, res, cancel=None):
    """Немедленные уведомления: по каждому делу — ДЕЛО (ссылка), ответчик и перечень изменений."""
    if not res.get("changes"):
        return
    from . import license as LIC
    from .bot_views import notify_send
    commercial = LIC.COMMERCIAL_BUILD
    if commercial and monitoring_stopped(db, cancel):
        return
    # Keep successful deliveries for a retry of this same result, not a new check.
    # A list preserves JSON-compatible result values.
    delivered = res.setdefault("_broadcast_delivered", []) if commercial else None

    def send_one(chat_id, text):
        if not commercial:
            api.send(chat_id, text)
            return True
        if chat_id in delivered:
            return True
        if monitoring_stopped(db, cancel):
            return False
        try:
            with LIC.paid_operation(db):
                if monitoring_stopped(db, cancel):
                    return False
                # Once admitted, let this in-flight network call finish.
                api.send(chat_id, text)
                delivered.append(chat_id)
        except LIC.LicenseDenied:
            return False
        return True

    def _kind(x):
        kind, sep, _t = (x[2] or "").partition(": ")
        return kind if sep else (x[2] or "")

    items = []
    for x in res["changes"]:
        cid = x[4] if len(x) > 4 else None
        kind, sep, text = (x[2] or "").partition(": ")
        # по настройкам «Уведомления»: слать ли этот тип в Telegram сразу (служебные по умолчанию выключены)
        if not notify_send(db, kind if sep else (x[2] or "")):
            continue
        items.append((cid, kind if sep else None, text if sep else x[2]))
    body = grouped_changes(db, items, keep_service=True)
    # изменения по делам, которые не удалось сопоставить с реестром
    body += [f"– {e(x[0])}: {e(x[2])}" for x in res["changes"]
             if (len(x) <= 4 or not x[4]) and notify_send(db, _kind(x))]
    if not body:
        return
    text = "\n".join(["<b>Изменения</b>"] + body)
    for chat_id in db.tg_recipients():
        try:
            if not send_one(chat_id, text):
                return
        except TgError as ex:
            log(f"Не удалось отправить уведомление в {chat_id}: {ex}")
    if commercial and monitoring_stopped(db, cancel):
        return
    try:                                 # доверителям — только изменения по их делам (без служебных типов)
        from . import bot_clients
        from .bot_views import SERVICE_KINDS
        kwargs = {"send_one": send_one} if commercial else {}
        bot_clients.notify(api, db, [(cid, kind, text) for cid, kind, text in items if kind not in SERVICE_KINDS], log, **kwargs)
    except Exception as ex:  # noqa
        log(f"Уведомления доверителям: {ex}")


def broadcast_summary(api, db, sent=None):
    """Report actual delivery; skip recipients already sent in this daily retry."""
    sent = sent if sent is not None else set()
    try:                                 # сообщение с суммами — перед сводкой
        from . import bot_greeting
        bot_greeting.broadcast(api, db, log)
    except Exception as ex:  # noqa
        log(f"Суммы: {ex}")
    text, group_text = summary_text(db), summary_text(db, with_plan=False)   # план к заседаниям — только в личные чаты
    recipients = set(db.tg_recipients())
    for chat_id in recipients - sent:
        try:
            api.send(chat_id, text if int(chat_id) > 0 else group_text)
            sent.add(chat_id)
        except TgError as ex:
            log(f"Не удалось отправить сводку в {chat_id}: {ex}")
    return bool(recipients) and recipients.issubset(sent)

def docs_text(db, query, limit=10):
    """Результаты поиска по документам дел для Telegram (HTML): имя файла, папка дела, фрагмент."""
    import html
    from pathlib import Path
    from . import docsearch
    try:
        hits, _engine, _ = docsearch.search_all(db, query, None, limit, time_budget=0)
    except Exception as ex:  # noqa
        return f"Поиск по документам недоступен: {html.escape(str(ex))}"
    if not hits:
        return f"По запросу «{html.escape(query)}» в документах дел ничего не найдено."
    lines = [f"<b>Документы дел: «{html.escape(query)}»</b>"]
    for i, h in enumerate(hits[:limit], 1):
        p = Path(h["file"])
        folder = p.parent.name
        snip = (h.get("snippet") or "").strip()
        if len(snip) > 220:
            snip = snip[:219] + "…"
        lines.append(f"{i}. <b>{html.escape(p.name)}</b> - {html.escape(folder)}"
                     + (f"\n<i>{html.escape(snip)}</i>" if snip else ""))
    return "\n\n".join(lines)
