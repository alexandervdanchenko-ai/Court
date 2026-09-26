"""Фоновая служба внутри программы: Telegram-бот, расписание проверок, утренняя сводка, уведомления Windows."""
import secrets
import sys
import threading
from datetime import datetime, timedelta

from PySide6.QtCore import QObject, QTimer, Signal

from . import bot as botmod
from .bot_views import msk_now
from .db import Database
from .paths import db_path
from .tg_api import TgApi, TgError

DEFAULTS = {
    "check_times": "07:30, 13:00, 18:00",
    "summary_time": "08:00",
    "summary_enabled": "1",
    "notify_windows": "1",
    "close_to_tray": "1",
    "auto_chain": "1",
    "theme": "seal",
    "auto_update": "1",
    "auto_install": "1",
    "browser": "chrome",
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
    checked = Signal(dict)        # результат плановой проверки / проверки из программы
    toast = Signal(str, str)      # заголовок, текст — для уведомления Windows

    def __init__(self, db):
        super().__init__()
        self.db = db
        self.bot = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(30_000)
        self._running_check = False
        self._bot_wanted = False
        self._bot_lock = threading.Lock()
        self._bot_gen = 0
        self._connecting = False
        self._last_attempt = None
        self._next_update_check = datetime.now() + timedelta(minutes=1)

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
        token = self.token()
        if not token:
            self.status.emit("Бот не настроен: укажите токен")
            return False
        if not any(u["role"] == "owner" for u in self.db.tg_users()) and not self.db.get_setting("tg_pair_code"):
            self.new_pair_code()   # код привязки готов до запуска бота
        proxy, base = self.db.get_setting("tg_proxy", ""), self.db.get_setting("tg_api_base", "")
        self.status.emit("Подключение к Telegram…")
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
        code = f"{secrets.randbelow(10**6):06d}"
        self.db.set_setting("tg_pair_code", code)
        return code

    def new_invite(self):
        code = f"{secrets.randbelow(10**8):08d}"
        self.db.tg_new_invite(code)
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
        if self._running_check:
            return False
        self._running_check = True
        chain = setting(self.db, "auto_chain") == "1"

        def work():
            try:
                res = botmod.run_checks(ids)
                res["source"] = source
                if source.startswith("по расписанию") and chain:
                    try:
                        botmod.auto_chain(res)
                    except Exception as ex:  # noqa
                        botmod.log(f"Ошибка поиска вышестоящих инстанций: {ex}")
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
        token = db.get_setting("tg_token", "")
        if token and res.get("changes"):
            try:
                botmod.broadcast_changes(self.tg_api(db), db, res)
            except Exception as ex:  # noqa
                botmod.log(f"Ошибка рассылки: {ex}")
        if res.get("changes") and setting(db, "notify_windows") == "1":
            n = len(res["changes"])
            first = res["changes"][0]
            self.toast.emit(f"Изменения по делам: {n}", f"{first[0]}: {first[2]}"[:240])
        self.checked.emit(res)

    def tick(self):
        """Каждые 30 секунд: плановые проверки и утренняя сводка (время московское);
        повторная попытка запуска бота, если он не смог подключиться."""
        if setting(self.db, "auto_update") == "1" and datetime.now() >= self._next_update_check:
            self._next_update_check = datetime.now() + timedelta(hours=1)
            self.check_update_background()
        if self._bot_wanted and not self._connecting and not self.bot_alive() and self._last_attempt \
                and datetime.now() - self._last_attempt > timedelta(minutes=5):
            self.start_bot()
        now = msk_now()
        hm, today = now.strftime("%H:%M"), now.strftime("%Y-%m-%d")
        pending = [t for t in parse_times(setting(self.db, "check_times"))
                   if hm >= t and self.db.get_setting(f"done_check_{t}") != today]
        if pending and not self._running_check:
            # если программа была выключена и пропущено несколько плановых проверок — выполняется одна
            ids = [c["id"] for c in self.db.cases() if c["monitored"]]
            if not ids or self.run_check(ids, source=f"по расписанию {pending[-1]}"):
                for t in pending:
                    self.db.set_setting(f"done_check_{t}", today)
        st = parse_times(setting(self.db, "summary_time"))
        if st and setting(self.db, "summary_enabled") == "1" and hm >= st[0] \
                and self.db.get_setting("done_summary") != today and not self._running_check:
            token = self.token()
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
            winreg.SetValueEx(k, "CourtMonitor", 0, winreg.REG_SZ, f'"{sys.executable}" --minimized')
        else:
            try:
                winreg.DeleteValue(k, "CourtMonitor")
            except OSError:
                pass
