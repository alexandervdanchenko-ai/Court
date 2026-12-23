# Personal Windows calendar: integration and native acceptance

Status: source candidate only, including a proposed minimal MainWindow host wiring. The standalone model and judicial projection
have passed synthetic cloud tests. Case routing is tested without Qt. The
ported Qt view and widget have NOT been built, displayed or tested natively
in this personal-edition branch. The current installed program is unchanged.

## Host contract

- Create `CalendarTab(db, open_case, parent)` lazily when the user explicitly
  opens Calendar. It creates its separate local SQLite profile only when
  visible or when an explicitly enabled desktop calendar widget needs it.
- Reuse existing service signals after committed local DB changes by calling
  `mark_dirty` (queued refreshes are coalesced). Explicit committed CasesTab
  edits emit calendarSourceChanged; the optional DeadlinesTab signal does the
  same after direct manual deadline changes. Filtering does not emit it. Do not add a periodic
  monitoring, network, export or calendar timer. The manual refresh reads
  only the existing local database and the personal calendar store.
- `open_case(cid, identity)` must verify
  `exact_case_id(db, str(cid), identity)` again immediately before opening
  the case. Never select by previous row, party name or guessed case number.
  Personal case references are not yet sufficient for exact case opening.
- Offer an optional `DesktopCalendarWidget(tab, db, open_calendar)` only by
  explicit user action. The widget and full tab share their snapshot and
  controller. Closing/hiding/minimizing the widget must not stop existing
  court monitoring, launch a process or open a browser. The widget reads
  and saves only its local position and always-on-top preference.
- Before a data/profile switch or normal app quit, synchronously call
  widget `shutdown()` if it exists, tab `close_calendar()`, dispose of both,
  then replace the host DB/profile. Do not retain the old widget/controller.
  `recheck_profile()` checks the same open local profile plus the existing
  host access callback. Personal edition's existing optional hard lock is
  respected; no commercial account, new license check timer or remote access
  is introduced. Widget visibility is session-only and off at startup.
- Calendar backup/restore is explicit and independent of the main court
  DB backup. Do not claim that backup of the court database includes these
  records, and do not automatically publish any personal events.
- Saved reminder offsets are metadata only. This candidate has no notification
  scheduler, system-calendar synchronization or any external publication.

## Windows packaging prerequisite

Personal branch requirements currently omit the tzdata wheel. Before enabling
the UI in a Windows installer, pin a verified compatible tzdata release and
bundle its zoneinfo data in the frozen artifact, as done in the commercial
candidate. Prove `ZoneInfo("Europe/Moscow")` and an IANA DST zone work in
the actual frozen application when system IANA data is unavailable. Do not
silently substitute UTC for missing timezone data.

## Native gate (not yet run)

Use an isolated Windows profile and synthetic SQLite court/calendar fixtures.
No production DB, live court network, CalDAV, Gist, mobile relay or credentials.

1. Re-run the standalone commercial interaction scenarios from
   `tests/test_ui_internal_calendar.py` against the personal modules; replace
   source monkeypatch target `courtmon.calendar_sync.collect_internal` with
   `courtmon.calendar_projection.collect_internal`. Verify month/week/day
   selection, overlap across hours, civil date-only hearing, overdue/undated
   records, CRUD and cancel/delete/CAS conflicts, DST gaps and repeated hours.
2. Repeat UI tests with 100, 125, 150 and 200 percent Windows scaling at small
   and normal available screens. Check long Russian titles, notes, errors,
   scrolling, date/time compact fields, readable status and all action buttons
   accessible. Verify no forced minimum window beyond available screen.
3. Prove lazy local store creation only on calendar open/widget enable. Open
   exact court row from full calendar and widget; changed/reused case IDs must
   fail closed. Try stale profile and explicit profile switch; old names,
   cached case IDs, notes, tooltips and dialogs must be cleared.
4. Verify widget stays available after main window minimizes to tray, and its
   own hide/minimize/close is independent. Test multi-monitor negative
   coordinates, changed display and optional always-on-top. No extra process,
   monitoring cycles, browser or timer. Measure CPU/memory in idle and after
   repeated show/hide; compare against unchanged personal baseline.
5. Check separate backup creation refuses existing destination, restore asks
   confirmation and creates a rescue copy, wrong/corrupt backup cannot replace
   records; no mutation of the court database. Close/reopen/profile move must
   release SQLite handles on Windows and preserve the local calendar.
6. Verify old personal release can coexist/rollback unaffected. No changes
   to normal monitoring, existing export behavior or main installer identity.

Do not publish or describe a native calendar as ready until these gates pass.
