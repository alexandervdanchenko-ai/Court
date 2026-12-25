# KAD source coverage: ordinary-card evidence gate

Audit base: personal `a0e02ff4fc561172f390a0e3a281c8bcb0e265fc` (tree `57a0a0dad986dd3b8422ad565783e1df400ab8f8`). Read-only structural inspection of the existing historical ordinary-card fixture under tests/data/kad and the synthetic parser fixture. This is not a new portal visit or a verification of current KAD behaviour. No party names, case numbers, document addresses or raw saved HTML are reproduced here.

## Actual structural evidence

| Scope | Existing ordinary-card fixture | Coverage judgement |
|---|---|---|
| Proceedings | Two .js-chrono-item-header nodes with data-id/data-court attributes, no expanded headers, no .b-chrono-item, no .js-chrono-pagination, no #cm-chrono-all | Partial: captured collapsed; absent pager/rows do not mean zero proceedings or zero history |
| Participants | One #gr_case_partps, one tbody, two td for each of plaintiffs/defendants/third/others, three total participant li; no recognized count/pagination/expansion controls in that scope | Unknown: visible entries are observations, not proof of total; neither empty nor complete role list can be asserted |
| Appointments | One .b-instanceAdditional, no .additional-info and no nodes for .b-case-calendar/.calendar-item/.b-calendar-item/.js-calendar-item | Unknown: a visible next date is not a complete list; missing calendar scope cannot certify no appointments |

The expanded historical fixture is a bankruptcy card. It cannot certify ordinary source coverage and cannot establish completeness of nested incoming-document/dispute groups. Synthetic declared manifests in test_kad_mobile_parser_fixture.py verify exact parser output against independently declared fixture facts; they are not source-origin completeness signals. No observed current source marker independently certifies all three scopes.

## Actual parser boundary

- courtmon/kad.py:38–75: EXPAND_JS captures initial headers, expands them, waits for one unchanged nonzero global row count, accumulates outerHTML in a map, enumerates ordinal pagination widgets with max 40 iterations, treats disabled/hidden arrow as terminal. A disappearing/changed pager, lazy inner list, newly appearing header, duplicated row or stable first row can defeat the heuristic. The string comment returned is application's own marker, not a KAD-issued authoritative total.
- courtmon/kad.py:273–284: _with_chrono accepts comment substring plus row class substring as expansion success; then injects into hidden #cm-chrono-all. The initial HTML snapshot is taken before expansion. It does not contain a post-expansion terminal per-proceeding observation.
- courtmon/kad.py:416–465: parse_card sets partial from presence/absence of this comment and a row inside the block. The participant parser is independent. A chronology comment is not a participant/appointment completeness assertion.
- courtmon/arb_participants.py:14–37: selects existing li in known td role classes, optionally falls back to whole soup, skips redacted/missing names and deduplicates role/name/INN only where observed. No verified per-role total, explicit completed empty state or pagination terminal condition.
- courtmon/kad.py:611–643: local calendar combines known dedicated rows, header next and chronology-derived dates. Dedicated rows have no required complete scope or terminal marker, and header next is a scalar. An empty parsed collection is not proof of zero upcoming events. Publication date is not an appointment.
- courtmon/kad_mobile_parser_fixture.py: synthetic explicit coverage only; actual writer and public projection remain dormant, current observation marker protected against stale same-minute desktop success by the audited base. Do not start a production caller using ArbCard.partial or an independently invented completeness flag.

## Acceptance before any production COMPLETE

Use a bounded, separately authorized sanitized browser capture on the same verified official card, then replay it offline. Do not solve CAPTCHA or bypass source protection; if not usable, fail closed. No actual portal call was made for this audit.

1. Proceedings: source-native initial/final scope identity; before/after expanded header inventory with explicit source IDs and courts; stable per-scope page identities/order and explicit observed continuation/terminal state; positively proven empty scope, not lack of nodes. Verify each page and retain row provenance, reject changing identity/schema, duplicate/ambiguous source identity and cap/timeouts. A generated comment alone is insufficient. Determine whether native authoritative cardinality/terminal evidence actually exists; if absent, never mark COMPLETE.
2. Participants: source-native scope and per-role observed pagination/cardinality/terminal or explicit empty signal; redacted rows count as withheld/unknown, not zero; distinguish hidden/lazy controls from true terminal. Capture before/after where actual controls exist. No inference from global chronology success or name counts.
3. Appointment list: authoritative source scope and continuation/terminal/explicit no-appointment state, explicit date/time/room and proceeding identity when supplied, source event identity where exposed; distinguish current/withdrawn/historical/unknown and avoid treating same-day documents as new events. Header scalar next cannot certify the full list. Bankruptcy nested incoming groups require separate evidence and are excluded by this audit.
4. Negative fixtures: collapsed and no pagination; partial timeout after one page; late header; reordered/disappearing pager; wrong card or court; redacted and absent role scope; duplicate/unknown appointment identity; source marker missing; empty appointment list without positive proof; stale same-minute observation. Never produce a fresh complete mobile projection for any of these.
5. Any future classifier must return per-scope partial or unknown unless positive source-native evidence is validated, and overall complete only when all required scopes are proven. No new protocol, production writer, or active mobile API until that evidence is obtained and tested.

**Decision:** no new implementation justified solely from existing historical ordinary card. It proves partial chronology and unknown participants/appointments, not completeness. Keep the fixture writer dormant. The actual next step is obtaining sanitized structural capture with the above positive evidence and regression fixtures; a source classifier with a made-up complete branch would create false assurance.
