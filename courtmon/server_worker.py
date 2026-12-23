"""Серверный исполнитель для телефона, назначенного primary (этап К4).

Worker не является резервным координатором. Он исполняет команды только при наличии
подписанного ``role.worker``, совпадающего с собственным install_id, и живого heartbeat
именно phone-primary с тем же ``role_nonce``. При переходе на резервный ПК worker ждёт.

Activation key и firm key поступают из файлов и остаются только в памяти процесса.
Транспорт, v2 sealed bytes, курсоры, команды, статусы и snapshots используют существующие
``relay_sync``/``mobile``; отдельного канала или обхода license lock здесь нет.
"""
import argparse
import base64
import binascii
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from . import license as LIC
from . import mobile, relay_client, relay_sync, role as ROLE, sync
from .bot_views import msk_now
from .db import Database

NODE_RE = re.compile(r"[A-Za-z0-9_-]{3,40}\Z")
INSTALL_RE = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
LEASE_SECONDS = 900
MAX_BACKOFF = 300
DEFAULT_INTERVAL = 60
DEFAULT_CHECK_TIMES = "07:30, 13:00, 18:00"

SCHEMA = """
CREATE TABLE IF NOT EXISTS server_worker_jobs (
    command_id TEXT PRIMARY KEY,
    worker_install TEXT NOT NULL,
    role_nonce TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    lease_until REAL,
    next_attempt REAL,
    last_error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS server_worker_jobs_ready
    ON server_worker_jobs(worker_install, next_attempt, lease_until);
"""


class WorkerError(Exception):
    """Ошибка конфигурации или ответа без секретов и тел ответов."""


class TemporaryWorkerError(Exception):
    """Временный сбой исполнения: прежняя команда получает backoff и повтор."""


class CommandRejected(Exception):
    """Деловой отказ: ручное действие или неподдерживаемый headless-источник."""


class WorkerDatabase:
    """Database с секретами в памяти, а не в таблице settings."""

    def __init__(self, database, activation_key, firm_key):
        self._database = database
        self._activation_key = activation_key
        self._firm_key = firm_key

    @property
    def conn(self):
        return self._database.conn

    @property
    def path(self):
        return self._database.path

    def get_setting(self, key, default=None):
        if key == LIC.SETTING_KEY:
            return self._activation_key
        if key == "sync_key":
            return base64.b64encode(self._firm_key).decode("ascii")
        return self._database.get_setting(key, default)

    def set_setting(self, key, value):
        if key in (LIC.SETTING_KEY, "sync_key"):
            raise WorkerError("Worker не сохраняет activation key или firm key в SQLite.")
        self._database.set_setting(key, value)

    def close(self):
        self._database.conn.close()

    def __getattr__(self, name):
        return getattr(self._database, name)


def decode_firm_key(raw):
    """Принять ровно 32 байта raw либо строгий base64/base64url; whitespace снаружи допустим."""
    if not isinstance(raw, (bytes, bytearray)):
        raise WorkerError("Ключ фирмы должен быть байтовой строкой.")
    raw = bytes(raw)
    if len(raw) == 32:
        return raw
    try:
        text = raw.decode("ascii").strip()
    except UnicodeDecodeError:
        raise WorkerError("Файл ключа фирмы должен содержать 32 байта или base64.") from None
    if not text or len(text) > 128 or not re.fullmatch(r"[A-Za-z0-9+/_-]+={0,2}", text):
        raise WorkerError("Некорректный base64 ключа фирмы.")
    normalized = text.replace("-", "+").replace("_", "/")
    normalized += "=" * (-len(normalized) % 4)
    try:
        decoded = base64.b64decode(normalized, validate=True)
    except (ValueError, binascii.Error):
        raise WorkerError("Некорректный base64 ключа фирмы.") from None
    if len(decoded) != 32:
        raise WorkerError("После расшифровки base64 ключ фирмы должен занимать ровно 32 байта.")
    return decoded


def _read_secret(path, label, limit=4096):
    try:
        raw = Path(path).read_bytes()
    except OSError:
        raise WorkerError(f"Не удалось прочитать файл: {label}.") from None
    if not raw or len(raw) > limit:
        raise WorkerError(f"Некорректный размер файла: {label}.")
    return raw


def validate_server(server, allow_test_http=False):
    value = (server or "").strip().rstrip("/")
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError:
        raise WorkerError("Некорректный адрес админ-центра.") from None
    valid = (parsed.scheme == "https" or (allow_test_http and parsed.scheme == "http")) \
        and bool(parsed.hostname) and parsed.username is None and parsed.password is None \
        and parsed.path in ("", "/") and not parsed.query and not parsed.fragment
    if not valid:
        raise WorkerError("Для worker требуется HTTPS адрес админ-центра без параметров и учётных данных.")
    return value


