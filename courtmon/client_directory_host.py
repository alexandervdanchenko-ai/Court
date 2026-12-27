"""Isolated commercial host adapter for the future local client directory.

Not registered in main, migration, menu, or connectors. Future host must arrange
reviewed portable recovery and supply profile/selection guards and a view
invalidation callback. No real local data should be used in prototype tests.
"""
from contextlib import contextmanager
from .client_directory import ClientDirectory, ClientError
from .client_directory_ui_service import LocalClientService

_ERROR = "Локальный доступ к карточке клиента недоступен."
class _HostStale(ClientError):
    pass


_PARTY_SOURCES = frozenset(("вручную", "сайт суда (доверитель подтверждён)"))
_PARTY_LINK_SCHEMA = """
CREATE TABLE IF NOT EXISTS client_party_links (
    party_id INTEGER PRIMARY KEY REFERENCES case_parties(id) ON DELETE CASCADE,
    case_id INTEGER NOT NULL,
    client_id TEXT NOT NULL,
    party_role TEXT NOT NULL,
    party_created_at TEXT NOT NULL,
    party_updated_at TEXT NOT NULL,
    FOREIGN KEY(case_id,client_id) REFERENCES case_client_links(case_id,client_id) ON DELETE CASCADE
)
"""
_COLUMNS = {
    "clients": ("id", "revision", "archived", "protected_payload"),
    "case_client_links": ("case_id", "client_id"),
    "client_party_links": ("party_id", "case_id", "client_id", "party_role",
                           "party_created_at", "party_updated_at"),
}
_FK = {
    "case_client_links": {("cases", "case_id", "id", "CASCADE"),
                          ("clients", "client_id", "id", "RESTRICT")},
    "client_party_links": {("case_parties", "party_id", "id", "CASCADE"),
                           ("case_client_links", "case_id", "case_id", "CASCADE"),
                           ("case_client_links", "client_id", "client_id", "CASCADE")},
}


class CommercialClientAdmission:
    """Actual existing commercial admission seam, used only after host acceptance.

    profile_current must attest this exact open GUI-owned Database and profile.
    No token or profile contents are copied by this adapter.
    """
    def __init__(self, db, profile_current):
        if not callable(profile_current):
            raise ClientError(_ERROR)
        self.db = db
        self._profile_current = profile_current

    def allowed(self):
        try:
            from . import license as LIC, maintenance
            return (self._profile_current(self.db) is True and LIC.COMMERCIAL_BUILD is True
                    and bool(self.db.get_setting("install_id", ""))
                    and LIC.ui_allowed(self.db) and LIC.background_allowed(self.db)
                    and not maintenance.pending(self.db))
        except Exception:
            return False

    @contextmanager
    def operation(self):
        if not self.allowed():
            raise ClientError(_ERROR)
        from . import license as LIC
        with LIC.paid_operation(self.db):
            yield


