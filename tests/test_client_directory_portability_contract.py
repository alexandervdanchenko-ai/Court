"""TEST-ONLY portability boundary; not an archive reader, crypto or runtime feature.

All values are synthetic. Bytes are assumed already authenticated by a future
approved provider. This test double must never be exposed as an import command.
"""
import json
import sqlite3
import unittest
import uuid

from courtmon.client_directory import ClientDirectory, ClientError, _atomic, _valid_id, _validate
from test_client_directory import FakeProtector

# Proposed synthetic exercise bounds, not a released format/limit.
MAX_BYTES = 2 * 1024 * 1024
MAX_CARDS = 100
MAX_LINKS = 1000
ERROR = "Synthetic recovery rejected"


def unique_pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(ERROR)
        result[key] = value
    return result


def stage(payload, directory, resolver):
    """Test-only post-authentication contract. No filesystem, provider or UI."""
    try:
        if type(payload) is not bytes or not 1 <= len(payload) <= MAX_BYTES:
            raise ValueError(ERROR)
        obj = json.loads(payload.decode("utf-8"), object_pairs_hook=unique_pairs)
        if type(obj) is not dict or set(obj) != {"format", "cards", "links"}:
            raise ValueError(ERROR)
        if obj["format"] != "synthetic-client-recovery-v1":
            raise ValueError(ERROR)
        cards, links = obj["cards"], obj["links"]
        if type(cards) is not list or type(links) is not list:
            raise ValueError(ERROR)
        if not 1 <= len(cards) <= MAX_CARDS or len(links) > MAX_LINKS:
            raise ValueError(ERROR)
        seen = set()
        prepared = []
        directory._check()
        for card in cards:
            if type(card) is not dict or set(card) != {"uuid", "revision", "archived", "fields"}:
                raise ValueError(ERROR)
            uid, rev = card["uuid"], card["revision"]
            if not _valid_id(uid) or uid in seen or type(rev) is not int or not 1 <= rev < 2**63:
                raise ValueError(ERROR)
            if type(card["archived"]) is not bool:
                raise ValueError(ERROR)
            seen.add(uid)
            if directory._conn.execute("SELECT 1 FROM clients WHERE id=?", (uid,)).fetchone():
                raise ValueError(ERROR)  # all existing UUIDs require a separate explicit decision
            prepared.append((uid, rev, card["archived"], _validate(card["fields"])))
        mapped = {}
        local_seen = set()
        pairs = set()
        for link in links:
            if type(link) is not dict or set(link) != {"uuid", "stable_case"}:
                raise ValueError(ERROR)
            uid, key = link["uuid"], link["stable_case"]
            if not _valid_id(uid) or uid not in seen or type(key) is not str:
                raise ValueError(ERROR)
            if not key or len(key) > 256 or any(ord(c) < 32 for c in key):
                raise ValueError(ERROR)
            if (uid, key) in pairs:
                raise ValueError(ERROR)
            pairs.add((uid, key))
            if key not in mapped:
                matches = tuple(resolver(key))  # synthetic resolver, never number/name matching
                if len(matches) != 1 or type(matches[0]) is not int or matches[0] < 1:
                    raise ValueError(ERROR)
                if matches[0] in local_seen:
                    raise ValueError(ERROR)
                if not directory._conn.execute("SELECT 1 FROM cases WHERE id=?", matches).fetchone():
                    raise ValueError(ERROR)
                mapped[key] = matches[0]
                local_seen.add(matches[0])
        return prepared, [(mapped[key], uid) for uid, key in sorted(pairs)]
    except Exception:
        raise ValueError(ERROR) from None


def commit_synthetic(payload, directory, resolver, confirmed):
    """All-or-nothing target fixture. Revalidation occurs inside savepoint."""
    if confirmed is not True:
        raise ValueError(ERROR)
    conn = directory._conn
    try:
        with _atomic(conn):
            cards, links = stage(payload, directory, resolver)
            sealed = [(uid, rev, int(archived), directory._seal(uid, rev, fields))
                      for uid, rev, archived, fields in cards]
            conn.executemany("INSERT INTO clients(id,revision,archived,protected_payload) VALUES(?,?,?,?)", sealed)
            conn.executemany("INSERT INTO case_client_links(case_id,client_id) VALUES(?,?)", links)
            for uid, rev, archived, fields in cards:
                if directory.inspect(uid) != (rev, archived, fields):
                    raise ValueError(ERROR)
            for case_id, uid in links:
                if uid not in directory.linked(case_id):
                    raise ValueError(ERROR)
    except Exception:
        raise ValueError(ERROR) from None
    return len(cards), len(links)