def parse_times(value):
    """Тот же формат check_times, что service.parse_times, без зависимости worker от Qt."""
    out = []
    for item in (value or "").replace(";", ",").split(","):
        try:
            out.append(datetime.strptime(item.strip(), "%H:%M").strftime("%H:%M"))
        except ValueError:
            pass
    return out


class HeadlessExecutor:
    """Синхронный адаптер к mobile.run_command: реально использует monitor.check_case через bot.run_checks."""

    def __init__(self, db):
        self.db = db

    def run_check(self, ids, source="server-worker", checkpoint=None):
        from . import bot
        for cid in ids:
            case = self.db.case(cid)
            if case is None:
                continue
            court = self.db.court(case["court_id"]) if case["court_id"] else None
            platform = court["platform"] if court else ""
            url = (case["url"] or "").lower()
            if platform == "mos-gorsud" or "mos-gorsud.ru" in url:
                raise CommandRejected("Источник требует ручной проверки браузера на ПК; worker его не выполняет.")
        result = bot.run_checks(ids, workers=1, checkpoint=checkpoint)
        if result.get("waiting") or result.get("need_card"):
            raise CommandRejected("Требуется ручная проверка браузера; капча на worker не обходится.")
        return True


def _reject_browser_only_command(db, command):
    if command["kind"] != "add_case":
        return
    try:
        args = json.loads(command["args"] or "{}")
    except ValueError:
        return                         # mobile.run_command вернёт понятную ошибку аргументов
    url = (args.get("url") or "").lower()
    if "mos-gorsud.ru" in url or "kad.arbitr.ru" in url:
        raise CommandRejected("Добавление этого источника требует ручной проверки браузера на ПК.")


