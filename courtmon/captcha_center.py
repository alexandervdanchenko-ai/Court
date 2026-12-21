"""Единый центр капчи и ручных проверок браузера.

Ядро не знает о Qt, конкретных сайтах и устройстве вкладок. Модули сайтов создают заявку, переводят её в
активное состояние перед выводом вкладки на передний план и завершают после появления содержимого. Окно программы
может подписаться на события и показать очередь «Требуют действия». Капчу проходит только человек.

Ресурсы: потоков и таймеров нет; состояние хранится в одном небольшом JSON (не более MAX_TICKETS заявок), запись
атомарная и выполняется только при изменении. Повторная заявка с тем же ключом не создаёт записи и уведомления.
URL нужен для восстановления очереди после перезапуска; содержимое страниц, cookie, ответы капчи и коды не хранятся.
"""
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

WAITING = "waiting"
ACTIVE = "active"
RESOLVED = "resolved"
EXPIRED = "expired"
PENDING = (WAITING, ACTIVE)
MAX_TICKETS = 200
DONE_TTL = 24 * 3600
REMINDER_S = 30 * 60
RETRY_BASE_S = 60
RETRY_MAX_S = 15 * 60


class CaptchaBusy(Exception):
    """Другая ручная проверка уже находится на переднем плане."""


def _clean(value, limit):
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(value or "")).strip()[:limit]


def _default_path():
    from .cdp import state_dir
    return state_dir() / "captcha-center.json"


