"""Synthetic-only public-feed projection and legacy journal gates."""
import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from courtmon import calendar_sync as CAL, sync as SY, license as LIC


class CalendarDB:
    def __init__(self):
        self.settings = {}
        self.row = dict(id=1, number="2-TEST/2099", uid="", state="В производстве",
                        instance="Первая инстанция", category="Гражданское", court_name="Тестовый суд",
                        next_hearing="2099-01-10 10:00", url="https://krasnogorsk.mo.sudrf.ru/modules.php?name=sud_delo&case_id=123",
                        client="PRIVATE_CLIENT", opponent="PRIVATE_OPPONENT", judge="PRIVATE_JUDGE",
                        parties="Истец: PRIVATE_EDITED_PARTY; Ответчик: PRIVATE_EDITED_RESPONDENT",
                        site_snapshot=json.dumps({"parties": [["Истец","PRIVATE_PLAINTIFF"], ["Ответчик","ООО «SYNTHETIC_PUBLIC»"]]}))

    def cases(self):
        return [self.row]

    def get_setting(self, key, default=""):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value

    def events(self, cid):
        return [dict(id=1, event_date="10.01.2099", event_time="10:00", name="Судебное заседание",
                     result="PRIVATE_RESULT", place="зал 7")]


class LegacyDB:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SY.LOCAL_SCHEMA)
        self.conn.executescript("""
        CREATE TABLE cases(id INTEGER PRIMARY KEY, gid TEXT, url TEXT, number TEXT, court_id INTEGER, parties TEXT, site_snapshot TEXT);
        CREATE TABLE case_parties(id INTEGER PRIMARY KEY, gid TEXT, case_id INTEGER, name TEXT, passport TEXT);
        INSERT INTO cases VALUES(1,'case-g','public-case','TEST',NULL,'SYNTHETIC_ROSTER','SYNTHETIC_SNAPSHOT');
        INSERT INTO case_parties VALUES(1,'party-g',1,'SYNTHETIC_PARTY','SYNTHETIC_ID');
        """)
        self.conn.commit()

    def get_setting(self, key, default=""):
        return "node-fixture" if key == "sync_node" else default


