"""Fluent-inspired optional light controls for the desktop legal workspace.

The original named themes remain untouched. Values are logical Qt pixels.
"""
FLUENT_LIGHT_QSS = """
/* Primary actions, secondary buttons and quiet toolbar controls. */
QFrame#brandbar { background: @surface@; border: none; border-bottom: 1px solid @line@; }
QLabel#brandTitle { color: @text@; font-weight: 600; }
QPushButton#brandAuthor { color: @muted@; padding: 2px 4px; min-height: 0px; }
QPushButton#brandAuthor:hover { color: @accentText@; }
QPushButton {
    background: @surface@; color: @text@; border: 1px solid @inputBorder@;
    border-radius: 5px; padding: 5px 11px; min-height: 20px;
}
QPushButton:hover { background: @pane@; border-color: @line@; }
QPushButton:pressed { background: @paneHover@; }
QPushButton:focus { border: 2px solid @focus@; padding: 4px 10px; }
QPushButton:default, QPushButton.primary, QPushButton.gold {
    background: @accent@; color: @onAccent@; border: 1px solid @accent@; font-weight: 600;
}
QPushButton:default:hover, QPushButton.primary:hover, QPushButton.gold:hover { background: @accentHover@; }
QPushButton:default:pressed, QPushButton.primary:pressed, QPushButton.gold:pressed { background: @accentPress@; }
QPushButton:default:focus, QPushButton.primary:focus, QPushButton.gold:focus {
    border: 2px solid @onAccent@; padding: 4px 10px;
}
QPushButton.quiet, QPushButton.tpLink {
    background: transparent; border: 1px solid transparent; color: @text@;
    border-radius: 5px; padding: 5px 10px; min-height: 20px;
}
QPushButton.quiet:hover, QPushButton.tpLink:hover { background: @pane@; }
QPushButton.quiet:pressed, QPushButton.tpLink:pressed { background: @paneHover@; }
QPushButton.quiet:focus, QPushButton.tpLink:focus { border: 2px solid @focus@; padding: 4px 9px; }
QPushButton.danger { background: @surface@; color: @dangerText@; border: 1px solid @dangerBorder@; }
QPushButton.danger:hover { background: @dangerTint@; }
QPushButton.danger:pressed { background: @dangerTagHover@; }
QPushButton.danger:focus { border: 2px solid @focus@; padding: 4px 10px; }
QPushButton:checked { background: @accentTint@; color: @accentText@; border-color: @accent@; }
QPushButton:disabled, QPushButton:default:disabled, QPushButton.primary:disabled,
QPushButton.gold:disabled, QPushButton.danger:disabled, QPushButton.quiet:disabled {
    color: @subtle@; background: @raised@; border: 1px solid @line2@;
}
QDialogButtonBox QPushButton { min-width: 76px; }
QPushButton.stat, QPushButton.statWarn, QPushButton.statDanger {
    border: none; border-radius: 4px; padding: 3px 8px; min-height: 16px;
}
QPushButton.stat:focus, QPushButton.statWarn:focus, QPushButton.statDanger:focus {
    border: 1px solid @focus@; padding: 2px 7px;
}
QToolBar { padding: 4px 8px; spacing: 4px; }
QToolButton { border-radius: 5px; padding: 5px 8px; min-height: 20px; border: 1px solid transparent; }
QToolButton:hover { background: @pane@; }
QToolButton:pressed { background: @paneHover@; }
QToolButton:focus { border: 2px solid @focus@; padding: 4px 7px; }
QToolButton#primaryAction { background: @accent@; color: @onAccent@; padding: 5px 10px; }
QToolButton#primaryAction:hover { background: @accentHover@; }
QToolButton#primaryAction:focus { border: 2px solid @onAccent@; padding: 4px 9px; }
QToolButton#dangerAction:hover { background: @dangerTint@; color: @dangerText@; }
QToolButton:disabled { color: @subtle@; background: transparent; border-color: transparent; }

/* Static navigation is flat, selected with an underline and stronger text. */
QTabWidget::pane { border: none; border-top: 1px solid @line@; background: @canvas@; top: 0px; }
QTabWidget::tab-bar { left: 8px; }
QTabBar { background: @surface@; }
QTabBar::tab {
    background: transparent; color: @text2@; border: none;
    border-bottom: 2px solid transparent; border-top-left-radius: 4px; border-top-right-radius: 4px;
    padding: 7px 12px 6px 12px; margin-right: 4px; min-height: 18px;
}
QTabBar::tab:hover { background: @pane@; color: @text@; }
QTabBar::tab:selected { color: @accentText@; border-bottom: 2px solid @accent@; font-weight: 600; }
QTabBar::tab:focus { background: @accentTint@; border-bottom: 2px solid @focus@; }
QTabBar::tab:disabled { color: @subtle@; }

/* Related menu options, consistent 4 px radius, 30-34 px hit rows. */
QMenu {
    background: @surface@; border: 1px solid @line@; border-radius: 6px; padding: 4px;
}
QMenu::item { padding: 7px 24px 7px 32px; border-radius: 4px; color: @text@; }
QMenu::item:selected { background: @accentTint@; color: @accentText@; }
QMenu::item:disabled { color: @subtle@; }
QMenu::separator { height: 1px; background: @line2@; margin: 5px 8px; }
QMenu::section { color: @muted@; font-size: @fsSmall@; font-weight: 600; padding: 5px 8px; }
QComboBox {
    background: @surface@; border: 1px solid @inputBorder@; border-radius: 5px;
    padding: 5px 30px 5px 10px; min-height: 20px;
}
QComboBox:hover { background: @raised@; }
QComboBox:focus { border: 2px solid @focus@; padding: 4px 29px 4px 9px; }
QComboBox::drop-down { subcontrol-origin: border; subcontrol-position: top right; width: 30px; border: none; }
QComboBox::down-arrow { image: url(@ARROW@); width: 12px; height: 12px; }
QComboBox QAbstractItemView {
    background: @surface@; color: @text@; border: 1px solid @line@;
    selection-background-color: @accentTint@; selection-color: @accentText@;
    outline: none; padding: 4px; border-radius: 5px;
}
QComboBox QAbstractItemView::item { min-height: 30px; padding: 3px 8px; }
QComboBox QAbstractItemView::item:hover { background: @pane@; }
QComboBox QAbstractItemView::item:selected { background: @accentTint@; color: @accentText@; }
QComboBox:disabled { background: @raised@; color: @subtle@; border-color: @line2@; }
QLineEdit, QDateTimeEdit, QDateEdit, QTimeEdit, QSpinBox {
    border-radius: 5px; padding: 5px 9px; min-height: 20px;
}
QLineEdit:focus, QDateTimeEdit:focus, QDateEdit:focus, QTimeEdit:focus, QSpinBox:focus {
    border: 2px solid @focus@; padding: 4px 8px;
}
QTextEdit, QPlainTextEdit, QTextBrowser { border-radius: 5px; }

/* Settings and dialog surfaces have hierarchy without heavy cards. */
QDialog { background: @surface@; }
QLabel#dialogTitle { color: @text@; font-size: 18px; font-weight: 600; }
QLabel#dialogDescription { color: @muted@; }
QFrame#dialogFooter { background: @surface@; border: none; border-top: 1px solid @line2@; }
QGroupBox {
    background: @surface@; border: 1px solid @line@; border-radius: 6px;
    margin-top: 22px; padding: 10px 12px 12px 12px; font-weight: 600;
}
QGroupBox::title { left: 2px; padding: 0 0 5px 0; color: @text@; }
QFrame#taskpane { background: @surface@; border-right: 1px solid @line@; }
QLabel.tpHeader, QLabel.tpHeaderMain { color: @text@; }
QToolButton#settingsAdvanced { color: @accentText@; text-align: left; }
QToolButton#settingsAdvanced:focus { border-color: @focus@; }
"""

