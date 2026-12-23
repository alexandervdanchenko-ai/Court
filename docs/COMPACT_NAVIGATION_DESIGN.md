# Compact navigation for Fluent Light

Direction: the user selected the Apple/macOS-inspired light sidebar concept and
then explicitly requested that navigation not consume the workspace. CourtMonitor
uses a compact header flyout by default. The case actions pane is hidden on new
Fluent profiles; an existing explicitly saved pane choice is respected.

- Primary workspace remains the real QTabWidget, never duplicated. Current index,
  tab order, lazy page construction, existing shortcuts and account button stay
  the same.
- "Разделы" opens a transient native menu grouped by work, courts and program.
  Opening the menu changes neither page size nor selection. Selecting a page
  dismisses the menu; hidden/disabled/closed pages cannot be selected.
- "Действия" exposes existing secondary toolbar actions, including case search,
  other instances and court information, without a persistent panel. The existing
  toggle still permits opening the detailed actions pane deliberately.
- Other existing themes retain original tab-strip layout. No default theme of an
  existing profile is changed.
- Inter remains the Windows font. No new framework, asset or background work.
- Verified native Qt offscreen at 100%, 125%, 150%, 200% using synthetic widgets,
  and real MainWindow with an isolated ten-case fixture and external operations
  prevented. Actual installed program, real files, licensing requests and payments
  are not part of this acceptance test.
