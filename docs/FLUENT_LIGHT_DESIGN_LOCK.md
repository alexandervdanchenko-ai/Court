# CourtMonitor: Fluent light design lock

## Brief

A compact legal cockpit, not a marketing dashboard. Variation 3, motion 2, density 7. Priority is readable Cyrillic, fast keyboard access, dropdown choices, and manageable settings. No new layout should expose actual account credentials or require a change to the user's existing theme.

## Reference lock

The primary reference is Microsoft Fluent 2 (not a copy of its web implementation):
- [Button](https://fluent2.microsoft.design/components/web/react/core/button/usage): clear primary, secondary, quiet and destructive action hierarchy.
- [Menu](https://fluent2.microsoft.design/components/web/react/core/menu/usage) and [Dropdown](https://fluent2.microsoft.design/components/web/react/core/dropdown/usage): readable rows, visible active state, grouped commands, keyboard support.
- [TabView](https://learn.microsoft.com/en-us/windows/apps/develop/ui/controls/tab-view): compact tab strip, active indicator, consistent navigation.
- [Dialog](https://fluent2.microsoft.design/components/web/react/core/dialog/usage): heading, short explanatory text, scrollable content, persistent footer.
- [Windows content layout basics](https://learn.microsoft.com/en-us/windows/apps/design/basics/content-basics): alignment, spacing, responsive reflow.

Supporting reference: [GOV.UK button](https://design-system.service.gov.uk/components/button/) for one clear primary action, not for visual branding.

## Decisions

- Brand palette: cool light canvas #F6F7FA with white reading surfaces; graphite #252A34 text; plum #5B3980 interactive accent. Amber #A65D08 only indicates semantic warning, never a fourth brand color. Burgundy theme remains selectable and unchanged as the existing default.
- Inter Regular, Medium and SemiBold already bundled with SIL OFL in repository; Russian letters, Ё/ё and № verified in cmap. Segoe UI is the platform fallback. No OS font installation.
- Rectangular 5-6 logical px corners; 1 px outline; obvious plum focus and active tab indicator; 32 px dropdown hit rows enforced in delegate because native Qt may ignore QSS item height.
- Preserve meaningful URLs, paths and long legal input. Cap explicitly named compact fields at 380 px, combos at 420 px; give long choice labels their own popup width and tooltip. Preserve previously narrower fields and custom delegates.
- Purpose-based groups: account and connections, monitoring, notifications, appearance/support. Reuse existing widgets and signals. Consecutive groups fit side-by-side if their minimum sizes permit; narrow view is one column with scroll. Optional Telegram proxy/API rows fold under advanced settings. Do not mask their values differently or change storage.
- No redesign of license/cabinet implementation, no modification to application authorization, no change to default installed theme.

## Verification

Native Windows PySide6 6.8.1: six synthetic QTest methods at each logical scale 100, 125, 150 and 200 percent, all 24 passed. Initial visual pass had no glyphs due to Windows offscreen plugin not loading any fonts; discarded it. Repeated the whole matrix with the existing repo-local Inter faces loaded into the process and checked actual effective family Inter. Visually reviewed six native widget captures (before/after, menu, dropdown, narrow layout, dialog). The fixture uses fictitious data, masked secret examples and substitutes generated brand images, so icon appearance must still be checked in the packaged app. Full SettingsTab constructor and unrelated existing dialogs were not launched against real data, and no installer, stable application, user settings or real connections were touched. The actual SettingsTab source was syntax-compiled and unchanged methods were verified byte-identical; final integrated native app acceptance remains necessary.
