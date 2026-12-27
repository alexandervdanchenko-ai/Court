"""Protect client directory records during explicit ordinary DB restore.

Same Windows profile DPAPI only. Cross-PC recovery is not inferred from this.
No plaintext copy, logging, external destination, or automatic record merging.
"""
from .client_directory import ClientDirectory
from .client_directory_dpapi import WindowsClientProtector

_TABLES = frozenset(("clients", "case_client_links", "client_party_links"))
_COLUMNS = {
    "clients": ("id","revision","archived","protected_payload"),
    "case_client_links": ("case_id","client_id"),
    "client_party_links": ("party_id","case_id","client_id","party_role","party_created_at","party_updated_at"),
}
_FK = {
    "case_client_links": {("cases","case_id","id","CASCADE"),("clients","client_id","id","RESTRICT")},
    "client_party_links": {("case_parties","party_id","id","CASCADE"),("case_client_links","case_id","case_id","CASCADE"),("case_client_links","client_id","client_id","CASCADE")},
}
_ERROR = "Копия не подтверждена для защищённых карточек клиентов; текущая база сохранена."
_OLDER = "Копия не содержит текущие версии всех карточек клиентов; текущая база сохранена."


def _present(conn):
    actual = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('clients','case_client_links','client_party_links')")}
    if actual and actual != _TABLES:
        raise ValueError(_ERROR)
    for table in actual:
        if tuple(r[1] for r in conn.execute("PRAGMA table_info(" + table + ")")) != _COLUMNS[table]:
            raise ValueError(_ERROR)
        if table in _FK and {(r[2],r[3],r[4],r[6]) for r in conn.execute("PRAGMA foreign_key_list(" + table + ")")} != _FK[table]:
            raise ValueError(_ERROR)
    return bool(actual)


def validate_client_restore(staged, current):
    """Call before replacing the live DB; old/mismatched protected data is denied."""
    try:
        live_has, staged_has = _present(current), _present(staged)
        if live_has:
            for cid, revision, sealed in current.execute(
                    "SELECT id,revision,protected_payload FROM clients"):
                if not staged_has:
                    raise ValueError(_OLDER)
                row = staged.execute(
                    "SELECT revision,protected_payload FROM clients WHERE id=?", (cid,)).fetchone()
                if not row or row[0] < revision or (row[0] == revision and row[1] != sealed):
                    raise ValueError(_OLDER)
            if staged_has:
                for row in current.execute("SELECT case_id,client_id FROM case_client_links"):
                    if not staged.execute("SELECT 1 FROM case_client_links WHERE case_id=? AND client_id=?", tuple(row)).fetchone():
                        raise ValueError(_OLDER)
                for row in current.execute("SELECT party_id,case_id,client_id,party_role,party_created_at,party_updated_at FROM client_party_links"):
                    other=staged.execute("SELECT party_id,case_id,client_id,party_role,party_created_at,party_updated_at FROM client_party_links WHERE party_id=?",(row[0],)).fetchone()
                    if other is None or tuple(other)!=tuple(row):
                        raise ValueError(_OLDER)
        if not staged_has:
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