class ServerWorker:
    def __init__(self, home, server, install_id, node_id, activation_key, firm_key,
                 transport=None, executor=None, clock=time.time):
        self.home = Path(home).resolve()
        self.home.mkdir(parents=True, exist_ok=True)
        # batch.add_many и bot.run_checks открывают отдельные соединения через общий db_path().
        from .product_scope import home_env
        os.environ[home_env()] = str(self.home)
        self.transport = transport
        self.clock = clock
        self.install_id = (install_id or "").strip()
        self.node_id = (node_id or "").strip()
        if not INSTALL_RE.fullmatch(self.install_id) or not NODE_RE.fullmatch(self.node_id):
            raise WorkerError("Некорректный install_id или node_id worker.")
        if not LIC.valid_key_format(activation_key):
            raise WorkerError("Некорректный ключ активации worker.")
        self.activation_key = activation_key.strip()
        self.firm_key = decode_firm_key(firm_key) if not isinstance(firm_key, bytes) or len(firm_key) != 32 else firm_key
        if len(self.firm_key) != 32:
            raise WorkerError("Ключ фирмы должен занимать ровно 32 байта.")
        self.server = validate_server(server, allow_test_http=transport is not None)
        database = Database(self.home / "court_monitor.db")
        self.db = WorkerDatabase(database, self.activation_key, self.firm_key)
        for key, value in (
                (LIC.SETTING_ENABLED, "1"), (LIC.SETTING_SERVER, self.server),
                ("install_id", self.install_id), ("sync_node", self.node_id),
                ("sync_name", "server-worker"), ("sync_channel", "relay")):
            self.db.set_setting(key, value)
        sync.install(self.db.conn)
        sync._set_flag(self.db.conn, "on", 1)
        self.db.conn.executescript(SCHEMA)
        self.db.conn.commit()
        self.executor = executor if executor is not None else HeadlessExecutor(self.db)

    def close(self):
        self.db.close()

    def _refresh_license(self):
        row = self.db.conn.execute("SELECT blob FROM license_state WHERE id=1").fetchone()
        path = "/api/license" if row and row["blob"] else "/api/activate"
        body = {"key": self.activation_key, "install_id": self.install_id,
                "machine_info": "CourtMonitor server-worker"}
        response = relay_client._request(
            self.db, "POST", path, json_body=body, transport=self.transport, retries=0)
        if not isinstance(response.get("license"), str):
            raise relay_client.RelayError("Сервер не выдал подписанную лицензию.", code="invalid_response")
        ok, message = LIC._apply_response(self.db, response)
        if not ok:
            raise relay_client.RelayError("Подписанная лицензия не принята.", code="invalid_license")
        return message

    def _phone_primary_node(self, nodes_data, payload):
        """Детерминированно выбрать node живого phone-primary с совпадающей подписанной ролью."""
        candidates = []
        for node in nodes_data:
            if node.get("alive") is not True or node.get("install_id") != payload["primary"] \
                    or node.get("device") != "phone" or node.get("role_nonce") != payload["nonce"] \
                    or node.get("role_primary") != payload["primary"] \
                    or node.get("role_host") != payload["primary"] or not NODE_RE.fullmatch(node.get("node") or ""):
                continue
            candidates.append(node)
        if not candidates:
            return None
        return min(candidates, key=lambda item: item["node"])["node"]

    def _claim_command(self, primary_node, nonce, now):
        conn = self.db.conn
        conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        try:
            rows = conn.execute(
                "SELECT c.* FROM remote_commands c JOIN relay_command_dedup d ON d.command_id=c.gid "
                "WHERE d.author_node=? AND c.status IN ('new','running') ORDER BY c.id",
                (primary_node,)).fetchall()
            for command in rows:
                gid = command["gid"]
                job = conn.execute("SELECT * FROM server_worker_jobs WHERE command_id=?", (gid,)).fetchone()
                if job is not None:
                    if job["worker_install"] != self.install_id:
                        continue
                    if job["next_attempt"] is not None and job["next_attempt"] > now:
                        continue
                    if command["status"] == "running" and job["lease_until"] is not None \
                            and job["lease_until"] > now:
                        continue
                elif command["status"] == "running":
                    continue                 # нет собственного lease: не присваиваем чужое исполнение
                conn.execute(
                    "INSERT INTO server_worker_jobs(command_id,worker_install,role_nonce,attempts,lease_until,"
                    "next_attempt,last_error) VALUES (?,?,?,1,?,NULL,'') "
                    "ON CONFLICT(command_id) DO UPDATE SET worker_install=excluded.worker_install, "
                    "role_nonce=excluded.role_nonce, attempts=server_worker_jobs.attempts+1, "
                    "lease_until=excluded.lease_until, next_attempt=NULL, last_error=''",
                    (gid, self.install_id, nonce, now + LEASE_SECONDS))
                conn.execute("UPDATE remote_commands SET status='running',result='',done_at=NULL WHERE id=?",
                             (command["id"],))
                conn.commit()
                claimed = conn.execute("SELECT * FROM remote_commands WHERE id=?", (command["id"],)).fetchone()
                return dict(claimed)
            conn.commit()
            return None
        except BaseException:
            conn.rollback()
            raise

    def _safe_error(self, error):
        text = str(error) or error.__class__.__name__
        return text.replace(self.activation_key, "<секрет>")[:500]

    def _retry_command(self, command, error, now):
        conn = self.db.conn
        conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        try:
            job = conn.execute("SELECT attempts FROM server_worker_jobs WHERE command_id=?",
                               (command["gid"],)).fetchone()
            attempts = max(1, int(job[0])) if job else 1
            delay = min(MAX_BACKOFF, 2 ** min(attempts - 1, 8))
            conn.execute(
                "UPDATE server_worker_jobs SET lease_until=NULL,next_attempt=?,last_error=? WHERE command_id=?",
                (now + delay, self._safe_error(error), command["gid"]))
            conn.execute("UPDATE remote_commands SET status='new',result='',done_at=NULL WHERE id=?",
                         (command["id"],))
            conn.commit()
            return delay
        except BaseException:
            conn.rollback()
            raise

    def _finish_command(self, command, status, result):
        mobile.set_status(self.db, command["id"], status, result)
        self.db.conn.execute(
            "UPDATE server_worker_jobs SET lease_until=NULL,next_attempt=NULL,last_error=? WHERE command_id=?",
            (self._safe_error(result) if status == "error" else "", command["gid"]))
        self.db.conn.commit()

    def _execute_one(self, primary_node, nonce, now):
        command = self._claim_command(primary_node, nonce, now)
        if command is None:
            return None
        try:
            _reject_browser_only_command(self.db, command)
            status, result = mobile.run_command(self.db, command, svc=self.executor)
            if status == "new":
                raise TemporaryWorkerError("Исполнитель занят; команда останется в очереди.")
        except CommandRejected as error:
            self._finish_command(command, "error", str(error))
            return {"command_id": command["gid"], "status": "error", "attempt": 1}
        except Exception as error:  # noqa - сбой сети/процесса не должен терять команду или менять gid
            delay = self._retry_command(command, error, now)
            return {"command_id": command["gid"], "status": "retry", "delay": delay}
        self._finish_command(command, status, result)
        return {"command_id": command["gid"], "status": status}

    def _run_scheduled(self, now=None):
        """Один последний созревший слот; done_check_* сохраняются и синхронизируются до выхода."""
        now = now or msk_now()
        hm, today = now.strftime("%H:%M"), now.strftime("%Y-%m-%d")
        configured = self.db.get_setting("check_times", DEFAULT_CHECK_TIMES)
        times = parse_times(configured)
        pending = [value for value in times
                   if hm >= value and self.db.get_setting(f"done_check_{value}") != today]
        if not pending:
            return None
        latest = pending[-1]
        try:
            from . import archive_rules as AR
            ids = AR.scheduled_ids(self.db, bool(times) and times[0] in pending)
        except Exception:  # noqa - как в Service, правило не мешает обычной проверке
            ids = [case["id"] for case in self.db.cases() if case["monitored"]]
        if ids:
            self.executor.run_check(ids, source=f"server-worker по расписанию {latest}")
        for value in pending:
            self.db.set_setting(f"done_check_{value}", today)
        return latest

    def run_once(self, now=None):
        """Один полный цикл: license → sync → строгая роль → прежняя команда → export/publish."""
        try:
            self._refresh_license()
        except relay_client.RelayError as error:
            if error.code == "license_locked" or LIC.is_blocked(self.db):
                return {"status": "blocked", "executed": 0}
            return {"status": "unavailable", "error": error.code or "relay_error", "executed": 0}
        if LIC.is_blocked(self.db):
            return {"status": "blocked", "executed": 0}
        try:
            relay_sync.run_once(self.db, transport=self.transport, retries=0)
            nodes_data = relay_sync.nodes(self.db, transport=self.transport, retries=0)
        except relay_client.RelayError as error:
            return {"status": "blocked" if error.code == "license_locked" else "unavailable",
                    "error": error.code or "relay_error", "executed": 0}
        payload = ROLE.document(self.db)
        if not payload or payload.get("worker") != self.install_id:
            return {"status": "waiting", "reason": "worker_not_assigned", "executed": 0}
        primary_node = self._phone_primary_node(nodes_data, payload)
        if primary_node is None:
            return {"status": "waiting", "reason": "phone_primary_not_live", "executed": 0}

        command_result = self._execute_one(primary_node, payload["nonce"], self.clock())
        scheduled = self._run_scheduled(now)
        try:
            relay_sync.run_once(self.db, transport=self.transport, retries=0)
            mobile.publish(self.db, transport=self.transport, relay_retries=0)
        except relay_client.RelayError as error:
            return {"status": "blocked" if error.code == "license_locked" else "unavailable",
                    "error": error.code or "relay_error", "executed": 0,
                    "command": command_result, "scheduled": scheduled}
        return {"status": "ok", "executed": int(bool(command_result)),
                "command": command_result, "scheduled": scheduled, "primary_node": primary_node}


