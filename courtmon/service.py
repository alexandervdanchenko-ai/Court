"""Фоновая служба внутри программы: Telegram-бот, расписание проверок, утренняя сводка, уведомления Windows."""
import secrets
import sys
import threading
from datetime import datetime, timedelta

from PySide6.QtCore import QObject, QTimer, Signal

from . import bot as botmod
from . import blocks
from . import license as lic
from .bot_views import msk_now
from .db import Database
from .paths import db_path
from .tg_api import TgApi, TgError

DEFAULTS = {
    "check_times": "07:30, 13:00, 18:00",
    "summary_time": "08:00",
    "summary_enabled": "1",
    "tg_client_notify": "1",
    "notify_windows": "1",
    "close_to_tray": "1",
    "auto_chain": "1",
    "theme": "burgundy",
    "auto_update": "1",
    "auto_install": "1",
    "browser": "ego",
    "browser_engine": "ego",
}


def setting(db, key):
    return db.get_setting(key, DEFAULTS.get(key, ""))


def parse_times(s):
    out = []
    for t in (s or "").replace(";", ",").split(","):
        t = t.strip()
        try:
            out.append(datetime.strptime(t, "%H:%M").strftime("%H:%M"))
        except ValueError:
            pass
    return out


class Service(QObject):
    update_available = Signal(dict)   # найдена новая версия программы
    status = Signal(str)          # состояние бота
    greeting_status = Signal(str)  # отправка сообщения с суммами по команде из программы
    checked = Signal(dict)        # результат плановой проверки / проверки из программы
    toast = Signal(str, str)      # заголовок, текст — для уведомления Windows
    gas_status = Signal(str)      # ГАС «Правосудие»: состояние чтения обращений
    gas_done = Signal()
    phonebook_status = Signal(str)   # телефонный справочник судов: ход обновления
    phonebook_done = Signal()
    mos_status = Signal(str)         # личный кабинет mos-gorsud.ru: состояние чтения
    mos_done = Signal()
    sites_status = Signal(str)       # актуализация адресов сайтов судов: ход работы
    sites_done = Signal(str, str)    # отчёт, ошибка
    deadlines_done = Signal()     # сроки пересчитаны
    synced = Signal(dict)         # совместная работа: применены изменения с других компьютеров
    _sync_result = Signal(dict)   # внутреннее: результат цикла синхронизации (из фонового потока)
    web_check = Signal(list, str)  # веб-версия: запустить проверку дел (из потока веб-сервера)

    def __init__(self, db):
        super().__init__()
        self.db = db
        self.bot = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(30_000)
        self._running_check = False
        self._gas_running = False
        self._pb_running = False
        self._mos_running = False
        self._next_mos = datetime.now() + timedelta(minutes=3)
        self._next_pb = datetime.now() + timedelta(minutes=5)
        self._feed_lock = threading.Lock()
        self._next_feed = datetime.now() + timedelta(minutes=1)
        self._deadlines_day = None
        # повторная проверка дел, по которым сайт суда не ответил при плановой проверке
        self._retry_ids, self._retry_at = [], None
        self._next_gas = datetime.now() + timedelta(minutes=2)
        self._bot_wanted = False
        self._bot_lock = threading.Lock()
        self._bot_gen = 0
        self._connecting = False
        self._last_attempt = None
        self._next_update_check = datetime.now() + timedelta(minutes=1)
        # совместная работа
        import time as _t
        self._sync_running = False
        self._sync_started = _t.time()
        self._bot_since = None
        self._next_sync = datetime.now() + timedelta(seconds=5)
        self._sync_result.connect(self._on_sync)
        self._portals_chain = False
        self._portals_interactive = False
        self._portals_first_done = False
        self._started_at = datetime.now()
        self.gas_done.connect(self._portals_gas_done)
        self.mos_done.connect(self._portals_mos_done)
        try:
            from PySide6.QtCore import QCoreApplication
            app = QCoreApplication.instance()
            if app is not None:
                app.aboutToQuit.connect(self._sync_leave)
                app.aboutToQuit.connect(self.web_stop)
        except Exception:  # noqa
            pass
        # веб-версия (телефон): запуск по настройкам через несколько секунд после старта программы
        from . import web as webmod
        self.web = webmod.WebServer(self)
        self.web_check.connect(lambda ids, source: self.run_check(ids, source=source))
        if db.get_setting("web_enabled", "0") == "1":
            QTimer.singleShot(3000, self.web_apply)

    def web_apply(self):
        if lic.is_blocked(self.db):   # нет действующей подписки: веб-версия не поднимается
            self.web_stop()
            return self.web.status()
        try:
            return self.web.apply()
        except Exception as ex:  # noqa — сбой веб-версии не должен мешать работе программы
            botmod.log(f"Веб-версия: {ex}")
            return self.web.status()

    def web_stop(self):
        try:
            self.web.stop(keep_tunnel=getattr(self, "web_keep_tunnel", False))
        except Exception:  # noqa
            pass

    # ---------- бот ----------
    def token(self):
        return self.db.get_setting("tg_token", "")

    def tg_api(self, db=None):
        db = db or self.db
        return TgApi(db.get_setting("tg_token", ""), db.get_setting("tg_proxy", ""), db.get_setting("tg_api_base", ""))

    def start_bot(self):
        """Запуск в фоне: окно программы не «замирает», пока идёт подключение к Telegram.
        При отсутствии связи программа сама повторяет попытку каждые 5 минут.
        Каждый запуск получает номер «поколения»: если во время подключения бот остановили или запустили заново,
        устаревшее подключение само завершается — двух ботов одновременно быть не может."""
        self.stop_bot()
        if lic.is_blocked(self.db):   # нет действующей подписки: бот не запускается
            self.status.emit("Бот остановлен: нет действующей подписки")
            return False
        token = self.token()
        if not token:
            self.status.emit("Бот не настроен: укажите токен")
            return False
        if not any(u["role"] == "owner" for u in self.db.tg_users()) and len(self.db.get_setting("tg_pair_code") or "") < 12:
            self.new_pair_code()   # код привязки готов до запуска бота (короткий код прежних версий заменяется)
        proxy, base = self.db.get_setting("tg_proxy", ""), self.db.get_setting("tg_api_base", "")
        self.status.emit("Подключение к Telegram…")
        import time as _t
        self._bot_since = self._bot_since or _t.time()
        with self._bot_lock:
            self._bot_gen += 1
            gen = self._bot_gen
            self._bot_wanted = True
            self._connecting = True
        self._last_attempt = datetime.now()

        def work():
            bot = None
            try:
                bot = botmod.Bot(token, on_status=self.status.emit, proxy=proxy, api_base=base)
                bot.start()
                with self._bot_lock:
                    if gen == self._bot_gen and self._bot_wanted:
                        self.bot, bot = bot, None
            except TgError as ex:
                botmod.log(f"Запуск бота: {ex}")
                self.status.emit(f"Не удалось запустить бота: {ex} Повторная попытка — через 5 минут.")
            except Exception as ex:  # noqa
                import traceback
                botmod.log("Запуск бота: " + traceback.format_exc())
                self.status.emit(f"Не удалось запустить бота (подробности в bot.log): {botmod.scrub(ex)}")
            finally:
                with self._bot_lock:
                    if gen == self._bot_gen:
                        self._connecting = False
                if bot is not None:      # подключение устарело (бот остановлен или перезапущен) — завершаем его
                    bot.stop()
        threading.Thread(target=work, daemon=True).start()
        return True

    def stop_bot(self):
        self._bot_since = None
        with self._bot_lock:
            self._bot_wanted = False
            self._bot_gen += 1          # идущее подключение (если есть) будет отменено
            self._connecting = False
            bot, self.bot = self.bot, None
        if bot:
            bot.stop()
            self.status.emit("Бот остановлен")

    def bot_alive(self):
        """Бот запущен и его цикл работает (цикл завершается сам, например, если Telegram отверг токен)."""
        b = self.bot
        return b is not None and b.thread is not None and b.thread.is_alive()

    def new_pair_code(self):
        from .bot import new_code
        code = new_code()
        self.db.set_setting("tg_pair_code", code)
        return code

    def new_invite(self, role="member", client=None):
        from .bot import new_code
        code = new_code()
        self.db.tg_new_invite(code, role, client)
        return code

    def busy(self):
        """Идёт проверка дел — перезапускать программу нельзя."""
        return self._running_check

    def check_update_background(self):
        """Фоновая проверка новой версии; о найденной сообщается один раз (всплывающее сообщение в трее)."""
        from . import updater
        token = self.db.get_setting("gh_token", "")
        notified = int(self.db.get_setting("update_notified", "0") or 0)
        silent = setting(self.db, "auto_install") == "1"    # читается в основном потоке

        def work():
            try:
                info = updater.latest(token)
            except Exception as ex:  # noqa — фоновая проверка ошибок не показывает, но записывает
                botmod.log(f"Проверка обновлений: {ex}")
                return
            if info["build"] > updater.current_build() and (silent or info["build"] > notified):
                self.update_available.emit(info)
        threading.Thread(target=work, daemon=True).start()

    def test_connection(self, token, proxy="", api_base=""):
        """Проверка: доступен ли Telegram, верен ли токен. Возвращает (успех, текст)."""
        try:
            me = TgApi(token, proxy, api_base).me()
            return True, f"Связь с Telegram есть, токен верный. Бот: @{me.get('username')} ({me.get('first_name')})."
        except TgError as ex:
            return False, str(ex)

    # ---------- проверки и уведомления ----------
    def run_check(self, ids, source="программа"):
        if lic.is_blocked(self.db):   # нет действующей подписки: мониторинг не выполняется (просмотр/выгрузка - остаются)
            return False
        if self._running_check:
            return False
        self._running_check = True
        from . import actionlog
        actionlog.record(f"Проверка дел начата ({source}): дел {len(ids)}")
        chain = setting(self.db, "auto_chain") == "1"

        def work():
            try:
                from . import resources as R
                with R.timed("Проверка дел", slow=0):
                    res = botmod.run_checks(ids, workers=3 if R.economy(Database(db_path())) else 6)
                res["source"] = source
                from . import actionlog
                actionlog.record(f"Проверка дел завершена: проверено {res['checked']}, изменений {len(res['changes'])}, "
                                 f"ошибок {len(res['errors'])}" + ("; " + "; ".join(res["errors"][:5]) if res["errors"] else ""))
                if source.startswith("по расписанию") and chain:
                    try:
                        botmod.auto_chain(res)
                    except Exception as ex:  # noqa
                        botmod.log(f"Ошибка поиска вышестоящих инстанций: {ex}")
                    try:
                        botmod.follow_materials(res)
                    except Exception as ex:  # noqa
                        botmod.log(f"Ошибка поиска карточек дел по принятым материалам: {ex}")
                self.after_check(res)
            except Exception:  # noqa — сбой проверки не должен оставаться незамеченным
                import traceback
                botmod.log("Проверка дел: " + traceback.format_exc())
                self.status.emit("Проверка дел прервана из-за ошибки (подробности в bot.log)")
            finally:
                self._running_check = False
        threading.Thread(target=work, daemon=True).start()
        return True

    def after_check(self, res):
        """Вызывается из фонового потока: уведомления в Telegram и Windows."""
        db = Database(db_path())
        if (res.get("source") or "").startswith("по расписанию"):
            # сайты судов чаще всего недоступны временно (ошибки 504, превышение времени ожидания): дела со сбоем
            # проверяются ещё раз через retry_minutes минут, не дожидаясь следующей плановой проверки
            try:
                minutes = max(5, int(db.get_setting("retry_minutes", "30") or 30))
            except ValueError:
                minutes = 30
            self._retry_ids = [c["id"] for c in db.cases() if c["monitored"] and c["check_status"] == "error"
                               and (c["state"] or "") != "Архив"]
            self._retry_at = datetime.now() + timedelta(minutes=minutes) if self._retry_ids else None
        token = db.get_setting("tg_token", "")
        if token and res.get("changes"):
            try:
                botmod.broadcast_changes(self.tg_api(db), db, res)
            except Exception as ex:  # noqa
                botmod.log(f"Ошибка рассылки: {ex}")
        if blocks.block_enabled(db, "writs"):
            try:
                from . import writs as WR
                WR.refresh_all(db)
            except Exception as ex:  # noqa
                botmod.log(f"Исполнительные листы: {ex}")
        try:                                     # судья, не указанный на сайте, — по тексту сохранённых актов
            from . import judges
            judges.fill_missing(db)
        except Exception as ex:  # noqa
            botmod.log(f"Судья по актам: {ex}")
        try:                                     # папки дел, перенесённые пользователем, — привязать заново
            from . import folders as FD
            for cid, _old, new in FD.relocate(db):
                botmod.log(f"Папка дела {cid} найдена на новом месте: {new}")
            from . import inbox as IB
            IB.relocate_acts(db)
        except Exception as ex:  # noqa
            botmod.log(f"Поиск перенесённых папок дел: {ex}")
        if (db.get_setting("inbox_autosort", "1") or "1") == "1":
            try:                                 # материалы, положенные во «_ВХОДЯЩИЕ» вручную
                from . import inbox as IB
                for r in IB.sort_all(db):
                    if r.get("moved") or r.get("duplicates"):
                        botmod.log(f"Разбор «Входящих» {r['folder']}: перенесено {r.get('moved', 0)}, "
                                   f"дубликатов {r.get('duplicates', 0)}, осталось {r.get('left_in_inbox', 0)}")
            except Exception as ex:  # noqa
                botmod.log(f"Разбор «Входящих»: {ex}")
        if (db.get_setting("file_index", "1") or "1") == "1":
            try:                                 # индекс поиска по материалам дел (рабочая папка программы)
                from . import fileindex
                fileindex.refresh(db, time_budget=120)
            except Exception as ex:  # noqa
                botmod.log(f"Индекс поиска по материалам дел: {ex}")
        try:                                     # «Поиск по документам»: папки дел и запуск индексатора в трее
            from . import docsearch
            if docsearch.setting_on(db) and docsearch.available():
                docsearch.start(db)
        except Exception as ex:  # noqa
            botmod.log(f"Поиск по документам: {ex}")
        self.sync_calendar(db)
        from .bot_views import SERVICE_KINDS
        real = [x for x in res.get("changes") or [] if (x[2] or "").partition(": ")[0] not in SERVICE_KINDS]
        if real and setting(db, "notify_windows") == "1":
            n = len(real)
            first = real[0]
            self.toast.emit(f"Изменения по делам: {n}", f"{first[0]}: {first[2]}"[:240])
        self.checked.emit(res)

    def refresh_deadlines(self):
        """Пересчёт процессуальных сроков по всем делам (при запуске и раз в сутки) — в фоне,
        не дожидаясь очередной проверки дел на сайтах судов."""
        from . import deadlines as DL

        def work():
            try:
                db = Database(db_path())
                from .monitor import remove_auto_duplicates
                n = remove_auto_duplicates(db)
                if n:
                    self.status.emit(f"Удалено дублей дел, добавленных автоматически: {n}")
                from . import kartoteki as K
                for c in db.cases():                      # вид дела по адресу карточки и номеру (КАС, УПК)
                    cat = K.fix_category(c)
                    if cat:
                        db.update_case_fields(c["id"], category=cat)
                        db.add_change(c["id"], f"Вид дела уточнён по номеру и адресу карточки: «{cat}»", "Сведения о деле")
                try:                                       # обращения ГАС и документы кабинета — к делам реестра
                    from . import gas as GAS, moslk as MLK
                    GAS.relink(db, full=True); MLK.relink(db)
                except Exception as ex:  # noqa
                    botmod.log(f"Привязка обращений: {ex}")
                if blocks.block_enabled(db, "writs"):
                    try:                                   # исполнительные листы: с сайтов судов и из обращений
                        from . import writs as WR
                        WR.refresh_all(db)
                    except Exception as ex:  # noqa
                        botmod.log(f"Исполнительные листы: {ex}")
                from . import parties as PT
                n = PT.share(db)
                if n:
                    self.status.emit(f"Сведения о сторонах восполнены по делам с тем же УИД: {n}")
                DL.refresh_all(db)
                self.deadlines_done.emit()
            except Exception as ex:  # noqa
                botmod.log(f"Расчёт сроков: {ex}")
        threading.Thread(target=work, daemon=True).start()

    def backup_now(self, note=""):
        """Резервная копия базы в фоне; результат — в строке состояния."""
        from . import backup
        folder = backup.backup_dir(self.db)

        def work():
            try:
                p = backup.make_backup(folder, note=note)
                self.status.emit(f"Резервная копия базы сохранена: {p.name}")
            except Exception as ex:  # noqa
                botmod.log(f"Резервная копия: {ex}")
                self.status.emit(f"Не удалось сохранить резервную копию базы: {ex}")
        threading.Thread(target=work, daemon=True).start()

    def _publish_feed(self, db, raise_errors=False):
        """Календарь по ссылке (gist): файл выкладывается, только если его содержимое изменилось."""
        from . import calendar_sync as CAL
        if not CAL.feed_enabled(db) or not CAL._feed_token(db):
            return
        with self._feed_lock:
            try:
                CAL.publish_feed(db)
            except Exception as ex:  # noqa
                botmod.log(f"Календарь по ссылке: {ex}")
                if raise_errors:
                    raise
                if db.get_setting("cal_feed_error_day") != datetime.now().strftime("%Y-%m-%d"):
                    db.set_setting("cal_feed_error_day", datetime.now().strftime("%Y-%m-%d"))
                    self.toast.emit("Календарь по ссылке не обновлён", str(ex)[:200])

    def send_greeting(self, done=None):
        """Сообщение с суммами в Telegram по команде из программы (в фоне); done(текст результата)."""
        def work():
            db = Database(db_path())
            if not db.get_setting("tg_token", ""):
                msg = "Telegram-бот не настроен: укажите токен в настройках."
            elif not db.tg_recipients():
                msg = "Нет получателей уведомлений в Telegram: напишите боту /start."
            else:
                try:
                    from . import bot_greeting
                    n = bot_greeting.broadcast(self.tg_api(db), db, botmod.log, force=True)
                    msg = f"Суммы отправлены в Telegram (чатов: {n})." if n else \
                        "Суммы не отправлены — подробности в журнале бота."
                except Exception as ex:  # noqa
                    msg = f"Суммы не отправлены: {ex}"
            self.greeting_status.emit(msg)
            if done:
                done(msg)
        threading.Thread(target=work, daemon=True, name="Суммы в Telegram").start()

    def _update_rates(self):
        """Раз в день: ключевая ставка с сайта Банка России, производственный календарь на текущий и следующий год."""
        from . import calc236 as C
        try:
            db = Database(db_path())
            n = C.update_rates(db)
            if n:
                botmod.log(f"Ключевая ставка: новых изменений {n}")
            y = datetime.now().year
            C.update_calendar(db, [y, y + 1])
        except Exception as ex:  # noqa
            botmod.log(f"Обновление ставок и календаря: {ex}")

    def feed_refresh(self):
        """Каждые 5 минут: новые дела, заседания и сроки (в том числе внесённые вручную или полученные с других
        компьютеров) попадают в календарь по ссылке без ожидания плановой проверки дел."""
        if self._feed_lock.locked():
            return

        def work():
            from . import resources as R
            try:
                with R.timed("Календарь по ссылке"):
                    self._publish_feed(Database(db_path()))
            except Exception as ex:  # noqa
                botmod.log(f"Календарь по ссылке: {ex}")
        threading.Thread(target=work, daemon=True, name="Календарь по ссылке").start()

    def sync_calendar(self, db=None, raise_errors=False):
        """Синхронизация заседаний и сроков с календарём iPhone (iCloud), если она включена в настройках."""
        from . import calendar_sync as CAL
        db = db or Database(db_path())
        self._publish_feed(db, raise_errors)
        if not CAL.enabled(db) and (not raise_errors or CAL.feed_enabled(db)):
            return None
        try:
            put, removed = CAL.sync(db)
            if put or removed:
                self.status.emit(f"Календарь: обновлено событий {put}, удалено {removed}")
            return put, removed
        except Exception as ex:  # noqa
            botmod.log(f"Календарь: {ex}")
            if raise_errors:
                raise
            if db.get_setting("caldav_error_day") != datetime.now().strftime("%Y-%m-%d"):
                db.set_setting("caldav_error_day", datetime.now().strftime("%Y-%m-%d"))
                self.toast.emit("Календарь не обновлён", str(ex)[:200])
            return None

    def gas_refresh(self, manual=False, archive_years=None, launch=False):
        """ГАС «Правосудие»: поиск в разделе «Обращения» в окне браузера (в фоне) — за последние шесть месяцев,
        а при первом обновлении и по кнопке «Загрузить архив» — за несколько лет по шестимесячным периодам.
        Об изменениях — в Telegram и уведомлением Windows; о необходимости войти — не чаще раза в день."""
        if self._gas_running:
            return False
        self._gas_running = True
        from . import gas

        def work():
            db = Database(db_path())
            try:
                cfg = gas.login_config(db)
                if not cfg["auto"] and not manual:
                    cfg = None                    # повторный вход при фоновой проверке отключён
                elif cfg:
                    cfg["interactive"] = manual
                if launch and not gas.chrome(db).running():
                    self._browser_ours = True            # окно открыто программой — можно закрыть после чтения
                    # ежедневное обновление: окно браузера открывается и выполняется вход (один раз в день)
                    self.gas_status.emit("Открываю ГАС «Правосудие» и выполняю вход…")
                    login = gas.login_config(db)
                    login["interactive"] = manual
                    use = login if login["method"] == "password" and login["password"] else None
                    self.gas_status.emit(gas.open_site(db, use, self.gas_status.emit) or "")
                years = archive_years
                if years is None and not db.get_setting("gas_archive_done", ""):
                    try:
                        years = max(1, int(db.get_setting("gas_archive_years", "3") or 3))
                    except ValueError:
                        years = 3
                changes, problem = gas.refresh(db, cfg=cfg, status=self.gas_status.emit, archive_years=years)
                self._portal_problem = bool(problem)
                if problem:
                    self.gas_status.emit(problem)
                    day = datetime.now().strftime("%Y-%m-%d")
                    if "вход" in problem and not manual and db.get_setting("gas_login_note") != day and gas.chrome(db).running():
                        db.set_setting("gas_login_note", day)
                        self._notify_text(db, "ГАС «Правосудие»: сеанс завершён — " + (
                            "введите одноразовый код из приложения-аутентификатора в окне ГАС «Правосудие» на компьютере."
                            if "одноразовый код" in problem else
                            "войдите заново (в программе: вкладка «ГАС «Правосудие»» → «Открыть ГАС «Правосудие» и войти»)."))
                    return
                if blocks.block_enabled(db, "writs"):
                    try:
                        from . import writs as WR
                        WR.refresh_all(db)
                    except Exception as ex:  # noqa
                        botmod.log(f"Исполнительные листы: {ex}")
                total = db.conn.execute("SELECT COUNT(*) FROM gas_appeals").fetchone()[0]
                self.gas_status.emit(f"Обращения обновлены: {datetime.now():%H:%M}; в таблице {total}"
                                     + (f", изменений: {len(changes)}" if changes else "")
                                     + (f" (архив за {years} г. загружен)" if years else ""))
                if changes:
                    res = {"changes": [(f"№ {num}", "", f"{gas.KIND}: {text}",
                                        gas.APPEALS_URL, cid) for num, cid, text in changes]}
                    token = db.get_setting("tg_token", "")
                    if token:
                        try:
                            botmod.broadcast_changes(self.tg_api(db), db, res)
                        except Exception as ex:  # noqa
                            botmod.log(f"Рассылка ГАС: {ex}")
                    if setting(db, "notify_windows") == "1":
                        self.toast.emit(f"ГАС «Правосудие»: изменений {len(changes)}", changes[0][2][:240])
                    self.checked.emit({"source": "ГАС", "checked": 0, "changes": [], "errors": [], "need_card": []})
            except Exception as ex:  # noqa
                import traceback
                botmod.log("ГАС «Правосудие»: " + traceback.format_exc())
                self.gas_status.emit(f"Ошибка при чтении обращений: {ex}")
            finally:
                self._gas_running = False
                self.gas_done.emit()
        threading.Thread(target=work, daemon=True).start()
        return True

    def portals_daily(self, interactive=False):
        """Ежедневное обновление: вход в ГАС «Правосудие» (окно браузера открывается, если закрыто), чтение обращений,
        затем личный кабинет mos-gorsud.ru в том же окне. Повторно в этот день не выполняется."""
        if self._gas_running or self._mos_running or self._portals_chain:
            return False
        self._portals_chain = True
        self.db.set_setting("portals_day", datetime.now().strftime("%Y-%m-%d"))
        self._portals_interactive = interactive
        if not self.gas_refresh(manual=interactive, launch=True):
            self._portals_chain = False
            return False
        return True

    def _portals_gas_done(self):
        if not self._portals_chain:
            return
        if self.db.get_setting("mos_lk_enabled", "1") == "1":
            self._portals_chain = "mos"
            if not self.mos_refresh(manual=self._portals_interactive):
                self._portals_chain = False
                self._close_browser_if_ours()
        else:
            self._portals_chain = False
            self._close_browser_if_ours()

    def _portals_mos_done(self):
        if self._portals_chain == "mos":
            self._portals_chain = False
            self._close_browser_if_ours()

    def _close_browser_if_ours(self):
        """Экономный режим: окно браузера, которое программа сама открыла для ежедневного чтения ГАС и личного кабинета,
        закрывается, если чтение прошло без проблем (вход не требуется). Окно, открытое пользователем, не трогается."""
        from . import resources as R
        ours, problem = getattr(self, "_browser_ours", False), getattr(self, "_portal_problem", False)
        self._browser_ours = False
        self._portal_problem = False
        if not ours or problem or not R.economy(self.db) or self._pb_running or self._gas_running or self._mos_running:
            return
        from . import gas
        port = gas.port_of(self.db)

        def work():
            try:
                gas.chrome(port).shutdown()
                botmod.log("Окно браузера программы закрыто после ежедневного чтения (экономный режим)")
            except Exception as ex:  # noqa
                botmod.log(f"Закрытие окна браузера: {ex}")
        threading.Thread(target=work, daemon=True, name="Закрытие браузера").start()

    def phonebook_refresh(self, courts=None, manual=False):
        """Телефонный справочник судов: чтение сайтов судов в окне браузера программы (в фоне).
        courts — [(id, наименование, адрес сайта)] или None (суды, которым пора обновиться; вручную — все суды с делами).
        В Telegram ничего не отправляется."""
        if self._pb_running:
            return False
        self._pb_running = True
        from . import gas
        from . import phonebook as PB

        def work():
            db = Database(db_path())
            try:
                todo = courts
                if todo is None:
                    todo = [(c, n, u) for c, n, u, _ in PB.courts_with_cases(db)] if manual else PB.due(db)
                if not todo:
                    self.phonebook_status.emit("Справочник актуален.")
                    return
                ok, errors, changed = PB.refresh(db, gas.port_of(db), todo, self.phonebook_status.emit, launch=manual)
                self.phonebook_status.emit(f"Справочник обновлён {datetime.now():%d.%m.%Y %H:%M}: судов {ok}"
                                           + (f", не удалось — {errors}" if errors else "")
                                           + (f", изменений в сведениях — {changed}" if changed else ", изменений нет"))
            except Exception as ex:  # noqa
                self.phonebook_status.emit(f"Справочник не обновлён: {ex}")
            finally:
                self._pb_running = False
                self.phonebook_done.emit()
        threading.Thread(target=work, daemon=True, name="Телефонный справочник").start()
        return True

    def mos_refresh(self, manual=False):
        """Личный кабинет mos-gorsud.ru: чтение «Мои документы» и «Мои ходатайства» в окне браузера программы (в фоне).
        Об изменениях — в Telegram и уведомлением Windows; о необходимости войти — не чаще раза в день."""
        if self._mos_running:
            return False
        self._mos_running = True
        from . import gas
        from . import moslk

        def work():
            db = Database(db_path())
            try:
                cfg = gas.login_config(db)
                cfg["interactive"] = manual
                if not cfg["auto"] and not manual:
                    cfg = None
                changes, problem = moslk.refresh(db, gas.port_of(db), self.mos_status.emit, cfg)
                if problem:
                    self._portal_problem = True
                if not problem and db.get_setting("mos_lk_autoadd", "1") == "1":
                    try:                         # «Заведён первичный документ № …» — материал сразу в мониторинг
                        changes += moslk.auto_add_primary(db)   # реестр обновляется по mos_done
                    except Exception:  # noqa
                        import traceback
                        botmod.log("Личный кабинет mos-gorsud.ru (добавление материалов): " + traceback.format_exc())
                if problem:
                    self.mos_status.emit(problem)
                    day = datetime.now().strftime("%Y-%m-%d")
                    if "вход" in problem and not manual and db.get_setting("mos_login_note") != day:
                        db.set_setting("mos_login_note", day)
                        self._notify_text(db, "Личный кабинет mos-gorsud.ru: сеанс завершён — " + (
                            "введите одноразовый код из приложения-аутентификатора в окне браузера программы на компьютере."
                            if "одноразовый код" in problem else
                            "войдите заново (в программе: вкладка «Мосгорсуд» → «Открыть личный кабинет»)."))
                    return
                total = db.conn.execute("SELECT COUNT(*) FROM mos_lk").fetchone()[0]
                self.mos_status.emit(f"Личный кабинет прочитан {datetime.now():%H:%M}; записей: {total}"
                                     + (f", изменений: {len(changes)}" if changes else ""))
                if changes:
                    res = {"changes": [(f"№ {num}", "", text, moslk.MG.LK_DOCS, cid) for num, cid, text in changes]}
                    if db.get_setting("tg_token", ""):
                        try:
                            botmod.broadcast_changes(self.tg_api(db), db, res)
                        except Exception as ex:  # noqa
                            botmod.log(f"Рассылка (mos-gorsud.ru): {ex}")
                    if setting(db, "notify_windows") == "1":
                        self.toast.emit(f"Личный кабинет mos-gorsud.ru: изменений {len(changes)}", changes[0][2][:240])
            except Exception as ex:  # noqa
                import traceback
                botmod.log("Личный кабинет mos-gorsud.ru: " + traceback.format_exc())
                self.mos_status.emit(f"Ошибка при чтении личного кабинета: {ex}")
            finally:
                self._mos_running = False
                self.mos_done.emit()
        threading.Thread(target=work, daemon=True, name="Личный кабинет mos-gorsud.ru").start()
        return True

    def actualize_sites(self, region):
        """Актуализация адресов сайтов судов субъекта РФ через окно браузера программы (в фоне)."""
        if getattr(self, "_sites_running", False):
            return False
        self._sites_running = True
        from . import court_sites as CS
        from . import gas

        def work():
            db = Database(db_path())
            try:
                rep, source = CS.actualize(db, gas.port_of(db), region, self.sites_status.emit, launch=True)
                self.sites_done.emit(CS.report_text(region, rep, source), "")
            except Exception as ex:  # noqa
                self.sites_done.emit("", str(ex))
            finally:
                self._sites_running = False
        threading.Thread(target=work, daemon=True, name="Адреса сайтов судов").start()
        return True

    def _notify_text(self, db, text):
        token = db.get_setting("tg_token", "")
        if token:
            api = self.tg_api(db)
            for chat_id in db.tg_recipients():
                try:
                    api.send(chat_id, text)
                except Exception:  # noqa
                    pass
        self.toast.emit("ГАС «Правосудие»", text[:240])

    # ---------- совместная работа (несколько компьютеров) ----------
    def sync_enabled(self):
        from . import sync
        try:
            return sync.enabled(self.db)
        except Exception:  # noqa
            return False

    def sync_now(self):
        """Цикл синхронизации в фоне: выгрузка своих изменений, применение чужих, отметка компьютера."""
        if self._sync_running:
            return False
        self._sync_running = True
        able, since, started = bool(self.token()), self._bot_since, self._sync_started

        import time as _time
        beat_due = _time.time() - getattr(self, "_last_beat", 0) >= 120 or (able, since) != getattr(self, "_beat_state", None)
        gist_due = _time.time() - getattr(self, "_last_gist_pull", 0) >= 120

        def work():
            from . import __version__
            from . import resources as R
            from . import sync
            res = {}
            try:
                with R.timed("Синхронизация"):
                    db = Database(db_path())
                    before = R.db_stamp()
                    res = sync.run_once(db, pull_gist=gist_due)
                    if gist_due:
                        self._last_gist_pull = _time.time()
                    rootp = sync.root(db)
                    if beat_due:                         # отметка «компьютер включён» — раз в 2 минуты (не каждые 30 с)
                        sync.heartbeat(db, rootp, bot_able=able, bot_since=since, started=started, version=__version__)
                        self._last_beat, self._beat_state = _time.time(), (able, since)
                    res["host"], res["may_host"] = sync.bot_decision(sync.node_id(db), sync.nodes(rootp))
                    res["me"] = sync.node_id(db)
                    sync.cleanup_slots(rootp)
                    if not res.get("exported") and not res.get("applied"):
                        R.remark_if_unchanged(("mobile", "feed"), before)   # служебная отметка — не изменение данных
                try:                                     # снимок данных для приложения на iPhone — только если данные менялись
                    from . import mobile
                    if R.need("mobile", 600):
                        with R.timed("Снимок для телефона"):
                            if mobile.publish(db, rootp=rootp):
                                res["mobile"] = True
                except Exception as ex:  # noqa
                    botmod.log(f"Снимок для телефона: {ex}")
            except Exception as ex:  # noqa
                res = {"error": str(ex)}
                botmod.log(f"Синхронизация: {ex}")
            finally:
                self._sync_running = False
            self._sync_result.emit(res)
        threading.Thread(target=work, daemon=True, name="Синхронизация").start()
        return True

    def _on_sync(self, res):
        """В основном потоке: кто ведёт Telegram-бота; обновление окна при изменениях с других компьютеров."""
        if res.get("error"):
            if self.db.get_setting("sync_error_day") != datetime.now().strftime("%Y-%m-%d"):
                self.db.set_setting("sync_error_day", datetime.now().strftime("%Y-%m-%d"))
                self.toast.emit("Синхронизация не выполнена", res["error"][:200])
            self.synced.emit(res)
            return
        self._run_remote_commands()
        host, may = res.get("host"), res.get("may_host")
        if self.token():
            running = self._bot_wanted
            if host == res.get("me") or (host is None and may):
                if not running:
                    self.start_bot()
            elif running and host is not None and host != res.get("me"):
                self.stop_bot()
                self.status.emit("Бот работает на другом компьютере (совместная работа)")
        self.synced.emit(res)

    def _run_remote_commands(self):
        """Команды с телефона (проверить дело, добавить дело): выполняет один из компьютеров."""
        from . import mobile
        try:
            cmds = mobile.pending(self.db)
        except Exception:  # noqa
            return
        for cmd in cmds:
            gid = cmd["gid"] or str(cmd["id"])
            if self._claim(f"cmd_{gid}") != "won":
                continue
            if cmd["kind"] == "add_case":           # загрузка карточки — в фоне
                def work(cid=cmd["id"]):
                    db = Database(db_path())
                    row = db.conn.execute("SELECT * FROM remote_commands WHERE id = ?", (cid,)).fetchone()
                    try:
                        st, text = mobile.run_command(db, row)
                    except Exception as ex:  # noqa
                        st, text = "error", str(ex)
                    mobile.set_status(db, cid, st, text)
                mobile.set_status(self.db, cmd["id"], "running", "выполняется")
                threading.Thread(target=work, daemon=True, name="Команда с телефона").start()
                continue
            try:
                st, text = mobile.run_command(self.db, cmd, self)
            except Exception as ex:  # noqa
                st, text = "error", str(ex)
            if st != "new":
                mobile.set_status(self.db, cmd["id"], st, text)

    def _sync_leave(self):
        if self.sync_enabled():
            from . import sync
            try:
                sync.run_once(self.db)
            except Exception:  # noqa
                pass
            sync.leave(self.db)

    def _claim(self, slot):
        """Совместная работа: однократная задача на одном компьютере. Без синхронизации — всегда 'won'."""
        if not self.sync_enabled():
            return "won"
        from . import sync
        try:
            return sync.claim(self.db, slot)
        except Exception as ex:  # noqa — общая папка недоступна: выполняем сами
            botmod.log(f"Совместная работа, заявка {slot}: {ex}")
            return "won"

    def tick(self):
        """Каждые 30 секунд: плановые проверки и утренняя сводка (время московское);
        повторная попытка запуска бота, если он не смог подключиться; резервная копия раз в сутки."""
        # Коммерческая версия: периодическая проверка лицензии на сервере. Пока лицензирование выключено,
        # lic.enabled() == False и этот блок ничего не делает - поведение не меняется.
        if lic.enabled(self.db) and datetime.now() >= getattr(self, "_next_license", datetime.min):
            self._next_license = datetime.now() + timedelta(hours=6)
            threading.Thread(target=lambda: lic.refresh(Database(db_path())),
                             daemon=True, name="Проверка лицензии").start()
        if lic.is_blocked(self.db):
            # Нет действующей подписки: фоновые функции (мониторинг, бот, веб, портал, синхронизация) остановлены.
            # Резервные копии своих данных продолжают делаться, просмотр и выгрузка дел доступны.
            if self.bot is not None or self._bot_wanted:
                self.stop_bot()
            day0 = datetime.now().strftime("%Y-%m-%d")
            if self.db.get_setting("last_backup_day") != day0:
                self.db.set_setting("last_backup_day", day0)
                self.backup_now()
            return
        portals_on = blocks.block_enabled(self.db, "portals")
        daily = (self.db.get_setting("portals_mode", "daily") or "daily") == "daily"
        if daily and portals_on:
            # один раз в день: при запуске программы (через минуту после запуска) — с возможностью ввести
            # одноразовый код; если программа работает с вечера — в заданное время
            today_ = datetime.now().strftime("%Y-%m-%d")
            started = datetime.now() - self._started_at >= timedelta(seconds=60)
            configured = bool(self.db.get_setting("esia_password", "") or self.db.get_setting("gas_last", ""))
            if self.db.get_setting("gas_enabled", "1") == "1" and started and configured and \
                    self.db.get_setting("portals_day", "") != today_ and \
                    (not self._portals_first_done or datetime.now().strftime("%H:%M") >= (self.db.get_setting("portals_time", "09:00") or "09:00")):
                self.portals_daily(interactive=not self._portals_first_done)
            if started:
                self._portals_first_done = True
        if not daily and portals_on and self.db.get_setting("gas_enabled", "1") == "1" and datetime.now() >= self._next_gas:
            try:
                minutes = max(10, int(self.db.get_setting("gas_interval", "30") or 30))
            except ValueError:
                minutes = 30
            self._next_gas = datetime.now() + timedelta(minutes=minutes)
            from . import gas
            if gas.chrome(self.db).running():
                self.gas_refresh()
        if not daily and portals_on and self.db.get_setting("mos_lk_enabled", "1") == "1" and datetime.now() >= self._next_mos:
            try:
                minutes = max(10, int(self.db.get_setting("gas_interval", "30") or 30))
            except ValueError:
                minutes = 30
            self._next_mos = datetime.now() + timedelta(minutes=minutes)
            from . import gas
            if gas.chrome(self.db).running():
                self.mos_refresh()
        from . import resources as R
        eco = R.economy(self.db)
        if datetime.now() >= self._next_feed:
            self._next_feed = datetime.now() + timedelta(minutes=15 if eco else 5)
            from . import calendar_sync as CAL
            # календарь пересобирается, только если данные изменились (или раз в полчаса — прошедшие события)
            if CAL.feed_enabled(self.db) and R.need("feed", 1800):
                self.feed_refresh()
        if datetime.now() >= getattr(self, "_next_load_log", datetime.now()):
            self._next_load_log = datetime.now() + timedelta(hours=1)
            from . import gas
            prof = gas.profile_dir()
            threading.Thread(target=lambda: R.log_snapshot(prof), daemon=True, name="Замер нагрузки").start()
        if blocks.block_enabled(self.db, "phonebook") and self.db.get_setting("phonebook_enabled", "1") == "1" \
                and datetime.now() >= self._next_pb:
            self._next_pb = datetime.now() + timedelta(hours=6)
            from . import gas
            if gas.chrome(self.db).running() and not self._gas_running:
                self.phonebook_refresh()          # только суды, сведения о которых старше заданного срока
        day = datetime.now().strftime("%Y-%m-%d")
        if self.db.get_setting("rates_day") != day:
            self.db.set_setting("rates_day", day)
            threading.Thread(target=self._update_rates, daemon=True, name="Ставки и календарь").start()
        if self.db.get_setting("last_backup_day") != day:
            self.db.set_setting("last_backup_day", day)
            self.backup_now()
        if self._deadlines_day != day and not self._running_check:
            self._deadlines_day = day
            self.refresh_deadlines()
        if setting(self.db, "auto_update") == "1" and datetime.now() >= self._next_update_check:
            self._next_update_check = datetime.now() + timedelta(hours=1)
            self.check_update_background()
        if self._bot_wanted and not self._connecting and not self.bot_alive() and self._last_attempt \
                and datetime.now() - self._last_attempt > timedelta(minutes=5):
            self.start_bot()
        if datetime.now() >= self._next_sync and blocks.block_enabled(self.db, "sync") and self.sync_enabled():
            self._next_sync = datetime.now() + timedelta(seconds=120 if eco else 30)
            self.sync_now()
        if self._retry_ids and self._retry_at and datetime.now() >= self._retry_at and not self._running_check:
            ids, self._retry_ids, self._retry_at = self._retry_ids, [], None
            self.run_check(ids, source="повтор после сбоя сайта суда")
        now = msk_now()
        hm, today = now.strftime("%H:%M"), now.strftime("%Y-%m-%d")
        pending = [t for t in parse_times(setting(self.db, "check_times"))
                   if hm >= t and self.db.get_setting(f"done_check_{t}") != today]
        if pending and not self._running_check:
            verdict = self._claim(f"check_{today}_{pending[-1].replace(':', '')}")
            if verdict == "lost":            # проверку выполняет другой компьютер
                for t in pending:
                    self.db.set_setting(f"done_check_{t}", today)
                pending = []
            elif verdict == "wait":
                pending = []
        if pending and not self._running_check:
            # если программа была выключена и пропущено несколько плановых проверок — выполняется одна;
            # давно рассмотренные дела без заседаний и сроков — только при первой проверке дня (archive_rules)
            from . import archive_rules as AR
            times = parse_times(setting(self.db, "check_times"))
            first_of_day = bool(times) and times[0] in pending
            try:
                ids = AR.scheduled_ids(self.db, first_of_day)
            except Exception:  # noqa — правило не должно мешать проверке
                ids = [c["id"] for c in self.db.cases() if c["monitored"]]
            if not ids or self.run_check(ids, source=f"по расписанию {pending[-1]}"):
                for t in pending:
                    self.db.set_setting(f"done_check_{t}", today)
        st = parse_times(setting(self.db, "summary_time"))
        if st and setting(self.db, "summary_enabled") == "1" and hm >= st[0] \
                and self.db.get_setting("done_summary") != today and not self._running_check \
                and self._claim(f"summary_{today}") != "wait":
            token = self.token() if self._claim(f"summary_{today}") == "won" else ""
            api = self.tg_api()
            if token:
                def send():
                    try:
                        botmod.broadcast_summary(api, Database(db_path()))
                    except Exception as ex:  # noqa
                        botmod.log(f"Ошибка сводки: {ex}")
                threading.Thread(target=send, daemon=True).start()
            self.db.set_setting("done_summary", today)


# ---------- автозапуск Windows ----------
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_enabled():
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, "CourtMonitor")
            return True
    except OSError:
        return False


def set_autostart(on: bool):
    if sys.platform != "win32":
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            from .paths import external_path       # постоянный путь, не папка версии (план 7.1; рецензия W3-A2 С1)
            winreg.SetValueEx(k, "CourtMonitor", 0, winreg.REG_SZ, f'"{external_path()}" --minimized')
        else:
            try:
                winreg.DeleteValue(k, "CourtMonitor")
            except OSError:
                pass