class ClientHost:
    """Future GUI-owned lifetime, one explicit case context or global directory.

    Use same open Database connection, never choose a path, create a second
    profile, or use the application's general data export/MCP routes.
    """
    def __init__(self, db, protector, admission, *, case_id=None, party_id=None,
                 selection_current, invalidate_view, close_preview):
        if (not callable(selection_current) or not callable(invalidate_view)
                or not callable(close_preview) or
                (case_id is not None and (type(case_id) is not int or case_id < 1))
                or (party_id is not None and
                    (case_id is None or type(party_id) is not int or party_id < 1))):
            raise ClientError(_ERROR)
        self.db = db
        self.conn = db.conn
        self.model = ClientDirectory(self.conn, protector)
        self.admission = admission
        self.case_id, self.party_id = case_id, party_id
        self._selection_current = selection_current
        self._invalidate_view = invalidate_view
        self._close_preview = close_preview
        self._snapshot = None
        self._linked_snapshot = None
        self._observation = None
        self._active = False
        self._invalidated = False
        self.service = HostClientService(self)

    def _allowed(self):
        try:
            return (not self._invalidated and self.admission.allowed() is True
                    and self._selection_current(self.case_id, self.party_id) is True)
        except Exception:
            return False

    def _case_row(self, case_id):
        row = self.conn.execute(
            "SELECT id,created_at,uid,number,court_id,url FROM cases WHERE id=?",
            (case_id,)).fetchone()
        if row is None:
            raise ClientError(_ERROR)
        return tuple(row)

    def _party_row(self):
        if self.party_id is None:
            return None
        row = self.conn.execute(
            "SELECT id,case_id,role,is_client,source,created_at,updated_at "
            "FROM case_parties WHERE id=? AND case_id=?",
            (self.party_id, self.case_id)).fetchone()
        if (row is None or row[3] != 1 or row[4] not in _PARTY_SOURCES
                or not isinstance(row[2], str) or not row[2].strip()):
            raise ClientError("Сначала явно подтвердите доверителя в выбранном деле.")
        return tuple(row)

    def _context(self):
        if self.case_id is None:
            return (None, None)
        return (self._case_row(self.case_id), self._party_row())

    def _client_state(self, cid):
        row = self.conn.execute("SELECT revision,archived FROM clients WHERE id=?", (cid,)).fetchone()
        if row is None:
            raise ClientError(_ERROR)
        links = tuple(r[0] for r in self.conn.execute(
            "SELECT case_id FROM case_client_links WHERE client_id=? ORDER BY case_id", (cid,)))
        roles = tuple(tuple(r) for r in self.conn.execute(
            "SELECT l.party_id,l.case_id,l.party_role,l.party_created_at,l.party_updated_at,"
            "p.case_id,p.role,p.is_client,p.source,p.created_at,p.updated_at "
            "FROM client_party_links l JOIN case_parties p ON p.id=l.party_id "
            "WHERE l.client_id=? ORDER BY l.party_id", (cid,)))
        return (cid, row[0], row[1], links, roles)

    def _case_link_state(self):
        if self.case_id is None:
            return ()
        return tuple(tuple(r) for r in self.conn.execute(
            "SELECT c.id,c.revision,c.archived FROM clients c JOIN case_client_links l "
            "ON c.id=l.client_id WHERE l.case_id=? ORDER BY c.id", (self.case_id,)))

    def _refresh_link_state(self):
        self._linked_snapshot = self._case_link_state()

    def _check_stamps(self):
        try:
            if self._context() != self._snapshot or self._case_link_state() != self._linked_snapshot:
                raise _HostStale(_ERROR)
            if self._observation is not None and self._client_state(self._observation[0]) != self._observation:
                raise _HostStale(_ERROR)
        except Exception:
            raise _HostStale(_ERROR) from None

    @contextmanager
    def _operation(self, *, write=False, initializing=False):
        if ((not initializing and not self._active) or self.conn.in_transaction
                or not self._allowed()):
            self.invalidate()
            raise ClientError(_ERROR)
        try:
            with self.admission.operation():
                if self.conn.in_transaction:
                    raise ClientError(_ERROR)
                self.conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                try:
                    if not self._allowed():
                        raise ClientError(_ERROR)
                    if not initializing:
                        self._check_stamps()
                    yield
                    if not self._allowed():
                        raise ClientError(_ERROR)
                    self.conn.commit()
                except BaseException:
                    self.conn.rollback()
                    raise
            if not write and not self._allowed():
                raise ClientError(_ERROR)
        except _HostStale:
            self.invalidate()
            raise ClientError(_ERROR) from None
        except ClientError:
            if not self._allowed() or initializing:
                self.invalidate()
            raise
        except Exception:
            self.invalidate()
            raise ClientError(_ERROR) from None

    def start(self):
        """Additive migration only, called by future reviewed host, never startup."""
        if self._active or self._invalidated:
            raise ClientError(_ERROR)
        with self._operation(write=True, initializing=True):
            self._snapshot = self._context()
            self.model.install()
            self.conn.execute(_PARTY_LINK_SCHEMA)
            for table, expected in _COLUMNS.items():
                actual = tuple(r[1] for r in self.conn.execute("PRAGMA table_info(" + table + ")"))
                if actual != expected:
                    raise ClientError(_ERROR)
            for table, expected in _FK.items():
                actual = {(r[2], r[3], r[4], r[6]) for r in self.conn.execute(
                    "PRAGMA foreign_key_list(" + table + ")")}
                if actual != expected:
                    raise ClientError(_ERROR)
            self._refresh_link_state()
            self._active = True
        return self.service

    def invalidate(self):
        if self._invalidated:
            return
        self._invalidated = True
        self._active = False
        self._observation = None
        self._snapshot = None
        self._linked_snapshot = None
        try:
            self._close_preview()
        except Exception:
            pass
        try:
            self._invalidate_view()
        except Exception:
            pass  # lifetime remains revoked; future host must hide on callback failure

    def recheck(self):
        """Invoke synchronously from host admission/selection/case/link updates."""
        try:
            with self._operation():
                pass
            return True
        except Exception:
            self.invalidate()
            return False

    def _observe(self, cid):
        self._observation = self._client_state(cid)

    def _selected(self, cid, revision=None):
        if self._observation is None or self._observation[0] != cid or (
                revision is not None and self._observation[1] != revision):
            raise ClientError("Выберите конкретную карточку клиента.")

    def _label(self, case_id):
        row = self._case_row(case_id)
        return "Дело " + (row[3] or row[2] or str(row[0]))

    def _same_case(self, case_id):
        if self.case_id is None or type(case_id) is not int or case_id != self.case_id:
            raise ClientError("Выберите конкретное дело.")

    def _bind(self, cid):
        party = self._party_row()
        if party is None:
            raise ClientError("Выберите конкретную подтверждённую роль доверителя.")
        if party is not None:
            old = self.conn.execute(
                "SELECT client_id,case_id FROM client_party_links WHERE party_id=?", (party[0],)).fetchone()
            if old is not None and tuple(old) != (cid, self.case_id):
                raise ClientError("Сначала явно снимите прежнюю связь участника.")
        self.model.link(self.case_id, cid)
        if party is not None:
            self.conn.execute(
                "INSERT INTO client_party_links(party_id,case_id,client_id,party_role,party_created_at,party_updated_at) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(party_id) DO UPDATE SET "
                "party_role=excluded.party_role,party_created_at=excluded.party_created_at,"
                "party_updated_at=excluded.party_updated_at",
                (party[0], self.case_id, cid, party[2], party[5] or "", party[6] or ""))
        self._observe(cid)
        self._refresh_link_state()

    def _unbind(self, cid):
        mapped = tuple(r[0] for r in self.conn.execute(
            "SELECT party_id FROM client_party_links WHERE case_id=? AND client_id=?",
            (self.case_id, cid)))
        if any(pid != self.party_id for pid in mapped) or (self.party_id is not None and not mapped):
            raise ClientError("Сначала снимите другие подтверждённые связи участника.")
        self.model.unlink(self.case_id, cid)
        self._observe(cid)
        self._refresh_link_state()

    def _check_party_binding(self, cid):
        party = self._party_row()
        if party is None:
            raise ClientError("Выберите конкретную подтверждённую роль доверителя.")
        row = self.conn.execute(
            "SELECT client_id,case_id,party_role,party_created_at,party_updated_at "
            "FROM client_party_links WHERE party_id=?", (party[0],)).fetchone()
        if row is None or tuple(row) != (cid, self.case_id, party[2], party[5] or "", party[6] or ""):
            raise ClientError("Подтвердите выбранную роль и клиента заново.")


