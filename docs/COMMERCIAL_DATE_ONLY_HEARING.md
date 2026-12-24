# Commercial date-only hearing precision

The commercial integration adapts the tested personal 938fa2b hearing precision
fix without replacing divergent commercial files. The original form, compact
navigation, responsive filters, login/license guards and higher-court isolation
remain in place.

A valid hearing date with an absent or malformed time is stored as YYYY-MM-DD.
It remains pending throughout that local calendar day, is displayed as
"время не указано", appears in the weekly count and calendar as a date-only item.
Explicit valid HH:MM remains unchanged. An expired known time is not treated as
upcoming. The CaseDialog "Без времени" control preserves date-only precision
when editing unrelated notes; no synthetic midnight on save.

The higher-court partial-source fallback keeps the prior hearing if the source
temporarily lacks movement information. Date-only today is also counted when
deciding whether a case has a future hearing, preventing erroneous finished
state due solely to a missing clock. Existing synthetic midnight is normalized
only if a matching retained source row confirms an unknown time and no explicit
midnight row exists.

Verification uses actual native SQLite/Qt fixtures and synthetic court cards
only; no live portal requests or filing, no installed-profile migration.
