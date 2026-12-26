"""Startup theme policy: the new commercial profile starts in CourtMonitor light."""

def initialize_startup_theme(db, *, commercial_profile: bool, new_profile: bool) -> None:
    chosen = db.get_setting("theme", "")
    if commercial_profile:
        # An existing database is not a new profile, even if the theme was never
        # explicitly saved. Keep the historical default and every saved choice.
        if new_profile and not chosen:
            db.set_setting("theme", "courtmonitor_light")
    elif not db.get_setting("theme_burgundy_switched", "") and chosen in ("", "brand", "navy"):
        # Preserve the existing one-time personal-edition migration.
        db.set_setting("theme", "burgundy")
    db.set_setting("theme_burgundy_switched", "1")