class SyncPrivacyTests(unittest.TestCase):
    def test_commercial_legacy_entrypoints_stop_before_database_or_key_read(self):
        # A commercial caller providing an explicit synthetic key cannot bypass.
        db = Mock()
        db.conn.execute.side_effect = AssertionError("database read forbidden")
        db.get_setting.side_effect = AssertionError("key/path read forbidden")
        with patch.object(LIC, "COMMERCIAL_BUILD", True):
            self.assertFalse(SY.enabled(db))
            for call in [lambda: SY.key_of(db), lambda: SY.run_once(db),
                         lambda: SY.export(db,b"x"*32,Path("never")),
                         lambda: SY.import_peers(db,b"x"*32,Path("never")),
                         lambda: SY.initial_entries(db.conn,"node"),
                         lambda: SY._collect_entries(db.conn,"node")]:
                with self.assertRaises(SY.SyncError):
                    call()
        db.conn.execute.assert_not_called()
        db.get_setting.assert_not_called()

    def test_legacy_initial_dump_requires_opt_in_and_keeps_authorized_schema(self):
        db = LegacyDB()
        self.addCleanup(db.conn.close)
        with patch.object(LIC, "COMMERCIAL_BUILD", False):
            for call in [lambda: SY.initial_entries(db.conn,"node"),
                         lambda: SY._collect_entries(db.conn,"node"),
                         lambda: SY.export(db,b"x"*32,Path("never")),
                         lambda: SY.run_once(db)]:
                with self.assertRaises(SY.SyncError):
                    call()
            # No dump marker/outbox consumption while disabled.
            self.assertIsNone(SY._flag(db.conn,"dumped"))
            SY._set_flag(db.conn,"on",1)
            entries = SY.initial_entries(db.conn,"node")
            self.assertIn("case_parties", {e["t"] for e in entries})
            # Explicitly authorized old desktop channel continues to carry the
            # same schema; this is intentionally NOT scoped phone sharing.
            self.assertIn("SYNTHETIC_ID", json.dumps(entries))
            self.assertIn("SYNTHETIC_SNAPSHOT", json.dumps(entries))

    def test_public_feed_both_editions_default_no_private_names_deadlines_or_results(self):
        for commercial in (False, True):
            with self.subTest(commercial=commercial), patch.object(LIC, "COMMERCIAL_BUILD", commercial):
                db = CalendarDB()
                db.settings["cal_feed_full"] = "1"  # stale shared old flag
                with patch.object(CAL.DL,"open_deadlines",side_effect=AssertionError("public deadline queried")):
                    for minimal in (None,False,True):
                        events = CAL.feed_events(db,minimal=minimal)
                        self.assertEqual(len(events),1)
                        text = CAL.calendar_text(events).replace("\r\n ","")
                        self.assertIn("2-TEST/2099",text)
                        self.assertIn("зал 7",text)
                        self.assertNotIn("PRIVATE_",text)
                        self.assertNotIn("SYNTHETIC_PUBLIC",text)

    def test_local_explicit_consent_only_single_public_defendant(self):
        for commercial in (False,True):
            with self.subTest(commercial=commercial), patch.object(LIC,"COMMERCIAL_BUILD",commercial):
                db=CalendarDB()
                k=CAL.public_party_setting()
                self.assertNotIn(k,SY.SHARED_SETTINGS)
                db.settings[k]="1"
                text=CAL.calendar_text(CAL.feed_events(db)).replace("\r\n ","")
                self.assertIn("SYNTHETIC_PUBLIC",text)
                self.assertNotIn("PRIVATE_",text)
                self.assertNotIn("SYNTHETIC_PUBLIC",CAL.calendar_text(CAL.feed_events(db,minimal=True)).replace("\r\n ",""))
                db.row["site_snapshot"]=json.dumps({"parties":[["Ответчик","SYNTHETIC_1"],["Ответчик","SYNTHETIC_2"]]})
                self.assertNotIn("SYNTHETIC_",CAL.calendar_text(CAL.feed_events(db)))
                # Same named persons are still ambiguous, not deduplicated.
                db.row["site_snapshot"]=json.dumps({"parties":[["Ответчик","SYNTHETIC_1"],["Ответчик","SYNTHETIC_1"]]})
                self.assertNotIn("SYNTHETIC_",CAL.calendar_text(CAL.feed_events(db)))
                db.row["site_snapshot"]=json.dumps({"parties":[["Ответчик","SYNTHETIC_NAME ИНН 1234567890"]]})
                self.assertNotIn("SYNTHETIC_",CAL.calendar_text(CAL.feed_events(db)))
                db.row["site_snapshot"]=None
                self.assertNotIn("PRIVATE_",CAL.calendar_text(CAL.feed_events(db)))
                db.row["site_snapshot"]=json.dumps({"parties":[["Ответчик","SYNTHETIC_1"]]})
                db.row["url"]="https://example.invalid/private?token=SECRET_TOKEN"
                t=CAL.calendar_text(CAL.feed_events(db))
                self.assertNotIn("SECRET_TOKEN",t)
                self.assertNotIn("SYNTHETIC_1",t)

    def test_public_room_no_free_text_or_fallback_private_caldav_unchanged(self):
        db=CalendarDB()
        original=db.events(1)[0]
        original["place"]="зал 7 PRIVATE_PLACE"
        db.events=lambda cid:[original]
        with patch.object(LIC,"COMMERCIAL_BUILD",False), patch.object(CAL.DL,"open_deadlines",return_value=[]):
            public=CAL.calendar_text(CAL.feed_events(db))
            self.assertNotIn("PRIVATE_PLACE",public)
            private=CAL.calendar_text(CAL.collect(db)).replace("\r\n ","")
            self.assertIn("PRIVATE_CLIENT",private)
            self.assertIn("PRIVATE_OPPONENT",private)
            self.assertIn("PRIVATE_PLACE",private)


if __name__ == "__main__":
    unittest.main()
