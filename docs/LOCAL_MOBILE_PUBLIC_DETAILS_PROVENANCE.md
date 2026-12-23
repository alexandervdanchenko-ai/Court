# Local mobile schema5 public case details: producer provenance gate

This source-only helper does not authorize or perform a network transfer. The
local authenticated/encrypted trusted-device transport must independently
require the user's explicit details grant and validate the nested shape.
Commercial/cloud v3, Telegram, Gist and default local v3/v4 remain unchanged.

## Source audit (stable 211 parser)

- monitor._apply_card builds cases.site_snapshot from card.info, card.parties,
  card.number and card.tabs. It merges older party entries during partial
  loading. record_check marks successful/partial/error and updates last_ok
  on complete checks. Require complete status, consistent timestamps, exact
  normalized case number and no missing-tab marker.
- Only the normal public MOS and SUDRF card sources are eligible after the
  existing official public URL validator. A second restrictive syntax check
  rejects arbitrary paths, unknown sources, parameters and credentials.
  KAD legacy records do not establish equivalent provenance here; no parties
  are fabricated from cases.parties. Neither court count nor participant count
  is limited by the projection.
- SUDRF parser reads role/name columns from public party tabs; MOS parses the
  public card role-labelled party rows. MOS normally has no dedicated party
  tab, so names can be shown but completeness remains false. No guessed totals.
- db.add_event/update_event are parser paths that store name, event_date,
  event_time and place; result also includes note and basis, so it must never
  be read by the details producer. Match a unique nonremoved/nonmissing
  public event to the stored nearest hearing. Do not use unrelated calendar
  entries or fill a manually entered date without a matching source event.
  Unknown time remains null even if legacy next_hearing uses synthetic 00:00.
- Only exact plaintiff/defendant role labels (including co/administrative
  roles) are projected. Known non-target roles are omitted. Redacted names,
  contacts, account values, suspicious metadata, controls and duplicate
  ambiguities do not create complete participant lists. No raw site_snapshot,
  case notes, client contacts, settings, documents or archive paths are output.

## Schema

Nested details has hearing_type (hearing/preliminary/conversation/interview/
preparation/unknown), hearing_date and hearing_time (ISO date/HH:MM or null),
room, plaintiffs, defendants, participants_complete. Existing top-level v4
public_url/uid/case_ref/number/court_name/instance/next_hearing stay unchanged.
No optional totals without actually verified counts. The caller enforces the
aggregate envelope size; individual field length checks are safety bounds, not
a per-case or per-court limit.

Legacy parser snapshots are ordinary local SQLite data, not cryptographically
signed or explicitly URL-bound. This is conservative provenance filtering of
the normal, reviewed read-only source, not proof against malicious DB edits
or manual source reassignment. Unsupported/mismatching/failed sources yield
unavailable nested details. The device UI should represent unavailable values
honestly, not treat unknown fields as a known empty list. No real records,
credentials, device pairing, traffic or file access were exercised in tests.

Native Windows Python 3.12: nine pure synthetic tests passed, including
1500 parties, known/unknown hearing types, unknown time, ambiguous/removed
events, mismatched/partial sources, unsafe official-looking URLs, redaction,
contacts and no private extras.
