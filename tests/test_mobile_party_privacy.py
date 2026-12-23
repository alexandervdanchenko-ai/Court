"""Synthetic-only contract/roster minimization; no network or disk."""
import json
import sqlite3
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from courtmon import mobile, personal_mobile


class FakeDB:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.roster = "; ".join("Истец: SYNTHETIC_ROSTER_%03d" % i for i in range(500))
        self.row = dict(id=1, number="TEST-001", court_name="Тестовый суд", instance="Первая",
                        next_hearing="2099-01-01 10:00", parties=self.roster,
                        site_snapshot='{"parties":["SYNTHETIC_SITE_ONLY"]}',
                        client="KEEP_LEGACY_SELECTED_CLIENT", opponent="KEEP_LEGACY_SELECTED_OPPONENT",
                        notes="KEEP_LEGACY_USER_NOTE")
        self.conn.executescript("""
            CREATE TABLE case_groups(id INTEGER, name TEXT);
            CREATE TABLE case_group_members(case_id INTEGER, group_id INTEGER);
            CREATE TABLE acts(id INTEGER, case_id INTEGER, name TEXT, url TEXT);
            CREATE TABLE deadlines(case_id INTEGER);
            CREATE TABLE changes(id INTEGER, case_id INTEGER, detected_at TEXT, kind TEXT, description TEXT);
            CREATE TABLE gas_appeals(id INTEGER);
            CREATE TABLE mos_lk(id INTEGER);
            CREATE TABLE remote_commands(id INTEGER);
            CREATE TABLE sync_peers(node TEXT, offset INTEGER);
            CREATE TABLE case_parties(case_id INTEGER, name TEXT, passport TEXT);
        """)
        self.conn.execute("INSERT INTO case_parties VALUES(1,'SYNTHETIC_STRUCTURED_NAME','SYNTHETIC_ID')")
        self.conn.executemany("INSERT INTO changes VALUES(?,?,?,?,?)", [
            (1, 1, "2026-12-01", "Участники", "Новый участник: SYNTHETIC_CHANGED_NAME"),
            (2, 1, "2026-12-02", None, " Исключен участник: SYNTHETIC_OLD_CHANGED_NAME"),
            (3, 1, "2026-12-03", "Участники", "Произвольное изменение: SYNTHETIC_TYPED_NAME"),
            (4, 1, "2026-12-04", "Заседание", "KEEP_HEARING_CHANGE"),
        ])
        self.conn.commit()

    def cases(self):
        return [self.row]

    def events(self, cid):
        return []


class MobilePartyPrivacyTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()
        self.addCleanup(self.db.conn.close)

    def test_legacy_snapshot_minimizes_roster_and_participant_changes(self):
        # Actual mobile.build (the common entry point of all legacy channels)
        # against an in-memory synthetic DB; supporting modules are mocked.
        self.db.conn.execute("ALTER TABLE deadlines ADD COLUMN due_date TEXT")
        import courtmon.casebrief as CB
        import courtmon.plan as PL
        import courtmon.writs as WR
        import courtmon.phonebook as PB
        import courtmon.sync as SY
        import courtmon.license as LIC
        with ExitStack() as stack:
            stack.enter_context(patch.object(CB, "existing_brief", return_value=None))
            stack.enter_context(patch.object(PL, "items", return_value=[]))
            stack.enter_context(patch.object(WR, "state", return_value={}))
            stack.enter_context(patch.object(WR, "requests", return_value=[]))
            stack.enter_context(patch.object(PB, "case_contacts", return_value=None))
            stack.enter_context(patch.object(mobile, "_g", side_effect=lambda db, table, i: f"{table}-{i}"))
            stack.enter_context(patch.object(SY, "node_id", return_value="pc-fixture"))
            stack.enter_context(patch.object(SY, "node_name", return_value="Fixture"))
            stack.enter_context(patch.object(LIC, "enabled", return_value=False))
            snap = mobile.build(self.db)
        self.assertEqual(snap["v"], 1)
        c = snap["cases"][0]
        self.assertIsNone(c["parties"])  # nullable legacy Swift/Kotlin schema
        self.assertEqual(c["client"], "KEEP_LEGACY_SELECTED_CLIENT")
        self.assertEqual(c["opponent"], "KEEP_LEGACY_SELECTED_OPPONENT")
        self.assertEqual(c["notes"], "KEEP_LEGACY_USER_NOTE")
        self.assertEqual(c["next_hearing"], "2099-01-01 10:00")
        self.assertEqual(c["g"], "cases-1")
        self.assertEqual(snap["changes"][0]["text"], "KEEP_HEARING_CHANGE")
        self.assertEqual(snap["changes"][1]["kind"], "Участники")
        self.assertEqual(snap["changes"][1]["at"], "2026-12-03")
        self.assertEqual(snap["changes"][1]["case"], "cases-1")
        self.assertIn("Подробности доступны на компьютере", snap["changes"][1]["text"])
        self.assertIn("Состав участников изменился", snap["changes"][2]["text"])
        self.assertNotIn("SYNTHETIC_", json.dumps(snap, ensure_ascii=False))
        self.assertEqual(self.db.row["parties"], self.db.roster)
        self.assertEqual(self.db.conn.execute("SELECT passport FROM case_parties").fetchone()[0], "SYNTHETIC_ID")
        # Same contract after actual encryption/decryption.
        decoded = mobile.unpack(b"z" * 32, mobile.pack(b"z" * 32, snap))
        self.assertIsNone(decoded["cases"][0]["parties"])
        self.assertNotIn("SYNTHETIC_", json.dumps(decoded, ensure_ascii=False))

    def test_old_change_without_kind_is_redacted_but_other_text_preserved(self):
        for desc in ["Новый участник: SYNTHETIC", "Исключён участник: SYNTHETIC", " Исключен участник: SYNTHETIC"]:
            _, txt = mobile._change_for_phone({"description": desc})
            self.assertNotIn("SYNTHETIC", txt)
        self.assertEqual(mobile._change_for_phone({"description": "Обычное изменение"}), (None, "Обычное изменение"))

    def test_personal_v3_contract_has_no_roster_or_free_text(self):
        snap = personal_mobile._snapshot(self.db, "pc-fixture", "id-fixture")
        self.assertEqual(snap["v"], 3)
        self.assertEqual(set(snap["cases"][0]), {"number", "court_name", "instance", "next_hearing"})
        self.assertNotIn("SYNTHETIC_", json.dumps(snap, ensure_ascii=False))
        self.assertNotIn("KEEP_LEGACY", json.dumps(snap, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
