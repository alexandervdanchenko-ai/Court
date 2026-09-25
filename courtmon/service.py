"""Фоновая служба внутри программы: Telegram-бот, расписание проверок, утренняя сводка, уведомления Windows."""
import secrets
import sys
import threading
from datetime import datetime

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

    # ---------- бот ----------
    def token(self):
        return self.db.get_setting("tg_token", "")

    def start_bot(self):
        self.stop_bot()
        token = self.token()
        if not token:
            self.status.emit("Бот не настроен: укажите токен")
            return False
        try:
            if not any(u["role"] == "owner" for u in self.db.tg_users()) and not self.db.get_setting("tg_pair_code"):
                self.new_pair_code()   # код привязки готов до запуска бота
            self.bot = botmod.Bot(token, on_status=self.status.emit, proxy=self.db.get_setting("tg_proxy", ""))
            self.bot.start()
            return True
        except TgError as ex:
            self.bot = None
            botmod.log(f"Запуск бота: {ex}")
            self.status.emit(f"Не удалось запустить бота: {ex}")
            return False
        except Exception as ex:  # noqa
            self.bot = None
            import traceback
            botmod.log("Запуск бота: " + traceback.format_exc())
            self.status.emit(f"Не удалось запустить бота (непредвиденная ошибка, подробности в bot.log): {ex}")
            return False

    def test_connection(self, token, proxy=""):
        """Проверка: доступен ли Telegram, верен ли токен. Возвращает (успех, текст)."""
        try:
            me = TgApi(token, proxy).me()
            return True, f"Связь с Telegram есть, токен верный. Бот: @{me.get('username')} ({me.get('first_name')})."
        except TgError as ex:
            return False, str(ex)

    def stop_bot(self):
        if self.bot:
            self.bot.stop()
            self.bot = None
            self.status.emit("Бот остановлен")

    def new_pair_code(self):
        code = f"{secrets.randbelow(10**6):06d}"
        self.db.set_setting("tg_pair_code", code)
        return code

    def new_invite(self):
        code = f"{secrets.randbelow(10**8):08d}"
        self.db.tg_new_invite(code)
        return code

    # ---------- проверки и уведомления ----------
    def run_check(self, ids, source="программа"):
        if self._running_check:
            return False
        self._running_check = True

        def work():
            try:
                res = botmod.run_checks(ids)
                res["source"] = source
                if source.startswith("по расписанию") and setting(Database(db_path()), "auto_chain") == "1":
                    try:
                        botmod.auto_chain(res)
                    except Exception as ex:  # noqa
                        botmod.log(f"Ошибка поиска вышестоящих инстанций: {ex}")
                self.after_check(res)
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
                botmod.broadcast_changes(TgApi(token, db.get_setting("tg_proxy", "")), db, res)
            except Exception as ex:  # noqa
                botmod.log(f"Ошибка рассылки: {ex}")
        if res.get("changes") and setting(db, "notify_windows") == "1":
            n = len(res["changes"])
            first = res["changes"][0]
            self.toast.emit(f"Изменения по делам: {n}", f"{first[0]}: {first[2]}"[:240])
        self.checked.emit(res)

    def tick(self):
        """Каждые 30 секунд: плановые проверки и утренняя сводка (время московское)."""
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
            proxy = self.db.get_setting("tg_proxy", "")
            if token:
                def send():
                    try:
                        botmod.broadcast_summary(TgApi(token, proxy), Database(db_path()))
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