FLUENT_LIGHT = dict(
    title="Светлое (Fluent)", dark=False,
    font='"Inter", "Segoe UI", sans-serif',
    fonts=("Inter-Regular.ttf", "Inter-Medium.ttf", "Inter-SemiBold.ttf"),
    fs="14px", fsSmall="12px", fsTitle="16px", r1="5px", r2="6px",
    pal={
        "accent": "#5B3980", "accentHover": "#68418A", "accentPress": "#482D68",
        "accentText": "#5B3980", "accentTint": "#EEE8F4", "onAccent": "#FFFFFF",
        "canvas": "#F6F7FA", "surface": "#FFFFFF", "raised": "#F4F5F8",
        "pane": "#EFF1F5", "paneHover": "#E6E8EE", "text": "#252A34",
        "text2": "#3D4350", "muted": "#5D6472", "subtle": "#89919F",
        "line": "#D8DBE2", "line2": "#E8EAF0", "inputBorder": "#C7CCD5",
        "focus": "#5B3980", "icon": "#3D4350", "sel": "#EEE8F4", "selText": "#252A34",
        "warning": "#A65D08", "warningText": "#8C4B07", "warningTint": "#FFF1DA",
        "danger": "#A12B3D", "dangerText": "#922538", "dangerTint": "#FCECEF",
        "gold": "#5B3980", "onGold": "#FFFFFF", "tooltipBg": "#252A34",
        "tooltipText": "#FFFFFF",
    },
    extra=FLUENT_LIGHT_QSS,
)


