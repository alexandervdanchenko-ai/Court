"""Synthetic regressions for the KAD court directory and search selection.

No live KAD access or user DB. The Qt constructor check is optional when
PySide6 is not installed; it does not invoke a search.
"""
import importlib.util
import os
import sqlite3
import unittest

from courtmon.constants import ARB_CATEGORY, CATEGORIES, PLATFORMS
from courtmon.courts_seed import KAD_COURTS, court_groups, kad_court_group, search_court_available
from courtmon.db import Database, SCHEMA
from pathlib import Path


def fake_row(i, name, platform, level, region="", url="", enabled=0):
    return dict(id=i, name=name, platform=platform, level=level,
                region=region, url=url, enabled=enabled)


class KadCourtSelector(unittest.TestCase):
    def setUp(self):
        # Actual Database methods; only a transient in-memory SQLite fixture.
        self.db = Database.__new__(Database)
        self.db.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.db.conn.close)
        self.db.conn.row_factory = sqlite3.Row
        self.db.conn.executescript("""
        CREATE TABLE courts (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
            region TEXT, platform TEXT, url TEXT, enabled INTEGER NOT NULL DEFAULT 1,
            level TEXT
        );
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE cases (id INTEGER PRIMARY KEY, court_id INTEGER REFERENCES courts(id));
        INSERT INTO courts VALUES (42,'Арбитражный суд города Москвы','ручной регион','kad',
                                     'https://manual.invalid',0,'arbitrazh');
        INSERT INTO courts VALUES (43,'Суд общей юрисдикции','г. Москва','mos-gorsud','',1,'district');
        INSERT INTO cases VALUES (1,42);
        """)

    def test_seed_adds_verified_first_appeal_cassation_without_altering_existing(self):
        before = dict(self.db.court(42))
        ordinary = dict(self.db.court(43))
        self.db._migrate_kad_courts()
        self.assertEqual(dict(self.db.court(42)), before)
        self.assertEqual(dict(self.db.court(43)), ordinary)
        self.assertEqual(self.db.conn.execute("SELECT court_id FROM cases WHERE id=1").fetchone()[0],42)
        self.assertEqual(self.db.get_setting("kad_court_seed_v1"),"1")
        actual = {r["name"]:dict(r) for r in self.db.courts() if r["platform"]=="kad"}
        self.assertEqual(set(actual),{name for name, _ in KAD_COURTS})
        self.assertEqual({stage for _,stage in KAD_COURTS},{"first","appeal","cassation"})
        for name, stage in KAD_COURTS:
            self.assertEqual(kad_court_group(name),stage)
            self.assertEqual(actual[name]["enabled"],0)
            self.assertEqual(actual[name]["level"],"arbitrazh")
            if name != before["name"]:
                self.assertEqual(actual[name]["url"],"")
        self.db._migrate_kad_courts()
        self.assertEqual(len(self.db.courts()),7)
        # Once migrated, a user deletion must not be silently undone on startup.
        self.db.conn.execute("DELETE FROM courts WHERE name=?",("АС Московского округа",))
        self.db.conn.commit()
        self.db._migrate_kad_courts()
        self.assertEqual(len(self.db.courts()),6)

    def test_seed_and_marker_rollback_together(self):
        self.db._migrate_kad_courts()
        self.db.conn.rollback()
        self.assertIsNone(self.db.get_setting("kad_court_seed_v1"))
        self.assertEqual(len(self.db.courts()),2)
        self.db._migrate_kad_courts()
        self.assertEqual(len(self.db.courts()),7)

    def test_name_conflict_does_not_rewrite_user_directory(self):
        name = "9 арбитражный апелляционный суд"
        self.db.conn.execute("INSERT INTO courts VALUES (44,?,'custom','sudrf','https://manual.invalid',1,'regional')",(name,))
        self.db.conn.commit()
        before = dict(self.db.court(44))
        self.db._migrate_kad_courts()
        self.assertEqual(dict(self.db.court(44)),before)
        self.assertEqual(sum(r["name"]==name for r in self.db.courts()),1)

    def test_existing_database_migration_even_when_site_migration_complete(self):
        existing = Database.__new__(Database)
        existing.path = Path(":memory:")
        existing.conn = sqlite3.connect(":memory:")
        self.addCleanup(existing.conn.close)
        existing.conn.row_factory = sqlite3.Row
        existing.conn.executescript(SCHEMA)
        existing.conn.execute("INSERT INTO courts(name,region,platform,url) VALUES (?,?,?,?)",
                              ("Суд общей юрисдикции","учебный регион","sudrf","https://manual.invalid"))
        existing.set_setting("sites_v2","1")
        existing._migrate()
        expected = {name for name, _ in KAD_COURTS}
        self.assertEqual({r["name"] for r in existing.courts() if r["platform"]=="kad"},expected)
        self.assertEqual(existing.get_setting("kad_court_seed_v1"),"1")
        self.assertEqual(next(r for r in existing.courts() if r["name"]=="Суд общей юрисдикции")["url"],
                         "https://manual.invalid")

    def test_manual_kad_court_level(self):
        self.db.add_court("Учебный арбитражный суд","Учебный регион","kad","")
        row = next(r for r in self.db.courts() if r["name"]=="Учебный арбитражный суд")
        self.assertEqual(row["level"],"arbitrazh")

    def test_grouping_search_and_case_dropdown_share_all_kad_rows(self):
        rows = [fake_row(1,"Суд общей юрисдикции","mos-gorsud","district","г. Москва",enabled=1),
                fake_row(2,"Кассационный суд общей юрисдикции","sudrf","cassation",url="https://2kas.sudrf.ru"),
                fake_row(3,"АС города Москвы","kad","arbitrazh"),
                # Legacy manually entered court level may still be district.
                fake_row(4,"9 арбитражный апелляционный суд","kad","district"),
                fake_row(5,"АС Московского округа","kad","arbitrazh"),
                fake_row(6,"Учебный неизвестный суд","kad","arbitrazh")]
        groups = court_groups(rows)
        ids = [row["id"] for _, courts in groups for row in courts]
        self.assertCountEqual(ids,range(1,7))
        self.assertEqual(groups[0][0],"Арбитражные суды — первая инстанция")
        self.assertEqual(kad_court_group("Арбитражный суд Чукотского автономного округа"),"unknown")
        expected = {"первая инстанция":3,"апелляция":4,"кассация":5,"инстанция не определена":6}
        for stage, cid in expected.items():
            group = next(cs for title,cs in groups if title=="Арбитражные суды — "+stage)
            self.assertEqual([r["id"] for r in group],[cid])

    def test_availability_never_routes_kad_or_inconsistent_rows_to_soy(self):
        kad = fake_row(1,"АС города Москвы","kad","arbitrazh")
        self.assertFalse(search_court_available(kad))
        self.assertTrue(search_court_available(kad,kad_search_available=True))
        self.assertTrue(search_court_available(fake_row(2,"sudrf","sudrf","district",url="https://test.invalid")))
        self.assertFalse(search_court_available(fake_row(3,"sudrf","sudrf","district")))
        self.assertTrue(search_court_available(fake_row(4,"mos","mos-gorsud","district")))
        self.assertFalse(search_court_available(fake_row(5,"mismatch","sudrf","arbitrazh",url="https://test.invalid"),
                                                kad_search_available=True))
        self.assertIn(ARB_CATEGORY,CATEGORIES)
        self.assertEqual(ARB_CATEGORY,"Арбитражное дело (АПК РФ)")
        self.assertIn("kad",PLATFORMS)

    @unittest.skipUnless(importlib.util.find_spec("PySide6"),"PySide6 unavailable")
    def test_search_dialog_constructor_kad_selection_with_route(self):
        os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from courtmon.ui_check import SearchDialog

        class RoutePresent(SearchDialog):
            def _search_kad(self,*args,**kwargs):
                raise AssertionError("This test must never invoke live search")

        app = QApplication.instance() or QApplication([])
        self.db._migrate_kad_courts()
        dialog = RoutePresent(self.db)
        self.addCleanup(dialog.close)
        self.assertGreaterEqual(dialog.kind.findData(ARB_CATEGORY),0)
        items = {it.data(0,Qt.UserRole):it for it in dialog.courts.court_items()}
        for name, _ in KAD_COURTS:
            court = next(r for r in self.db.courts() if r["name"]==name)
            item = items[court["id"]]
            self.assertTrue(item.flags() & Qt.ItemIsEnabled)
            self.assertEqual(item.checkState(0),Qt.Unchecked)
            item.setCheckState(0,Qt.Checked)
            self.assertIn(court["id"],dialog.courts.checked_ids())
        self.assertTrue(items[43].flags() & Qt.ItemIsEnabled)


if __name__ == "__main__":
    unittest.main()
