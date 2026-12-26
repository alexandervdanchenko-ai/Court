"""Optional approved desktop theme; no user configuration or Qt application."""
from courtmon import theme
from courtmon.ui_control_style import FLUENT_LIGHT, SITE_LIGHT


def test_personal_plum_choice_is_opt_in():
    assert theme.DEFAULT == "burgundy"
    assert theme.normalize("unrecognized-choice") == "burgundy"
    assert theme.normalize("seal") == "brand"
    assert theme.normalize("fluent_light") == "fluent_light"
    assert theme.normalize("courtmonitor_light") == "courtmonitor_light"
    assert theme.choices()[0][0] == "fluent_light"
    assert dict(theme.choices())["courtmonitor_light"] == "CourtMonitor (светлая)"
    assert theme.THEMES["fluent_light"] is FLUENT_LIGHT
    assert theme.THEMES["courtmonitor_light"] is SITE_LIGHT
    assert FLUENT_LIGHT["pal"]["canvas"] == "#F6F7FA"


def test_personal_plum_matches_approved_palette():
    pal = SITE_LIGHT["pal"]
    assert {key: pal[key] for key in ("canvas", "surface", "pane", "accent", "text", "line")} == {
        "canvas": "#F5F5F7", "surface": "#FFFFFF", "pane": "#EDEDF0",
        "accent": "#5B3980", "text": "#1E1E20", "line": "#E4E4E8",
    }
    assert SITE_LIGHT["fonts"] == ("Inter-Regular.ttf", "Inter-Medium.ttf", "Inter-SemiBold.ttf")
    assert SITE_LIGHT["fs"] == FLUENT_LIGHT["fs"] == "14px"
    assert all(value in theme.build_qss("courtmonitor_light") for value in pal.values()
               if value in ("#5B3980", "#F5F5F7", "#1E1E20"))
