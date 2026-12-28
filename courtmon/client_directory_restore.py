"""Protect client directory records during explicit ordinary DB restore.

Same Windows profile DPAPI only. Cross-PC recovery is not inferred from this.
No plaintext copy, logging, external destination, or automatic record merging.
"""
import sqlite3
from contextlib import closing
from itertools import zip_longest

from .client_directory import ClientDirectory, _SCHEMA
from .client_directory_host import _PARTY_LINK_SCHEMA, _PARTY_SOURCES
from .client_directory_dpapi import WindowsClientProtector

_TABLES = frozenset(("clients", "case_client_links", "client_party_links"))
_ERROR = "Копия не подтверждена для защищённых карточек клиентов; текущая база сохранена."
_OLDER = "Карточки клиентов или их связи в копии отличаются. Текущая база сохранена."


def _definitions(conn):
    return {name: sql for name, sql in conn.execute(
        "SELECT name,sql FROM main.sqlite_master WHERE type IN ('table','view') "
        "AND name COLLATE NOCASE IN ('clients','case_client_links','client_party_links')")}


def _rows(conn, present, query):
    if present:
        for row in conn.execute(query):
            yield tuple(row)


def _target(conn, query, key):
    rows = conn.execute(query, (key,)).fetchmany(2)
    if len(rows) != 1 or type(key) is not int or key < 1:
        raise ValueError(_OLDER)
    return tuple(rows[0])


def _bindings(conn, present):
    # R3 navigation identity. Status and other case details may be restored.
    for case_id, cid in _rows(conn, present,
                              "SELECT * FROM case_client_links ORDER BY case_id,client_id"):
        case = _target(conn, "SELECT id,created_at,court_id,number,uid,url FROM cases WHERE id=?", case_id)
        if case[0] != case_id or not isinstance(case[1], str) or not case[1].strip():
            raise ValueError(_OLDER)
        yield "case", case, cid

    # Picker epochs are optional and are not backfilled for existing roles.
    epoch_table = conn.execute(
        "SELECT type FROM sqlite_master WHERE name='client_picker_role_epoch' COLLATE NOCASE"
    ).fetchone()
    for link in _rows(conn, present, "SELECT * FROM client_party_links ORDER BY party_id"):
        pid, case_id, cid, role, created, updated = link
        party = _target(conn, "SELECT id,case_id,role,is_client,source,created_at,updated_at,"
                              "last_name,first_name,middle_name,org_name,kind "
                              "FROM case_parties WHERE id=?", pid)
        if (party[:4] != (pid, case_id, role, 1) or party[4] not in _PARTY_SOURCES
                or not isinstance(role, str) or not role.strip()
                or (party[5] or "", party[6] or "") != (created, updated)):
            raise ValueError(_OLDER)
        epoch = None
        if epoch_table:
            if epoch_table[0] != "table":
                raise ValueError(_ERROR)
            rows = conn.execute("SELECT rev FROM client_picker_role_epoch WHERE party_id=?", (pid,)).fetchmany(2)
            if rows:
                epoch = rows[0][0]
                if len(rows) != 1 or not isinstance(epoch, bytes) or len(epoch) != 16:
                    raise ValueError(_ERROR)
        yield "party", link, party, epoch


def validate_client_restore(staged, current):
    """Call before replacing the live DB; old/mismatched protected data is denied."""
    try:
        # Let this SQLite version canonicalize the exact installer DDL, including
        # composite keys and CHECK clauses. Never run migrations on either input.
        with closing(sqlite3.connect(":memory:")) as reference:
            for statement in (*_SCHEMA, _PARTY_LINK_SCHEMA):
                reference.execute(statement)
            expected = _definitions(reference)
        live, snapshot = _definitions(current), _definitions(staged)
        if set(expected) != _TABLES or (live and live != expected) or (snapshot and snapshot != expected):
            raise ValueError(_ERROR)

        # Absence means zero rows. No tombstones exist to distinguish a deleted
        # UUID or removed link from an intentional historical recovery.
        query = "SELECT id,revision,archived,protected_payload FROM clients ORDER BY id"
        for before, after in zip_longest(_rows(current, live, query), _rows(staged, snapshot, query)):
            if before is None or after is None or before[0] != after[0]:
                raise ValueError(_OLDER)
            if after[1] < before[1] or (after[1] == before[1] and after[2:] != before[2:]):
                raise ValueError(_OLDER)
        for before, after in zip_longest(_bindings(current, live), _bindings(staged, snapshot)):
            if before != after:
                raise ValueError(_OLDER)
        if not snapshot:
            return
        if staged.in_transaction:
            raise ValueError(_ERROR)
        staged.execute("PRAGMA foreign_keys=ON")
        if staged.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise ValueError(_ERROR)
        for table in ("case_client_links","client_party_links"):
            if staged.execute("PRAGMA foreign_key_check(" + table + ")").fetchone():
                raise ValueError(_ERROR)
        if staged.execute("SELECT 1 FROM client_party_links l JOIN case_parties p ON p.id=l.party_id "
                          "WHERE l.case_id<>p.case_id LIMIT 1").fetchone():
            raise ValueError(_ERROR)
        if staged.execute("SELECT 1 FROM clients LIMIT 1").fetchone() is None:
            return
        model = ClientDirectory(staged, WindowsClientProtector())
        for (cid,) in staged.execute("SELECT id FROM clients ORDER BY id"):
            model.inspect(cid)  # verify current-user DPAPI + exact model; retain no output.
    except ValueError as exc:
        if type(exc) is ValueError and str(exc) == _OLDER:
            raise ValueError(_OLDER) from None
        raise ValueError(_ERROR) from None
    except Exception:
        raise ValueError(_ERROR) from None