# CourtMonitor approved desktop concept 02-sidebar (23 Dec 2026).
# Keep the desktop's established compact control geometry; a visual brand is
# not a reason to enlarge form fields or replace an explicitly selected theme.
SITE_TOKENS = {
    "canvas": "#F5F5F7", "white": "#FFFFFF", "graphite": "#43434A",
    "ink": "#1E1E20", "muted": "#606169", "accent": "#5B3980",
    "accent_hover": "#68418A", "accent_deep": "#482D68",
    "line": "#E4E4E8", "soft": "#EDEDF0", "field": "#F4F4F6",
    "court": "#E4E4E8", "task": "#EEE9F4", "input": "#84828A",
    "success": "#1F6B46", "success_tint": "#E9F5ED",
}
SITE_FONT_FAMILIES = ("Inter", "Segoe UI", "Noto Sans", "Arial")


def site_font_family():
    """Choose the first approved desktop font with Cyrillic coverage."""
    from PySide6.QtGui import QFontDatabase
    families = set(QFontDatabase.families())
    for name in SITE_FONT_FAMILIES:
        if (name in families and
                QFontDatabase.WritingSystem.Cyrillic in QFontDatabase.writingSystems(name)):
            return name
    # Qt uses its platform fallback if the preferred platform family is absent.
    return "Segoe UI"


# The neutral input border is darker than the reference's decorative divider
# for a visible 3:1 control boundary. Keep explicit warning/error colors and
# filled primary versus outlined destructive controls for separate semantics.
SITE_LIGHT = dict(
    FLUENT_LIGHT,
    title="CourtMonitor (светлая)",
    font='"Inter", "Segoe UI", "Noto Sans", "Arial", sans-serif',
    pal=dict(
        FLUENT_LIGHT["pal"],
        accent=SITE_TOKENS["accent"], accentHover=SITE_TOKENS["accent_hover"],
        accentPress=SITE_TOKENS["accent_deep"], accentText=SITE_TOKENS["accent"],
        accentTint=SITE_TOKENS["task"], onAccent=SITE_TOKENS["white"],
        canvas=SITE_TOKENS["canvas"], surface=SITE_TOKENS["white"],
        raised=SITE_TOKENS["field"], pane=SITE_TOKENS["soft"],
        paneHover=SITE_TOKENS["court"], text=SITE_TOKENS["ink"],
        text2=SITE_TOKENS["graphite"], muted=SITE_TOKENS["muted"],
        line=SITE_TOKENS["line"], line2=SITE_TOKENS["line"],
        inputBorder=SITE_TOKENS["input"], focus=SITE_TOKENS["accent"],
        field=SITE_TOKENS["field"], ok=SITE_TOKENS["success"],
        okText=SITE_TOKENS["success"], okTint=SITE_TOKENS["success_tint"],
        icon=SITE_TOKENS["graphite"], sel=SITE_TOKENS["task"],
        selText=SITE_TOKENS["ink"], gold=SITE_TOKENS["accent"],
        onGold=SITE_TOKENS["white"], tooltipBg=SITE_TOKENS["ink"],
        tooltipText=SITE_TOKENS["white"],
    ),
    extra=FLUENT_LIGHT_QSS + '''
QFrame#taskpane { background: @pane@; border-right: 1px solid @line@; }
QLineEdit, QComboBox, QDateTimeEdit, QDateEdit, QTimeEdit, QSpinBox,
QTextEdit, QPlainTextEdit { background: @field@; }
QComboBox:hover { background: @pane@; }
''',
)