class CaptchaCenter:
    """Потокобезопасная очередь ручных проверок с необязательным сохранением на диск."""

    def __init__(self, path=None, notifier=None, clock=time.time, reminder_s=REMINDER_S, max_tickets=MAX_TICKETS):
        self.path = Path(path) if path is not None else _default_path()
        self.notifier = notifier
        self.clock = clock
        self.reminder_s = max(0, int(reminder_s))
        self.max_tickets = max(10, int(max_tickets))
        self._lock = threading.RLock()
        self._tickets = {}
        self._sources = {}
        self._load()

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            tickets = data.get("tickets", {})
            sources = data.get("sources", {})
            if not isinstance(tickets, dict) or not isinstance(sources, dict):
                return
        except (OSError, ValueError, TypeError):
            return
        now = self.clock()
        for key, value in list(tickets.items())[:self.max_tickets]:
            if not isinstance(value, dict) or value.get("state") not in PENDING + (RESOLVED, EXPIRED):
                continue
            rec = dict(value)
            rec["id"] = str(key)[:32]
            rec["source"] = _clean(rec.get("source"), 80) or "site"
            rec["state"] = WAITING if rec["state"] == ACTIVE else rec["state"]  # активный процесс уже завершён
            rec["owner"] = ""  # claim не переживает перезапуск: прежнего worker уже нет
            self._tickets[rec["id"]] = rec
        for source, value in sources.items():
            if isinstance(value, dict):
                self._sources[_clean(source, 80)] = dict(value)
        self._purge(now, save=False)

    def _save(self):
        if not self.path:
            return
        data = {"version": 1, "tickets": self._tickets, "sources": self._sources}
        tmp = self.path.with_name(self.path.name + f".{os.getpid()}.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(tmp), os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, self.path)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass

    def _purge(self, now, save=True):
        done = [k for k, t in self._tickets.items()
                if t.get("state") not in PENDING and now - float(t.get("updated_at") or 0) > DONE_TTL]
        for key in done:
            self._tickets.pop(key, None)
        if len(self._tickets) > self.max_tickets:
            ordered = sorted(self._tickets.items(), key=lambda p: float(p[1].get("updated_at") or 0))
            for key, rec in ordered:
                if len(self._tickets) <= self.max_tickets:
                    break
                if rec.get("state") not in PENDING:
                    self._tickets.pop(key, None)
            if len(self._tickets) > self.max_tickets:  # аварийный предел даже для старых ожидающих заявок
                for key, _rec in ordered[:len(self._tickets) - self.max_tickets]:
                    self._tickets.pop(key, None)
        if save and done:
            self._save()

    @staticmethod
    def _same(a, source, url, case_ref):
        return (a.get("state") in PENDING and a.get("source") == source
                and a.get("url", "") == url and a.get("case_ref", "") == case_ref)

    def request(self, source, url="", case_ref="", reason="", checkpoint="", ready_js=""):
        """Создать или вернуть существующую заявку. Уведомление — только для действительно новой заявки.

        ready_js — условие готовности страницы из вызова worker; хранится, чтобы окно программы могло само
        заметить пройденную человеком проверку и продолжить прерванное чтение, если worker уже не работает
        (перезапуск программы). Содержимого страниц и секретов здесь нет.
        """
        source = _clean(source, 80) or "site"
        url, case_ref = _clean(url, 2000), _clean(case_ref, 160)
        reason, checkpoint = _clean(reason, 300), _clean(checkpoint, 1000)
        ready_js = _clean(ready_js, 2000)
        event = None
        with self._lock:
            for rec in self._tickets.values():
                if self._same(rec, source, url, case_ref):
                    if ready_js and not rec.get("ready_js"):
                        rec["ready_js"] = ready_js
                        rec["updated_at"] = self.clock()
                        self._save()
                    return dict(rec)
            now = self.clock()
            self._purge(now)
            key = uuid.uuid4().hex[:16]
            rec = {"id": key, "source": source, "url": url, "case_ref": case_ref, "reason": reason,
                   "checkpoint": checkpoint, "ready_js": ready_js, "state": WAITING, "created_at": now,
                   "updated_at": now, "remind_at": now + self.reminder_s, "last_error": "", "owner": ""}
            self._tickets[key] = rec
            self._purge(now, save=False)       # предел действует и после добавления новой заявки
            src = self._sources.setdefault(source, {})
            src["requested"] = int(src.get("requested") or 0) + 1
            src["updated_at"] = now
            self._save()
            event = ("required", dict(rec))
        self._emit(event)
        return dict(rec)

    def get(self, ticket_id):
        with self._lock:
            rec = self._tickets.get(str(ticket_id))
            return dict(rec) if rec else None

    def activate(self, ticket_id, owner=None):
        """Занять передний план. Одновременно активна только одна заявка.

        owner — случайный идентификатор одного вызова worker. Повторный вызов того же worker идемпотентен,
        другой worker не может присоединиться к уже обрабатываемой заявке. UI вызывает метод без owner: он
        может вернуть человека на активную вкладку, а ожидающий worker затем принимает такую заявку от UI.
        """
        key = str(ticket_id)
        with self._lock:
            rec = self._tickets.get(key)
            if not rec or rec.get("state") not in PENDING:
                return False
            claimed = rec.get("owner") or ""
            if rec.get("state") == ACTIVE:
                if owner is None:
                    return True                 # UI лишь возвращает человека на существующую вкладку
                if claimed and claimed != owner:
                    return False                # ту же заявку уже читает другой worker
            else:
                for other in self._tickets.values():
                    if other.get("state") == ACTIVE and other.get("id") != key:
                        return False
            rec["state"] = ACTIVE
            rec["owner"] = claimed if owner is None else owner
            rec["updated_at"] = self.clock()
            self._save()
            return True

    def resolve(self, ticket_id, owner=None):
        """Отметить успех; если owner задан, завершить может только владелец claim."""
        key = str(ticket_id)
        event = None
        with self._lock:
            rec = self._tickets.get(key)
            if not rec or rec.get("state") == RESOLVED:
                return dict(rec) if rec else None
            if rec.get("state") not in PENDING:
                return dict(rec)
            if owner is not None and (rec.get("owner") or "") != owner:
                return None
            now = self.clock()
            rec.update(state=RESOLVED, updated_at=now, last_error="", owner="")
            src = self._sources.setdefault(rec["source"], {})
            src.update(failures=0, retry_after=0.0, last_error="", resolved=int(src.get("resolved") or 0) + 1,
                       updated_at=now)
            self._save()
            event = ("resolved", dict(rec))
        self._emit(event)
        return dict(rec)

    def expire(self, ticket_id, error="", retry=True, owner=None):
        """Завершить ожидание без результата и назначить паузу перед новой серией обращений к сайту.

        Если owner задан (включая намеренно пустой owner UI), чужой активный worker не затрагивается.
        """
        key = str(ticket_id)
        event = None
        with self._lock:
            rec = self._tickets.get(key)
            if not rec or rec.get("state") not in PENDING:
                return dict(rec) if rec else None
            if owner is not None and (rec.get("owner") or "") != owner:
                return None
            now = self.clock()
            rec.update(state=EXPIRED, updated_at=now, last_error=_clean(error, 300), owner="")
            src = self._sources.setdefault(rec["source"], {})
            failures = int(src.get("failures") or 0) + (1 if retry else 0)
            delay = min(RETRY_MAX_S, RETRY_BASE_S * (2 ** min(failures - 1, 10))) if retry else 0
            src.update(failures=failures, retry_after=now + delay if delay else 0.0,
                       last_error=_clean(error, 300), updated_at=now)
            self._save()
            event = ("expired", dict(rec))
        self._emit(event)
        return dict(rec)

    def cancel(self, ticket_id):
        """Снять заявку без паузы источника (например, пользователь закрыл задачу)."""
        with self._lock:
            rec = self._tickets.pop(str(ticket_id), None)
            if rec:
                self._save()
            return rec is not None

    def retry_wait(self, source):
        with self._lock:
            until = float((self._sources.get(_clean(source, 80)) or {}).get("retry_after") or 0)
            return max(0.0, until - self.clock())

    def pending(self, source=None):
        source = _clean(source, 80) if source else ""
        with self._lock:
            rows = [dict(t) for t in self._tickets.values()
                    if t.get("state") in PENDING and (not source or t.get("source") == source)]
        return sorted(rows, key=lambda t: (t.get("state") != ACTIVE, t.get("created_at") or 0))

    def sources(self):
        """Сводка по сайтам для строки состояния; без содержимого страниц и секретов."""
        with self._lock:
            names = set(self._sources) | {t.get("source") for t in self._tickets.values()}
            out = {}
            for name in names:
                src = dict(self._sources.get(name) or {})
                src["pending"] = sum(1 for t in self._tickets.values()
                                     if t.get("source") == name and t.get("state") in PENDING)
                src["retry_wait"] = max(0.0, float(src.get("retry_after") or 0) - self.clock())
                out[name] = src
            return out

    def due_reminders(self):
        """Отправить напоминания по уже ожидающим заявкам. Вызывается существующим циклом окна/службы."""
        events = []
        with self._lock:
            now = self.clock()
            changed = False
            for rec in self._tickets.values():
                if rec.get("state") == WAITING and float(rec.get("remind_at") or 0) <= now:
                    rec["remind_at"] = now + self.reminder_s
                    rec["updated_at"] = now
                    changed = True
                    events.append(("reminder", dict(rec)))
            if changed:
                self._save()
        for event in events:
            self._emit(event)
        return len(events)

    def _emit(self, event):
        if not event or not self.notifier:
            return
        try:
            self.notifier(*event)
        except Exception:  # noqa - уведомление не должно прерывать мониторинг
            pass


_default = None
_default_lock = threading.Lock()


def center():
    """Ленивый экземпляр процесса: модуль cdp и файловое состояние не загружаются без необходимости."""
    global _default
    if _default is None:
        with _default_lock:
            if _default is None:
                _default = CaptchaCenter()
    return _default


def request(source, url="", case_ref="", reason="", checkpoint="", ready_js=""):
    return center().request(source, url, case_ref, reason, checkpoint, ready_js)


def activate(ticket_id, owner=None):
    return center().activate(ticket_id, owner)


def resolve(ticket_id, owner=None):
    return center().resolve(ticket_id, owner)


def expire(ticket_id, error="", retry=True, owner=None):
    return center().expire(ticket_id, error, retry, owner)


def retry_wait(source):
    """Секунд до конца паузы источника для планировщика службы, без создания центра ради опроса: пока заявок
    в этом сеансе не было, паузы нет. Гарантией остаётся отказ новой серии обращений в captcha_browser.run;
    здесь - только экономия: не ставить в расписание задачи сайта, у которого пауза ещё не кончилась."""
    instance = _default
    if instance is None:
        return 0.0
    try:
        return instance.retry_wait(source)
    except Exception:  # noqa - опрос не должен мешать расписанию
        return 0.0


def pending_count():
    """Число ожидающих человека проверок браузера без создания центра ради опроса (0, если центра ещё нет)."""
    instance = _default
    if instance is None:
        return 0
    try:
        return len(instance.pending())
    except Exception:  # noqa
        return 0
