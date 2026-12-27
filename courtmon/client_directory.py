"""Isolated local client-directory model contract; not wired into the application.

No production protection provider is supplied. Callers must provide a separately
reviewed OS-protected provider; never use the synthetic test provider for real data.
"""
from contextlib import contextmanager
from datetime import date
import json
import sqlite3
import uuid

FIELDS = (
    "last_name", "first_name", "middle_name", "birth_date", "birth_place",
    "passport_series", "passport_number", "passport_issuer", "passport_issue_date",
    "subdivision_code", "registered_address", "actual_address", "telephone", "email",
)

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS clients (
        id TEXT PRIMARY KEY NOT NULL,
        revision INTEGER NOT NULL CHECK (revision > 0),
        archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0,1)),
        protected_payload BLOB NOT NULL CHECK (length(protected_payload)>0)
    )""",
    """CREATE TABLE IF NOT EXISTS case_client_links (
        case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
        client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE RESTRICT,
        PRIMARY KEY (case_id,client_id)
    )""",
    """CREATE INDEX IF NOT EXISTS idx_case_client_links_client ON case_client_links(client_id)""",
)

class ClientError(ValueError):
    """Fixed, non-sensitive message for callers."""


@contextmanager
def _atomic(conn):
    name = "client_directory_" + uuid.uuid4().hex
    conn.execute("SAVEPOINT " + name)
    try:
        yield
        conn.execute("RELEASE " + name)
    except BaseException:
        conn.execute("ROLLBACK TO " + name)
        conn.execute("RELEASE " + name)
        raise


def _context(client_id, revision):
    return ("courtmonitor:local-client:v1:" + client_id + ":" + str(revision)).encode("ascii")


def _valid_id(client_id):
    try:
        return isinstance(client_id, str) and str(uuid.UUID(client_id)) == client_id
    except (ValueError, TypeError, AttributeError):
        return False


def _validate(fields):
    if not isinstance(fields, dict) or set(fields) - set(FIELDS):
        raise ClientError("Неподдерживаемые поля клиента.")
    cleaned = {}
    for key in FIELDS:
        value = fields.get(key, "")
        if not isinstance(value, str) or len(value) > 4096 or "\x00" in value:
            raise ClientError("Недопустимый формат поля клиента.")
        if any(0xD800 <= ord(char) <= 0xDFFF for char in value):
            raise ClientError("Недопустимый формат поля клиента.") from None
        cleaned[key] = value.strip()
    if not cleaned["last_name"] or not cleaned["first_name"]:
        raise ClientError("Укажите фамилию и имя.")
    for key in ("birth_date", "passport_issue_date"):
        value = cleaned[key]
        if value:
            try:
                if date.fromisoformat(value).isoformat() != value:
                    raise ValueError()
            except ValueError:
                raise ClientError("Укажите корректную дату.") from None
    return cleaned


class ClientDirectory:
    """Explicit local-only model. Protector must expose seal(data, context) and open(blob, context)."""

    def __init__(self, conn, protector):
        if not callable(getattr(protector, "seal", None)) or not callable(getattr(protector, "open", None)):
            raise ClientError("Локальная защита клиента недоступна.")
        self._conn = conn
        self._protector = protector

    def _check(self):
        if self._conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise ClientError("Связи базы не защищены.")

    def install(self):
        self._check()
        with _atomic(self._conn):
            for statement in _SCHEMA:
                self._conn.execute(statement)

    def _seal(self, client_id, revision, fields):
        payload = json.dumps(_validate(fields), ensure_ascii=False, sort_keys=True).encode("utf-8")
        try:
            sealed = self._protector.seal(payload, _context(client_id, revision))
            if not isinstance(sealed, bytes) or not sealed or sealed == payload:
                raise ValueError()
            return sealed
        except Exception:
            raise ClientError("Не удалось защитить карточку клиента.") from None

    def _row(self, client_id):
        if not _valid_id(client_id):
            raise ClientError("Неизвестная карточка клиента.")
        row = self._conn.execute(
            "SELECT revision,archived,protected_payload FROM clients WHERE id=?", (client_id,)
        ).fetchone()
        if row is None:
            raise ClientError("Неизвестная карточка клиента.")
        return row

    def create(self, fields):
        self._check()
        client_id = str(uuid.uuid4())
        sealed = self._seal(client_id, 1, fields)
        with _atomic(self._conn):
            self._conn.execute("INSERT INTO clients(id,revision,protected_payload) VALUES(?,1,?)",
                               (client_id, sealed))
        return client_id

    def inspect(self, client_id):
        """Explicit local request; no full fields in ordinary enumeration."""
        self._check()
        revision, archived, sealed = self._row(client_id)
        try:
            opened = self._protector.open(sealed, _context(client_id, revision))
            if not isinstance(opened, bytes):
                raise ValueError()
            fields = _validate(json.loads(opened.decode("utf-8")))
        except Exception:
            raise ClientError("Не удалось открыть карточку клиента.") from None
        return revision, bool(archived), fields

    def edit(self, client_id, expected_revision, fields):
        self._check()
        if not _valid_id(client_id) or type(expected_revision) is not int or expected_revision < 1:
            raise ClientError("Карточка клиента изменилась.")
        sealed = self._seal(client_id, expected_revision + 1, fields)
        with _atomic(self._conn):
            row = self._conn.execute(
                "UPDATE clients SET protected_payload=?,revision=revision+1 "
                "WHERE id=? AND revision=? AND archived=0",
                (sealed, client_id, expected_revision))
            if row.rowcount != 1:
                raise ClientError("Карточка клиента изменилась или архивирована.")
        return expected_revision + 1

    def link(self, case_id, client_id):
        self._check()
        with _atomic(self._conn):
            _, archived, _ = self._row(client_id)
            if archived:
                raise ClientError("Карточка клиента архивирована.")
            if type(case_id) is not int or case_id < 1 or self._conn.execute(
                "SELECT 1 FROM cases WHERE id=?", (case_id,)).fetchone() is None:
                raise ClientError("Неизвестное дело.")
            self._conn.execute(
                "INSERT INTO case_client_links(case_id,client_id) VALUES(?,?) ON CONFLICT DO NOTHING",
                (case_id, client_id))

    def unlink(self, case_id, client_id):
        self._check()
        if not _valid_id(client_id) or type(case_id) is not int:
            raise ClientError("Неизвестная связь.")
        with _atomic(self._conn):
            self._conn.execute("DELETE FROM case_client_links WHERE case_id=? AND client_id=?",
                               (case_id, client_id))

    def linked(self, case_id):
        self._check()
        if type(case_id) is not int:
            raise ClientError("Неизвестное дело.")
        return tuple(row[0] for row in self._conn.execute(
            "SELECT client_id FROM case_client_links WHERE case_id=? ORDER BY client_id", (case_id,)))

    def archive(self, client_id, expected_revision, archived=True):
        self._check()
        if type(archived) is not bool or type(expected_revision) is not int:
            raise ClientError("Недопустимое состояние карточки.")
        revision, _, fields = self.inspect(client_id)
        if revision != expected_revision:
            raise ClientError("Карточка клиента изменилась.")
        sealed = self._seal(client_id, revision + 1, fields)
        with _atomic(self._conn):
            row = self._conn.execute(
                "UPDATE clients SET archived=?,protected_payload=?,revision=revision+1 "
                "WHERE id=? AND revision=?", (int(archived), sealed, client_id, revision))
            if row.rowcount != 1:
                raise ClientError("Карточка клиента изменилась.")
        return revision + 1

    def delete_unlinked(self, client_id, expected_revision):
        """Caller is responsible for a separate affirmative confirmation."""
        self._check()
        if not _valid_id(client_id) or type(expected_revision) is not int:
            raise ClientError("Неизвестная карточка клиента.")
        with _atomic(self._conn):
            if self._conn.execute("SELECT 1 FROM case_client_links WHERE client_id=?", (client_id,)).fetchone():
                raise ClientError("Сначала отвяжите клиента от дел.")
            row = self._conn.execute("DELETE FROM clients WHERE id=? AND revision=?",
                                     (client_id, expected_revision))
            if row.rowcount != 1:
                raise ClientError("Карточка клиента изменилась.")

    def list_references(self, after="", limit=100):
        """Bounded UUID/revision/archived enumeration, no personal fields."""
        self._check()
        if type(after) is not str or (after and not _valid_id(after)) or type(limit) is not int or not 1 <= limit <= 200:
            raise ClientError("Недопустимый список клиентов.")
        return tuple(self._conn.execute(
            "SELECT id,revision,archived FROM clients WHERE id>? ORDER BY id LIMIT ?",
            (after, limit)))

    def cases_for(self, client_id):
        """Local links only, never party roles or personal values."""
        self._check()
        self._row(client_id)
        return tuple(row[0] for row in self._conn.execute(
            "SELECT case_id FROM case_client_links WHERE client_id=? ORDER BY case_id", (client_id,)))
