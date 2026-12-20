"""Видимая часть единого центра капчи: кнопка в строке состояния и уведомления.

Подключается из main.py после создания MainWindow. Свой QTimer не создаётся: используется уже существующий
таймер службы окна. События рабочих потоков передаются в GUI через queued Qt signal, обращения к виджетам из
потоков мониторинга нет. Нажатие кнопки сразу открывает самую старую ожидающую проверку.
"""
import time

SOURCE_NAMES = {
    "kad": "КАД Арбитр",
    "mos": "mos-gorsud.ru",
    "gas": "ГАС «Правосудие»",
    "sudrf": "Сайт суда",
}


def source_name(source):
    return SOURCE_NAMES.get(source, source or "Сайт суда")


class CaptchaController:
    def __init__(self, window, center):
        from PySide6.QtCore import QObject, Qt, Signal
        from PySide6.QtWidgets import QPushButton

        class Bridge(QObject):
            changed = Signal(str, str, str)

        self.window = window
        self.center = center
        self.bridge = Bridge(window)
        self.bridge.changed.connect(self._on_event, Qt.QueuedConnection)
        self.button = QPushButton(window)
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.clicked.connect(self.open_next)
        self.button.hide()
        window.statusBar().addPermanentWidget(self.button)
        self._signature = None
        self._last_reminder_check = 0.0

    def notify(self, event, ticket):
        """Вызывается CaptchaCenter в любом потоке; здесь только безопасная отправка Qt-сигнала."""
        try:
            self.bridge.changed.emit(str(event), str(ticket.get("source") or ""), str(ticket.get("id") or ""))
        except Exception:  # noqa - окно уже закрывается
            pass

    def _on_event(self, event, source, _ticket_id):
        self.refresh()
        if event in ("required", "reminder"):
            count = len(self.center.pending())
            title = "Нужна проверка браузера"
            text = f"{source_name(source)}. Нажмите кнопку в строке состояния, чтобы открыть страницу."
            if count > 1:
                text += f" В очереди: {count}."
            try:
                self.window._toast(title, text)
                self.window.statusBar().showMessage(text, 15000)
            except Exception:  # noqa - уведомление не должно влиять на проверку дела
                pass

    def tick(self):
        """Существующий таймер службы: дешёвое обновление и напоминания не чаще раза в 30 секунд."""
        self.refresh()
        now = time.monotonic()
        if now - self._last_reminder_check >= 30:
            self._last_reminder_check = now
            self.center.due_reminders()

    def refresh(self):
        rows = self.center.pending()
        sources = self.center.sources()
        signature = tuple((r["id"], r["state"]) for r in rows) + tuple(
            (name, int(info.get("retry_wait") or 0) // 60) for name, info in sorted(sources.items()))
        if signature == self._signature:
            return
        self._signature = signature
        self.button.setVisible(bool(rows))
        if not rows:
            self.button.setToolTip("")
            return
        active = sum(1 for r in rows if r.get("state") == "active")
        self.button.setText(f"Требуется проверка: {len(rows)}")
        lines = [f"{source_name(r.get('source'))}: {r.get('reason') or 'нужно действие пользователя'}" for r in rows[:8]]
        if active:
            lines.insert(0, f"На переднем плане: {active}. Нажмите, чтобы вернуться к странице.")
        else:
            lines.insert(0, "Нажмите, чтобы открыть страницу проверки.")
        paused = [f"{source_name(name)}: пауза {int(info['retry_wait']) // 60 + 1} мин"
                  for name, info in sorted(sources.items()) if info.get("retry_wait", 0) > 0]
        self.button.setToolTip("\n".join(lines + paused))

    def open_next(self):
        rows = self.center.pending()
        if rows:
            self.open_ticket(rows[0]["id"])

    def open_ticket(self, ticket_id):
        """Открыть существующую вкладку/URL в браузере программы. Капчу проходит человек."""
        rec = self.center.get(ticket_id)
        if not rec or not rec.get("url"):
            self.refresh()
            return False
        activated_here = rec.get("state") != "active"
        if activated_here and not self.center.activate(ticket_id):
            try:
                self.window.statusBar().showMessage("Сначала завершите уже открытую проверку браузера", 10000)
            except Exception:  # noqa
                pass
            return False
        try:
            self.window.show_normal()       # сначала окно программы, затем браузер — фокус остаётся на проверке
            from .cdp import Chrome, handoff
            from .gas import port_of, profile_dir
            port = port_of(self.window.db)
            ch = Chrome(profile_dir(), port)
            if not ch.running():
                ch.launch(rec["url"])
            with ch.tab(rec["url"], rec["url"]) as tab:
                tab.call("Page.bringToFront")
                handoff(tab, f"проверка браузера: {source_name(rec['source'])}", rec["url"])
            self.refresh()
            return True
        except Exception as ex:  # noqa
            if activated_here:
                # Не блокируем всю очередь заявкой, вкладку которой открыть не удалось. Паузу источника не назначаем:
                # это локальная ошибка браузера, а не непройденная проверка сайта.
                self.center.expire(ticket_id, f"Не удалось открыть вкладку: {ex}", retry=False, owner="")
            try:
                self.window.statusBar().showMessage(f"Не удалось открыть проверку: {ex}", 15000)
            except Exception:  # noqa
                pass
            self.refresh()
            return False


def install(window):
    """Подключить центр к окну; повторный вызов возвращает прежний контроллер."""
    old = getattr(window, "_captcha_controller", None)
    if old is not None:
        return old
    from . import captcha_center as CC
    center = CC.center()
    controller = CaptchaController(window, center)
    center.notifier = controller.notify
    window._captcha_controller = controller
    timer = getattr(getattr(window, "svc", None), "timer", None)
    if timer is not None:
        timer.timeout.connect(controller.tick)
    controller.refresh()
    return controller