class HostClientService:
    """Duck-types the standalone Qt service; all operations enter admission."""
    def __init__(self, host):
        self.host = host
        self._local = LocalClientService(host.model, host._allowed, host._label)

    def check_access(self):
        """Corrected Qt lifecycle hook; metadata-only and admission-bound."""
        with self.host._operation():
            self._local.check_access()

    def search(self, query=""):
        with self.host._operation():
            return self._local.search(query)

    def case_clients(self, case_id):
        """Direct stable linked UUIDs; no directory search or payload decrypt."""
        with self.host._operation():
            self.host._same_case(case_id)
            return self.host.model.linked(case_id)

    def linked_search(self, case_id, query=""):
        """Resolve names only among the admitted, exact case links."""
        with self.host._operation():
            self.host._same_case(case_id)
            return self._local.linked_search(case_id, query)

    def reference(self, cid):
        """Refresh one already observed or explicitly linked card, never scan."""
        with self.host._operation():
            observed = self.host._observation
            if not (observed is not None and observed[0] == cid):
                if self.host.case_id is None or cid not in self.host.model.linked(self.host.case_id):
                    raise ClientError(_ERROR)
            return self._local.reference(cid)

    def read(self, cid):
        if self.host._observation is not None and self.host._observation[0] != cid:
            self.host._close_preview()
        with self.host._operation():
            result = self._local.read(cid)
            self.host._observe(cid)
            return result

    def save(self, cid, revision, fields):
        self.host._close_preview()
        with self.host._operation(write=True):
            if cid is not None:
                self.host._selected(cid, revision)
            result = self._local.save(cid, revision, fields)
            self.host._observe(result)
            self.host._refresh_link_state()
            return result

    def role_has_binding(self):
        """Existing mapping occupies the role even if it needs reconfirmation."""
        with self.host._operation():
            party = self.host._party_row()
            return bool(party is not None and self.host.conn.execute(
                "SELECT 1 FROM client_party_links WHERE party_id=?", (party[0],)).fetchone())

    def bound_client(self):
        """Resolve exactly one already-confirmed role link without matching names."""
        with self.host._operation():
            party = self.host._party_row()
            if party is None:
                return None
            row = self.host.conn.execute(
                "SELECT client_id FROM client_party_links WHERE party_id=?", (party[0],)).fetchone()
            if row is None:
                return None
            try:
                self.host._check_party_binding(row[0])
            except ClientError:
                return None
            return row[0]

    def create_and_link(self, fields):
        """Explicit new case-scoped card; creation and role binding are one transaction."""
        self.host._close_preview()
        with self.host._operation(write=True):
            party = self.host._party_row()
            if party is None or self.host.conn.execute(
                    "SELECT 1 FROM client_party_links WHERE party_id=?", (party[0],)).fetchone():
                raise ClientError(_ERROR)
            result = self._local.save(None, None, fields)
            self.host._bind(result)
            return result

    def links(self, cid):
        with self.host._operation():
            self.host._selected(cid)
            return self._local.links(cid)

    def _monitored_case_targets(self, cid, revision):
        # Caller holds an admitted host operation. Calendar route consumes
        # this exact six-field case identity; no party/client data is copied.
        self.host._selected(cid, revision)
        rows = self.host.conn.execute(
            "SELECT c.id,c.created_at,c.court_id,c.number,c.uid,c.url,COALESCE(co.name,'') "
            "FROM case_client_links l JOIN cases c ON c.id=l.case_id "
            "LEFT JOIN courts co ON co.id=c.court_id "
            "WHERE l.client_id=? AND c.monitored=1 ORDER BY c.id", (cid,)).fetchall()
        targets = []
        for raw in rows:
            row = tuple(raw)
            if type(row[0]) is not int or row[0] < 1 or not row[1]:
                continue
            number = str(row[3] or row[4] or row[0])[:160]
            court = str(row[6] or "")[:160]
            label = number + (" · " + court if court else "") + f" · № {row[0]}"
            targets.append((row[0], row[:6], label))
        return tuple(targets)

    def case_targets(self, cid, revision):
        with self.host._operation():
            return self._monitored_case_targets(cid, revision)

    def confirm_case_target(self, cid, revision, case_id, identity):
        with self.host._operation():
            if type(case_id) is not int or not isinstance(identity, tuple):
                raise ClientError(_ERROR)
            for target in self._monitored_case_targets(cid, revision):
                if target[0] == case_id and target[1] == identity:
                    return target[0], target[1]
            raise ClientError(_ERROR)

    def label(self, case_id):
        with self.host._operation():
            links = self.host._observation[3] if self.host._observation else ()
            if type(case_id) is not int or (case_id != self.host.case_id and case_id not in links):
                raise ClientError(_ERROR)
            return self._local.label(case_id)

    def link(self, case_id, cid):
        self.host._close_preview()
        with self.host._operation(write=True):
            self.host._same_case(case_id)
            self.host._selected(cid)
            self.host._bind(cid)

    def unlink(self, case_id, cid):
        self.host._close_preview()
        with self.host._operation(write=True):
            self.host._same_case(case_id)
            self.host._selected(cid)
            self.host._unbind(cid)

    def preview(self, cid, revision, case_id, selected):
        with self.host._operation():
            self.host._same_case(case_id)
            if self.host._observation is None or (cid, revision) != self.host._observation[:2]:
                raise ClientError(_ERROR)
            self.host._check_party_binding(cid)
            return self._local.preview(cid, revision, case_id, selected)
