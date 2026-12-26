"""Synthetic startup profile theme preservation tests."""
import unittest
from courtmon.ui_theme_startup import initialize_startup_theme


class Settings:
    def __init__(self, **values):
        self.values = values

    def get_setting(self, key, default=""):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value


class ThemeStartupTests(unittest.TestCase):
    def test_fresh_commercial(self):
        db = Settings()
        initialize_startup_theme(db, commercial_profile=True, new_profile=True)
        self.assertEqual(db.values["theme"], "courtmonitor_light")
        self.assertEqual(db.values["theme_burgundy_switched"], "1")

    def test_native_sqlite_fresh_and_existing_profile(self):
        from pathlib import Path
        import tempfile
        from courtmon.db import Database
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic.sqlite"
            fresh = not path.exists()
            db = Database(path)
            try:
                initialize_startup_theme(db, commercial_profile=True, new_profile=fresh)
                self.assertEqual(db.get_setting("theme", ""), "courtmonitor_light")
                db.set_setting("theme", "navy")
            finally:
                db.conn.close()
            fresh = not path.exists()
            db = Database(path)
            try:
                self.assertFalse(fresh)
                initialize_startup_theme(db, commercial_profile=True, new_profile=fresh)
                self.assertEqual(db.get_setting("theme", ""), "navy")
            finally:
                db.conn.close()

    def test_old_unset_commercial_keeps_historical_default(self):
        db = Settings()
        initialize_startup_theme(db, commercial_profile=True, new_profile=False)
        self.assertNotIn("theme", db.values)

    def test_explicit_old_or_imported_choice_preserved(self):
        for theme in ("brand", "navy", "burgundy", "standard", "fluent_light", "courtmonitor_light"):
            for fresh in (False, True):
                with self.subTest(theme=theme, fresh=fresh):
                    db = Settings(theme=theme)
                    initialize_startup_theme(db, commercial_profile=True, new_profile=fresh)
                    self.assertEqual(db.values["theme"], theme)

    def test_personal_startup_migration_unchanged(self):
        for fresh in (False, True):
            db = Settings(theme="navy")
            initialize_startup_theme(db, commercial_profile=False, new_profile=fresh)
            self.assertEqual(db.values["theme"], "burgundy")
        db = Settings(theme="navy", theme_burgundy_switched="1")
        initialize_startup_theme(db, commercial_profile=False, new_profile=False)
        self.assertEqual(db.values["theme"], "navy")


if __name__ == "__main__":
    unittest.main()
