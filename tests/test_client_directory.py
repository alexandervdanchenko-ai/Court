"""Only synthetic records and an in-memory test protector, never real data."""
import sqlite3
import unittest
import uuid

from courtmon.client_directory import ClientDirectory, ClientError


class FakeProtector:
    """Test double, not encryption. No production use."""
    def __init__(self):
        self.items = {}

    def seal(self, data, context):
        token = uuid.uuid4().bytes
        self.items[token] = (context, data)
        return token

    def open(self, token, context):
        expected, data = self.items[token]
        if expected != context:
            raise ValueError("wrong synthetic context")
        return data


class DirectoryTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY)")
        self.conn.executemany("INSERT INTO cases VALUES (?)", ((1,), (2,)))
        self.conn.commit()
        self.protector = FakeProtector()
        self.store = ClientDirectory(self.conn, self.protector)
        self.store.install()
        self.fields = {"last_name": "Синтетический", "first_name": "Карточка",
                       "passport_series": "00", "passport_number": "TEST-ONLY",
                       "birth_date": "2000-01-02", "email": "client@example.invalid"}

    def tearDown(self):
        self.conn.close()

    def test_create_and_update(self):
        cid = self.store.create(self.fields)
        revision, archived, fields = self.store.inspect(cid)
        self.assertEqual((revision, archived), (1, False))
        self.assertEqual(fields["passport_number"], "TEST-ONLY")
        self.assertEqual(fields["middle_name"], "")
        self.assertEqual(self.store.edit(cid, 1, {**self.fields, "telephone": "TEST"}), 2)
        self.assertEqual(self.store.inspect(cid)[2]["telephone"], "TEST")
        with self.assertRaises(ClientError):
            self.store.edit(cid, 1, self.fields)

    def test_same_name_not_merged_and_multiple_links(self):
        first = self.store.create(self.fields)
        second = self.store.create(self.fields)
        self.assertNotEqual(first, second)
        self.store.link(1, first)
        self.store.link(1, first)
        self.store.link(1, second)
        self.store.link(2, first)
        self.assertEqual(set(self.store.linked(1)), {first, second})
        self.assertEqual(self.store.linked(2), (first,))
        self.assertIsInstance(self.store.linked(2)[0], str)

    def test_unlink_delete_case_and_delete_client(self):
        cid = self.store.create(self.fields)
        self.store.link(1, cid)
        self.store.link(2, cid)
        with self.assertRaises(ClientError):
            self.store.delete_unlinked(cid, 1)
        self.store.unlink(1, cid)
        self.assertEqual(self.store.linked(1), ())
        self.conn.execute("DELETE FROM cases WHERE id=2")
        self.conn.commit()
        self.assertEqual(self.store.linked(2), ())
        self.assertEqual(self.store.inspect(cid)[0], 1)
        self.store.delete_unlinked(cid, 1)
        with self.assertRaises(ClientError):
            self.store.inspect(cid)

    def test_archiving_preserves_existing_links_and_reactivation(self):
        cid = self.store.create(self.fields)
        self.store.link(1, cid)
        self.assertEqual(self.store.archive(cid, 1), 2)
        self.assertTrue(self.store.inspect(cid)[1])
        self.assertEqual(self.store.linked(1), (cid,))
        with self.assertRaises(ClientError):
            self.store.link(2, cid)
        with self.assertRaises(ClientError):
            self.store.edit(cid, 2, self.fields)
        self.store.archive(cid, 2, False)
        self.store.link(2, cid)
        self.assertEqual(self.store.linked(2), (cid,))

    def test_protected_payload_contract(self):
        cid = self.store.create(self.fields)
        stored = self.conn.execute("SELECT protected_payload FROM clients WHERE id=?", (cid,)).fetchone()[0]
        self.assertNotIn(b"TEST-ONLY", stored)
        self.assertNotIn("Синтетический".encode(), stored)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM clients").fetchone()[0], 1)

    def test_provider_missing_or_plaintext_rejected(self):
        with self.assertRaises(ClientError):
            ClientDirectory(self.conn, None)
        class RejectingProvider:
            def seal(self, data, context):
                return data
            def open(self, blob, context):
                return blob
        with self.assertRaises(ClientError):
            ClientDirectory(self.conn, RejectingProvider()).create(self.fields)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM clients").fetchone()[0], 0)

    def test_invalid_or_unknown_field_rejected_without_value_in_error(self):
        for bad in ({"extra": "TEST-SECRET"}, {"birth_date": "2025-02-31"},
                    {"first_name": ""}, {"email": None}, {"passport_number": "x"*4097}):
            with self.assertRaises(ClientError) as err:
                self.store.create({**self.fields, **bad})
            self.assertNotIn("TEST-SECRET", str(err.exception))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM clients").fetchone()[0], 0)

    def test_invalid_unicode_create_and_edit_are_redacted_and_atomic(self):
        cid = self.store.create(self.fields)
        before = self.conn.execute("SELECT * FROM clients").fetchall()
        malformed = {**self.fields, "telephone": "SYNTHETIC-PRIVATE-\ud800"}
        for action in (lambda: self.store.create(malformed),
                       lambda: self.store.edit(cid, 1, malformed)):
            with self.assertRaises(ClientError) as err:
                action()
            self.assertNotIn("SYNTHETIC-PRIVATE", str(err.exception))
            self.assertTrue(err.exception.__suppress_context__)
            self.assertIsNone(err.exception.__context__)
            self.assertIsNone(err.exception.__cause__)
            self.assertEqual(self.conn.execute("SELECT * FROM clients").fetchall(), before)
        self.assertEqual(self.store.inspect(cid)[0], 1)

    def test_missing_case_denied(self):
        cid = self.store.create(self.fields)
        with self.assertRaises(ClientError):
            self.store.link(999, cid)
        self.assertEqual(self.store.linked(999), ())

    def test_context_mismatch_fails_closed(self):
        cid1 = self.store.create(self.fields)
        cid2 = self.store.create(self.fields)
        blob = self.conn.execute("SELECT protected_payload FROM clients WHERE id=?", (cid1,)).fetchone()[0]
        self.conn.execute("UPDATE clients SET protected_payload=? WHERE id=?", (blob, cid2))
        with self.assertRaises(ClientError):
            self.store.inspect(cid2)

    def test_fk_required_and_idempotent_install(self):
        self.store.install()
        self.conn.execute("PRAGMA foreign_keys=OFF")
        with self.assertRaises(ClientError):
            self.store.create(self.fields)

    def test_preserves_outer_transaction(self):
        self.conn.execute("BEGIN")
        cid = self.store.create(self.fields)
        self.conn.rollback()
        with self.assertRaises(ClientError):
            self.store.inspect(cid)


if __name__ == "__main__":
    unittest.main()
