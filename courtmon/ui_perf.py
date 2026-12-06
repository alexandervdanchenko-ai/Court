"""Раздел настроек «Производительность»: панель «Нагрузка» (память и процессор по группам процессов, кнопка
«Освободить память»), состояние фоновых задач службы, предупреждение о рабочей папке в OneDrive и настройка отката
«загружать весь код при запуске» (preload-all).

Пакет W5-C плана оптимизации; функция Ф3 плана функционального развития. Замеры и опрос состояния идут только пока
соответствующая панель видима (VisibleTimer): при скрытой вкладке, свёрнутом окне или окне в трее ничего не
опрашивается. Модуль загружается только вместе с вкладкой «Настройки» (ленивые вкладки W4-A)."""
import os
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QCheckBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

LOAD_EVERY_MS = 15000      # панель «Нагрузка»: автоматический замер (окно замера процессора 1 с, в фоне)
TASKS_EVERY_MS = 5000      # состояние фоновых задач (дешёвый снимок под блокировкой исполнителей)
FREE_IDLE_S = 120          # «Освободить память»: ресурс неактивен не меньше 2 минут
POOL_TITLES = (("check", "Проверка дел"), ("urgent", "Срочные задачи"), ("long", "Длительные задачи"))


# ---------------------------------------------------------------- опрос только при видимой панели
class VisibleTimer(QObject):
    """Таймер, который работает, только пока виджет виден: запускается при показе (и сразу вызывает fn),
    останавливается при скрытии (другая вкладка, окно скрыто в трей). Пока окно свёрнуто, вызовы пропускаются."""

    def __init__(self, widget, interval_ms, fn, fire_on_show=True):
        super().__init__(widget)
        self.widget, self.fn, self.fire_on_show = widget, fn, fire_on_show
        self.calls = 0
        self.timer = QTimer(self)
        self.timer.setInterval(interval_ms)
        self.timer.timeout.connect(self._tick)
        widget.installEventFilter(self)
        if widget.isVisible():
            self.timer.start()

    def eventFilter(self, obj, ev):
        if obj is self.widget:
            t = ev.type()
            if t == QEvent.Show:
                if not self.timer.isActive():
                    self.timer.start()
                    if self.fire_on_show:
                        QTimer.singleShot(0, self._tick)
            elif t == QEvent.Hide:
                self.timer.stop()
        return False

    def active(self):
        return self.timer.isActive()

    def _tick(self):
        w = self.widget
        try:
            if not w.isVisible():
                self.timer.stop()
                return
            if w.window().isMinimized():
                return
        except RuntimeError:            # виджет уже удалён
            self.timer.stop()
            return
        self.calls += 1
        self.fn()


# ---------------------------------------------------------------- рабочая папка в OneDrive
def _onedrive_roots():
    return [Path(os.environ[k]) for k in ("OneDriveCommercial", "OneDrive", "OneDriveConsumer") if os.environ.get(k)]


def in_onedrive(path) -> bool:
    """Путь в папке, синхронизируемой OneDrive (по имени пути, как Database при выборе журнала WAL, и по
    переменным окружения OneDrive*)."""
    s = str(path)
    if "onedrive" in s.lower():
        return True
    p = os.path.normcase(os.path.abspath(s))
    for r in _onedrive_roots():
        root = os.path.normcase(os.path.abspath(str(r)))
        if p == root or p.startswith(root.rstrip("\\/") + os.sep):
            return True
    return False


def onedrive_notice(path=None) -> str:
    """Предупреждение, если рабочая база программы лежит в папке OneDrive, или ""."""
    if path is None:
        from .paths import db_path
        path = db_path()
    if not in_onedrive(path):
        return ""
    return (f"Рабочая база программы находится в папке OneDrive ({Path(path).parent}). В такой папке база работает "
            "без журнала WAL: окно программы, Telegram-бот и проверка дел ждут друг друга, и окно может "
            "«зависать» до 30 секунд; кроме того, OneDrive выгружает базу в облако при каждом изменении. "
            "Рекомендуется перенести рабочую папку вне OneDrive (например, на диск D) кнопкой переноса рабочей папки. "
            "Совместная работа компьютеров идёт через отдельную общую папку и от переноса не зависит.")


