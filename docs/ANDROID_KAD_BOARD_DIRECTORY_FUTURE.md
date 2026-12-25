# Android Moscow arbitration directory: future typed gate (not enabled)

Base: `747642f45c5e8094e85561da1b216ee8827277e5`; the Windows commercial directory behavior is `6b11818` (`commercial_board_directory_ui.py`, `live_board_directory.py`). Android currently **must not** display a board shortcut on a case or calendar row based on court/room text alone. The fixed official directory is `https://msk.arbitr.ru/node/15971`; it is not a direct room or live queue indicator.

## Why the current UI is blocked

- PC public-detail v5 (`courtmon/public_case_details.py` at personal `498201d`) deliberately excludes KAD from `_source_family`; its current public provenance is MGS/SUDRF only.
- `PersonalCaseDetails` transfers date, time, type, room and roles, not a confirmed KAD appointment key, proceeding identifier, open/removed state or source check provenance. A room on an imported or manually edited record does not verify a KAD appointment.
- `KadManualAdapter` consumes explicit user-supplied captured public card HTML and returns a PARTIAL preview. It is not a verified monitoring observation, and autonomous Android monitoring explicitly does not access KAD.
- Offline/local imported data is not equivalent to a current authenticated live grant; the experimental commercial reader is gated and v3 only.

## Future integration

`FutureKadBoardDirectoryPolicy` is a pure, disconnected contract. A future verified public KAD appointment projection must carry the exact `caseRef`, official card URL, case number, stable appointment key, proceeding ID, source court, exact room, date, known minute-precision time, and explicit OPEN status. Revalidation at user click must prove the same current authenticated public row, not rely on an earlier cached/visual match. The date is today's Moscow local date. The room must appear in the same documented directory allowlist as Windows. The method returns **only** the fixed directory URL (no case data, query, room URL synthesis, fetch, queue/pending count or operator state).

No existing mobile wire schema, data retention rule, user grant, UI entry point or browser launch is changed. No network request is performed. Connection of the future presenter requires a reviewed authenticated source projection (including provenance and expiry), explicit user click, and native device acceptance.
