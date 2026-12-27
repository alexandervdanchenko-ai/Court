"""Local-only client-directory facade for the isolated native UI.

The caller supplies an explicit admission decision. No export/network/portal/AI
operation is present; do not register this facade with any connector.
"""
from .client_directory import ClientError, FIELDS


class LocalClientService:
    def __init__(self, directory, admit, case_label):
        if not callable(admit) or not callable(case_label):
            raise ClientError("Локальный доступ недоступен.")
        self._directory = directory
        self._admit = admit
        self._case_label = case_label

    def _allowed(self):
        try:
            ok = self._admit() is True
        except Exception:
            ok = False
        if not ok:
            raise ClientError("Локальный доступ недоступен.")

    def check_access(self):
        """Explicit local admission check for UI lifecycle boundaries."""
        self._allowed()

    def search(self, query=""):
        self._allowed()
        self._query(query)
        names, after, incomplete = [], "", False
        q = query.strip().casefold()
        for _ in range(10):
            refs = self._directory.list_references(after, 100)
            for cid, _rev, _archived in refs:
                try:
                    record = self._reference(cid)
                except ClientError:
                    incomplete = True
                    continue
                if not q or q in record[1].casefold():
                    names.append(record)
            if len(refs) < 100:
                return names, incomplete
            after = refs[-1][0]
        return names, incomplete or bool(self._directory.list_references(after, 1))

    def _reference(self, cid):
        revision, archived, fields = self._directory.inspect(cid)
        name = " ".join(fields[k] for k in ("last_name", "first_name", "middle_name") if fields[k])
        return cid, name, revision, archived

    def reference(self, cid):
        """Explicit UUID only; never scans the general directory."""
        self._allowed()
        return self._reference(cid)

    def linked_search(self, case_id, query=""):
        """Resolve only the chosen case's linked UUIDs; no global search cap."""
        self._allowed()
        self._query(query)
        self.label(case_id)
        names, incomplete = [], False
        q = query.strip().casefold()
        for cid in self._directory.linked(case_id):
            try:
                record = self._reference(cid)
            except ClientError:
                incomplete = True
                continue
            if not q or q in record[1].casefold():
                names.append(record)
        return names, incomplete

    @staticmethod
    def _query(query):
        if not isinstance(query, str) or len(query) > 160:
            raise ClientError("Уточните имя клиента.")

    def read(self, cid):
        self._allowed()
        return self._directory.inspect(cid)

    def save(self, cid, revision, fields):
        self._allowed()
        if cid is None:
            return self._directory.create(fields)
        self._directory.edit(cid, revision, fields)
        return cid

    def links(self, cid):
        self._allowed()
        return self._directory.cases_for(cid)

    def label(self, case_id):
        self._allowed()
        value = self._case_label(case_id)
        if not isinstance(value, str) or not value.strip() or len(value) > 300:
            raise ClientError("Неизвестное дело.")
        return value

    def link(self, case_id, cid):
        self._allowed()
        self._directory.link(case_id, cid)

    def unlink(self, case_id, cid):
        self._allowed()
        self._directory.unlink(case_id, cid)

    def preview(self, cid, revision, case_id, selected):
        self._allowed()
        if type(case_id) is not int or cid not in self._directory.linked(case_id):
            raise ClientError("Выберите клиента, связанного с данным делом.")
        if not isinstance(selected, (tuple, list)) or any(key not in FIELDS for key in selected):
            raise ClientError("Недопустимые поля черновика.")
        if len(set(selected)) != len(selected):
            raise ClientError("Повторяющиеся поля черновика.")
        actual, archived, fields = self._directory.inspect(cid)
        if actual != revision or archived:
            raise ClientError("Карточка изменилась. Откройте предпросмотр заново.")
        return tuple((key, fields[key]) for key in selected)