def warn_label(text):
    """Заметное предупреждение в цветах текущего оформления."""
    from . import theme
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
    lab.setObjectName("perfWarning")
    fg, bg = theme.color("warningText", "#8A4B00"), theme.color("warningTint", "#FFF4E0")
    lab.setStyleSheet(f"QLabel#perfWarning {{ color: {fg}; background: {bg}; padding: 6px; border-radius: 3px; }}")
    return lab


# ---------------------------------------------------------------- настройка отката preload-all (контракт W4-A)
def preload_flag():
    """Файл-признак preload-all в корне установки или None (старая схема, исходники: переключатель не нужен -
    там весь код загружается всегда)."""
    try:
        from . import layout, preload
        root = layout.version_root() if layout.versioned() else None
        return root / preload.PRELOAD_ALL_FLAG if root else None
    except Exception:  # noqa
        return None


def set_preload_all(on: bool):
    """Создать или удалить файл preload-all. Возвращает текст ошибки или ""."""
    f = preload_flag()
    if f is None:
        return "Настройка действует только в установке новой схемы (папка версии и запускатель)."
    try:
        if on:
            f.write_text("Загружать весь код при запуске (откат). Удалите файл, чтобы вернуть обычный запуск.\n",
                         encoding="utf-8")
        elif f.exists():
            f.unlink()
        return ""
    except OSError as ex:
        return f"Не удалось изменить настройку: {ex}"


# ---------------------------------------------------------------- состояние фоновых задач службы
def tasks_text(st) -> str:
    """Текст для окна по svc.task_status(): идущие, зависшие и отложенные (ждут в очереди) задачи."""
    lines = []
    for key, title in POOL_TITLES:
        s = (st or {}).get(key) or {}
        running = list(s.get("running") or [])
        queued = list(s.get("queued") or [])
        hung = [r for r in running if r.endswith("(зависла)")]
        parts = []
        if running:
            parts.append("выполняются: " + ", ".join(running))
        if queued:
            parts.append(f"ждут очереди ({len(queued)}): " + ", ".join(queued[:6]) + (" …" if len(queued) > 6 else ""))
        if s.get("stuck"):
            parts.append(f"зависших потоков: {s['stuck']}")
        lines.append(f"{title}: " + ("; ".join(parts) if parts else "нет"))
        if hung:
            lines.append("  внимание: задача отмечена зависшей; если это продолжается долго, перезапустите программу")
    inc = list((st or {}).get("incidents") or [])
    if inc:
        lines.append("")
        lines.append("Задержки и зависания с последней сводки:")
        lines += [f"- {x}" for x in inc[-5:]]
    return "\n".join(lines)


# ---------------------------------------------------------------- «Освободить память»
def service_busy(svc):
    """Функция занятости браузера задачами службы для cdp.close_idle: строка-причина или "" (Service.busy и
    Service.browser_busy). При любой неясности - причина (ничего не закрывать)."""
    def busy():
        try:
            if svc.busy():
                return "идёт проверка дел или разбор её результатов"
            return svc.browser_busy()
        except Exception as ex:  # noqa
            return f"занятость службы не определена: {ex}"
    return busy


SEARCH_TEXT = {"none": "Поиск по документам (kensaku-cli): не запущен.",
               "busy": "Поиск по документам: идёт запрос - оставлен.",
               "idle": "Поиск по документам: запросы были недавно - оставлен.",
               "closed": "Поиск по документам: kensaku-cli закрыт (запустится снова при следующем поиске)."}