class RecoveryBoundary(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY, stable_key TEXT)")
        self.conn.executemany("INSERT INTO cases VALUES(?,?)", [(90,"fixture:case:a"),(92,"fixture:case:b")])
        self.store = ClientDirectory(self.conn, FakeProtector())
        self.store.install()
        self.a, self.b = str(uuid.uuid4()), str(uuid.uuid4())
        self.fields = {"first_name":"SYNTHETIC", "last_name":"FIXTURE"}
        self.obj = {
            "format":"synthetic-client-recovery-v1",
            "cards":[{"uuid":self.a,"revision":7,"archived":True,"fields":self.fields},
                     {"uuid":self.b,"revision":2,"archived":False,"fields":self.fields}],
            "links":[{"uuid":self.a,"stable_case":"fixture:case:a"},
                     {"uuid":self.b,"stable_case":"fixture:case:b"},
                     {"uuid":self.a,"stable_case":"fixture:case:b"}]}
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def resolve(self, key):
        return [r[0] for r in self.conn.execute("SELECT id FROM cases WHERE stable_key=?", (key,))]

    def payload(self):
        return json.dumps(self.obj).encode("utf-8")

    def snapshot(self):
        return (list(self.conn.execute("SELECT * FROM clients ORDER BY id")),
                list(self.conn.execute("SELECT * FROM case_client_links ORDER BY case_id,client_id")))

    def rejected(self, payload=None, resolver=None, confirmed=True):
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, ERROR):
            commit_synthetic(self.payload() if payload is None else payload, self.store, resolver or self.resolve, confirmed)
        self.assertEqual(self.snapshot(), before)

    def test_preview_has_counts_and_no_target_writes_then_preserves_identity(self):
        before = self.snapshot()
        cards, links = stage(self.payload(), self.store, self.resolve)
        self.assertEqual((len(cards),len(links)),(2,3))
        self.assertEqual(self.snapshot(),before)
        self.assertEqual(commit_synthetic(self.payload(),self.store,self.resolve,True),(2,3))
        self.assertEqual(self.store.inspect(self.a)[:2],(7,True))
        self.assertEqual(self.store.inspect(self.b)[:2],(2,False))
        self.assertEqual(set(self.store.linked(92)),{self.a,self.b})
        self.assertEqual(self.store.linked(90),(self.a,))
        self.assertTrue(all(row[3] not in self.payload() for row in self.snapshot()[0]))

    def test_declined_is_unchanged(self):
        self.rejected(confirmed=False)

    def test_existing_uuid_conflict_and_replay_are_refused(self):
        commit_synthetic(self.payload(),self.store,self.resolve,True)
        self.rejected()
        self.obj["cards"][0]["revision"] += 1
        self.rejected()

    def test_ambiguous_or_missing_stable_identity_refused(self):
        self.rejected(resolver=lambda key: ())
        self.rejected(resolver=lambda key: (90,92))
        self.rejected(resolver=lambda key: (90,))

    def test_unknown_reference_and_duplicate_link_refused(self):
        self.obj["links"].append({"uuid":str(uuid.uuid4()),"stable_case":"fixture:case:a"})
        self.rejected()
        self.obj["links"].pop()
        self.obj["links"].append(self.obj["links"][0])
        self.rejected()

    def test_duplicate_uuid_revision_and_shape_refused(self):
        self.obj["cards"][1]["uuid"] = self.a
        self.rejected()
        self.obj["cards"][1]["uuid"] = self.b
        self.obj["cards"][0]["revision"] = True
        self.rejected()
        self.obj["cards"][0]["revision"] = 7
        self.obj["cards"][0]["local_id"] = 1
        self.rejected()

    def test_truncated_oversize_or_duplicate_json_refused(self):
        self.rejected(payload=self.payload()[:-1])
        self.rejected(payload=b" "*(MAX_BYTES+1))
        self.rejected(payload=b'{"format":"unexpected","format":"synthetic-client-recovery-v1","cards":[],"links":[]}')

    def test_atomic_rollback_failed_link_write(self):
        self.conn.execute("CREATE TRIGGER fixture_fail BEFORE INSERT ON case_client_links WHEN NEW.case_id=92 BEGIN SELECT RAISE(ABORT,'fixture failure'); END")
        self.rejected()

    def test_target_protection_unavailable_rollback(self):
        def fail(*args):
            raise ClientError("synthetic protector unavailable")
        self.store._protector.seal = fail
        self.rejected()

    def test_existing_unrelated_card_remains_unchanged(self):
        unrelated = self.store.create(self.fields)
        before = self.store.inspect(unrelated)
        commit_synthetic(self.payload(),self.store,self.resolve,True)
        self.assertEqual(self.store.inspect(unrelated),before)

if __name__ == "__main__":
    unittest.main()
