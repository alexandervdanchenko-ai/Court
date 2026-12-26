# CourtMonitor desktop site-light identity

Design lock: the actual approved website source `578fa8ac7f6eb82c8ca6b4723fa660d48e878aea`, `landing/web/styles.css` blob `6707330c8250375d2e59f52de5fdeaafbc81c399` is the primary reference. Preserve its light canvas, white work surfaces, graphite/ink text, restrained burgundy actions, and Inter with Segoe UI, Noto Sans and Arial fallback. The desktop keeps the established Fluent compact control geometry, not the website's large landing-page spacing. The new `courtmonitor_light` theme does not overwrite existing explicit choices, including Fluent light. Fresh commercial profiles select it. Personal migration is unchanged. The cabinet style is scoped; it does not change application palette or saved settings.

Design decisions:
- Use exact site canvas #F7FAFB, surface #FFFFFF, ink #26313B, graphite #39404B, muted #526371, primary #910029, deep #710020, line #CBD9DF, soft #ECF4F7, court tint #E2EDF2, task tint #F4E3E8.
- Preserve the 14px/12px/16px compact desktop sizes and existing 5px/6px radii. Use quiet outline and semantic warning/error styles; do not make all controls burgundy.
- Derive a darker neutral control border #778691 instead of using the decorative divider for an input boundary. Keep explicit warning and error roles independent of the primary accent, and white on burgundy focus for primary actions.
- Use repo-bundled Inter fonts with Cyrillic coverage and a verified local family fallback; no system font installation. Existing optional themes remain unchanged.

Native Windows Python 3.12.10 / PySide6 6.8.1 offscreen test on synthetic widgets: 11 of 11 tests passed, including SQLite profile initialization, preserved choices, native CabinetPanel actions and compact viewports, rendered primary button pixels #910029, and Cyrillic QTextLayout glyph run in Inter with nonzero glyph indices. Theme-generated image URLs omitted in isolated fixture; no installed program, real DB, account, network or production changes. Native monitor DPI and full app integration remain separate acceptance.

Computed WCAG foreground/background and control-boundary contrast:

- text/canvas: 12.63:1
- text2/surface: 10.45:1
- muted/surface: 6.21:1
- onAccent/accent: 9.39:1
- onAccent/accentHover: 12.19:1
- accentText/accentTint: 7.6:1
- warningText/warningTint: 6.03:1
- dangerText/dangerTint: 7.23:1
- inputBorder/surface: 3.75:1
- focus/surface: 9.39:1