def close_search_idle(idle_s=FREE_IDLE_S):
    """kensaku-cli окна программы: docsearch.close_idle, если модуль поиска уже загружен (иначе kensaku-cli в этом
    процессе не запускался). Индексатор Kensaku в трее и kensaku-cli серверов MCP не затрагиваются."""
    ds = sys.modules.get("courtmon.docsearch")
    if ds is None:
        return SEARCH_TEXT["none"]
    try:
        return SEARCH_TEXT.get(ds.close_idle(idle_s), SEARCH_TEXT["none"])
    except Exception as ex:  # noqa
        return f"Поиск по документам: не закрыт ({ex})."


def close_browser_idle(svc, idle_s=FREE_IDLE_S):
    """Окно браузера программы: cdp.close_idle с занятостью службы. Закрываются только вкладки и окно программы
    (и вкладки и пространство задач CourtMonitor в ego, но не сам ego); вход, капча, заполненная форма, фокус
    пользователя и плановая работа в ближайшие минуты - браузер остаётся. Возвращает текст для окна."""
    reasons = []
    try:
        from . import cdp
        from .db import Database
        from .paths import db_path
        try:
            nxt = svc.seconds_to_next_check()
        except Exception:  # noqa
            nxt = None
        done = cdp.close_idle(Database(db_path()), busy=service_busy(svc), next_job_in=nxt, idle_s=idle_s,
                              log=reasons.append)
    except Exception as ex:  # noqa
        return f"Окно браузера программы: не закрыто ({ex})."
    if done:
        return "Окно браузера программы: закрыто то, что не использовалось (откроется снова при необходимости)."
    why = "; ".join(r for r in reasons if r)
    return "Окно браузера программы: оставлено" + (f" ({why})." if why else " (не открыто или используется).")


def portals_used(db) -> bool:
    """Программа читает порталы со входом (ГАС «Правосудие», личный кабинет mos-gorsud.ru): в окне браузера
    программы может быть выполнен вход, и его закрытие потребует нового входа (рецензия W5-C, Р1)."""
    try:
        return any(db.get_setting(k, "") for k in ("gas_last", "mos_lk_last", "esia_password"))
    except Exception:  # noqa - не прочитали: считаем, что вход возможен (спросить)
        return True


def free_memory(svc, idle_s=FREE_IDLE_S, browser=True):
    """Завершить принадлежащие программе неактивные ресурсы (функция Ф3). Не из потока окна (до нескольких секунд).
    browser=False - окно браузера программы не трогать (пользователь не подтвердил закрытие окна со входом)."""
    import gc
    out = [close_browser_idle(svc, idle_s) if browser else
           "Окно браузера программы: оставлено (вход на порталы сохраняется).", close_search_idle(idle_s)]
    gc.collect()
    return out


# ---------------------------------------------------------------- панель «Нагрузка»
def load_text(snap, R, own=None):
    text = R.describe(snap)
    if snap and snap.get("_total_mb"):
        used = sum(v[1] for k, v in snap.items() if not k.startswith("_"))
        text += f"\nВсего: {used:.0f} МБ из {snap['_total_mb'] / 1024:.0f} ГБ памяти компьютера"
    if own:
        bits = [f"{name} {own[k]}" for k, name in (("threads", "потоков"), ("handles", "дескрипторов"),
                                                    ("gdi", "объектов GDI"), ("user", "объектов USER"))
                if own.get(k) is not None]
        if bits:
            text += "\nОкно программы (этот процесс): " + ", ".join(bits)
    ops = sorted(R.op_summary().items(), key=lambda kv: -kv[1][1])[:6]
    if ops:
        text += "\n\nФоновые операции с запуска программы (раз · всего · дольше всего):\n" + "\n".join(
            f"{name}: {n} · {tot:.1f} с · {mx:.1f} с" for name, (n, tot, mx) in ops)
    return text


class _Bus(QObject):
    load = Signal(str)
    freed = Signal(str)