def build_parser():
    parser = argparse.ArgumentParser(description="CourtMonitor server-worker для назначенного phone-primary")
    parser.add_argument("--home", required=True, help="отдельная рабочая папка worker")
    parser.add_argument("--server", required=True, help="HTTPS адрес админ-центра")
    parser.add_argument("--install-id", required=True)
    parser.add_argument("--node-id", required=True)
    parser.add_argument("--activation-key-file", required=True)
    parser.add_argument("--firm-key-file", required=True)
    parser.add_argument("--once", action="store_true", help="один цикл без постоянного процесса")
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if not (args.interval >= 5 and args.interval <= 3600):
            raise WorkerError("Интервал worker должен быть от 5 до 3600 секунд.")
        activation = _read_secret(args.activation_key_file, "activation key").decode("utf-8").strip()
        firm_key = decode_firm_key(_read_secret(args.firm_key_file, "firm key"))
        worker = ServerWorker(args.home, args.server, args.install_id, args.node_id, activation, firm_key)
    except (WorkerError, UnicodeDecodeError) as error:
        print(str(error), file=sys.stderr)
        return 2
    try:
        while True:
            try:
                result = worker.run_once()
            except (WorkerError, sqlite3.Error, OSError) as error:
                result = {"status": "error", "error": worker._safe_error(error)}
            print(json.dumps(result, ensure_ascii=False), flush=True)
            if args.once:
                return 0 if result["status"] in ("ok", "waiting") else 1
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0
    finally:
        worker.close()


if __name__ == "__main__":
    raise SystemExit(main())