class PerfPanel(QObject):
    """Содержимое раздела «Производительность» окна настроек. tab - SettingsTab (db, svc, load_label уже созданы)."""

    def __init__(self, tab, page_layout, load_group, load_form):
        super().__init__(tab)
        self.tab, self.db, self.svc = tab, tab.db, tab.svc
        self._bus = _Bus(self)
        self._bus.load.connect(self._show_load)
        self._bus.freed.connect(self._show_freed)
        self._measuring = False
        self._freeing = False
        self.measures = 0

        note = onedrive_notice()
        self.onedrive_label = None
        if note:
            gw = QGroupBox("Рабочая папка в OneDrive"); vw = QVBoxLayout(gw)
            self.onedrive_label = warn_label(note)
            vw.addWidget(self.onedrive_label)
            b = QPushButton("Перенести рабочую папку…"); b.clicked.connect(tab.move_home)
            vw.addWidget(b, alignment=Qt.AlignLeft)
            page_layout.addWidget(gw)

        # --- нагрузка: замер при показе и раз в 15 с, пока панель видна; «Освободить память»
        self.b_free = QPushButton("Освободить память")
        self.b_free.setToolTip("Закрыть то, что программа запускала и что сейчас не используется: окно браузера "
                               "программы (если в нём нет капчи, заполненной формы и работы программы; если программа читает "
                               "порталы со входом - только после подтверждения) и "
                               "поиск по документам (kensaku-cli) после 2 минут без запросов. Индексатор Kensaku в "
                               "трее, браузер ego lite и копии для Claude Desktop не затрагиваются.")
        self.b_free.clicked.connect(self.free)
        self.free_label = QLabel(""); self.free_label.setWordWrap(True)
        self.free_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        fh = QHBoxLayout(); fh.addWidget(self.b_free); fh.addStretch()
        load_form.addRow("", fh)
        load_form.addRow("", self.free_label)
        auto = QLabel("Пока этот раздел открыт, замер обновляется раз в 15 секунд; при закрытом разделе замер не "
                      "выполняется.")
        auto.setWordWrap(True); auto.setStyleSheet("color:#667085")
        load_form.addRow("", auto)
        page_layout.addWidget(load_group)
        self.load_timer = VisibleTimer(load_group, LOAD_EVERY_MS, lambda: self.measure(log=False))

        # --- фоновые задачи
        gt = QGroupBox("Фоновые задачи программы"); vt = QVBoxLayout(gt)
        self.tasks_label = QLabel("…"); self.tasks_label.setWordWrap(True)
        self.tasks_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        vt.addWidget(self.tasks_label)
        hint = QLabel("Проверка дел, чтение порталов, синхронизация и обслуживание выполняются фоновыми задачами. "
                      "«Ждут очереди» - задача поставлена и начнётся после текущих; «зависла» - задача не уложилась "
                      "в отведённое время. Обновляется раз в 5 секунд, пока раздел открыт.")
        hint.setWordWrap(True); hint.setStyleSheet("color:#667085")
        vt.addWidget(hint)
        page_layout.addWidget(gt)
        self.tasks_timer = VisibleTimer(gt, TASKS_EVERY_MS, self.show_tasks)

        # --- откат: загружать весь код при запуске (только новая схема установки)
        self.preload_box = None
        flag = preload_flag()
        if flag is not None:
            gp = QGroupBox("Загрузка кода при запуске"); vp = QVBoxLayout(gp)
            self.preload_box = QCheckBox("Загружать весь код при запуске (откат)")
            env = os.environ.get("COURTMON_PRELOAD_ALL") == "1"
            self.preload_box.setChecked(env or flag.exists())
            self.preload_box.setEnabled(not env)
            self.preload_box.toggled.connect(self._preload_toggled)
            vp.addWidget(self.preload_box)
            expl = QLabel("Обычно программа загружает части кода по мере надобности: окно открывается быстрее и "
                          "занимает меньше памяти. Включите, только если после обновления программа или копия для "
                          "Claude Desktop работает со сбоями: весь код будет загружаться сразу, как в прежних "
                          "версиях. Действует на этом компьютере для окна и копий для Claude Desktop после "
                          "перезапуска программы и Claude Desktop."
                          + (" Сейчас включено переменной окружения COURTMON_PRELOAD_ALL." if env else ""))
            expl.setWordWrap(True); expl.setStyleSheet("color:#667085")
            vp.addWidget(expl)
            self.preload_state = QLabel(""); self.preload_state.setWordWrap(True)
            vp.addWidget(self.preload_state)
            page_layout.addWidget(gp)

    # ---------- нагрузка
    def measure(self, log=True):
        """Замер в фоне (окно замера процессора 1 с). log - записать строку в журнал нагрузки (кнопка «Замерить»)."""
        if self._measuring:
            return False
        self._measuring = True
        self.measures += 1
        if log:
            self.tab.load_label.setText("Замер…")
        bus = self._bus

        def work():
            text = ""
            try:
                from . import gas
                from . import resources as R
                prof = gas.profile_dir()
                snap = R.log_snapshot(prof) if log else R.snapshot(prof)
                own = None
                try:
                    own = R.proc_metrics(os.getpid(), uss=False)
                except Exception:  # noqa
                    pass
                text = load_text(snap, R, own)
            except Exception as ex:  # noqa
                text = f"Замер не выполнен: {ex}"
            try:
                bus.load.emit(text)
            except RuntimeError:        # окно закрыто
                pass
        threading.Thread(target=work, daemon=True, name="Замер нагрузки").start()
        return True

    def _show_load(self, text):
        self._measuring = False
        self.tab.load_label.setText(text)

    def ask_browser(self):
        """Подтверждение закрытия окна браузера, если в нём мог быть выполнен вход на порталы: True - закрывать,
        False - только остальное, None - отмена. Фокус в момент нажатия кнопки - в окне программы, поэтому защита
        «пользователь работает в браузере» здесь не срабатывает (рецензия W5-C, Р1)."""
        if not portals_used(self.db):
            return True
        from PySide6.QtWidgets import QMessageBox
        r = QMessageBox.question(
            self.tab, "Освободить память",
            "В окне браузера программы может быть выполнен вход в ГАС «Правосудие» или личный кабинет "
            "mos-gorsud.ru. Если окно закроется, при следующем чтении потребуется новый вход (возможно, с кодом "
            "из СМС).\n\nЗакрыть и окно браузера программы?\n\n«Да» - закрыть неиспользуемое, включая окно "
            "браузера; «Нет» - оставить окно браузера, закрыть остальное.",
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.No)
        if r == QMessageBox.Cancel:
            return None
        return r == QMessageBox.Yes

    def free(self):
        if self._freeing:
            return
        browser = self.ask_browser()
        if browser is None:
            return
        self._freeing = True
        self.b_free.setEnabled(False)
        self.free_label.setText("Освобождаю…")
        bus, svc = self._bus, self.svc

        def work():
            try:
                text = "\n".join(free_memory(svc, browser=browser))
            except Exception as ex:  # noqa
                text = f"Не выполнено: {ex}"
            try:
                from . import bot as botmod
                botmod.log("Освободить память (окно настроек): " + text.replace("\n", " "))
            except Exception:  # noqa
                pass
            try:
                bus.freed.emit(text)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True, name="Освободить память").start()

    def _show_freed(self, text):
        self._freeing = False
        self.b_free.setEnabled(True)
        self.free_label.setText(text)
        self.measure(log=False)

    # ---------- фоновые задачи
    def show_tasks(self):
        try:
            self.tasks_label.setText(tasks_text(self.svc.task_status()))
        except Exception as ex:  # noqa
            self.tasks_label.setText(f"Состояние недоступно: {ex}")

    # ---------- откат загрузки кода
    def _preload_toggled(self, on):
        err = set_preload_all(on)
        if err:
            self.preload_box.blockSignals(True)
            self.preload_box.setChecked(not on)
            self.preload_box.blockSignals(False)
            self.preload_state.setText(err)
            return
        self.preload_state.setText("Сохранено. Вступит в силу после перезапуска программы и Claude Desktop.")

