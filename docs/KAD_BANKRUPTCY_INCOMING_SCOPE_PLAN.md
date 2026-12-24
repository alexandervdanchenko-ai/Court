# KAD bankruptcy incoming-document scope — P1 contract only

Source guidance: [KAD public help](https://kad.arbitr.ru/Help) and [Arbitration Court of Yaroslavl region, KAD instructions](https://yaroslavl.arbitr.ru/about/IS/kartoteka), linked seven-page bankruptcy-search PDF, figures 4–7. The instructions describe selecting a party in a separate bankruptcy view and opening each incoming document's history. They do not establish DOM selectors, a machine-readable identity contract or a complete-unfiltered enumeration protocol.

## Current gap

Ordinary chronology in courtmon/kad.py enumerates proceedings/pages but has no explicit parent incoming-document scope. A legacy dispute key based on subtype and name can merge separate claims by the same party; the generic event fingerprint omits stable incoming/proceeding/event IDs, and a single foreign key in the act registry cannot represent an act shared by different filings. Treat these legacy groupings as hypotheses, not official identities.

## New pure helper

courtmon/kad_bankruptcy_scope.py accepts an **already extracted and validated upstream observation**, not HTML, URLs, credentials or arbitrary portal actions. No current callers use it. It cannot certify that a real KAD page supports this abstract contract. Inputs:

- Expected case card ID and canonical case number (verified separately against source before parsing).
- Observation envelope: matching card_id, number; coverage all/filtered/partial; complete boolean only after verified exhaustive pagination; optional explicit_empty true only when the source explicitly confirms zero incoming documents. No empty/error/challenge/filtered response may claim complete.
- Each filing: incoming_id actually observed in source, participant_ids explicitly connected to the incoming filing, optional subject, events array, events_complete only when its child chronology was exhausted. A duplicate page may repeat the same filing and same event without creating duplicates. Distinct incoming IDs are never merged by party, title, amount or date.
- Each nested event: explicit instance_id and event_id; optional incoming_id must match its parent scope; optional kind, subject, event_date, hearing_date, hearing_time and room; explicit act_ids list (may be empty). Date and clock have already been normalized without inference; publication date is not hearing date. An act can be linked to many incoming filings, including different instances.
- Output immutable tuples keyed by (case, incoming, instance, event). Conflicting duplicates fail closed, no arbitrary winning row. Previous same-case records absent in a new observation are retained but observed=false even if the latest enumeration is complete. A wrong case or invalid response cannot overwrite data. Filtered results may contribute observed facts but cannot claim full coverage. Client marking is exact membership in **explicitly selected** source participant IDs, never inferred from names, all parties or substrings. An empty selection marks none.

This is not a storage migration. No existing source IDs, court action, parser, calendar, act download, AI call, background search or on-disk database behavior is changed. No actual user records are part of the fixtures.

## Required next gate (blocked until source markup verified)

1. In a separate authorized public browser workspace, obtain sanitized snapshots of the regular and bankruptcy views, unfiltered and single-person selections, an actual incoming document with nested events including appointment/adjournment/result, pagination and explicit empty/error states. Do not solve/bypass CAPTCHA, open private materials, use real credentials, trigger operator actions, or collect unrelated records. If unfiltered view is unavailable, state that completeness cannot be proven.
2. Verify actual incoming/document/instance/event IDs and stable scope across pages, repeated checks and instances. Capture proven positive and negative fixtures including same creditor/type/date with two different incoming documents; distinct persons with identical display names; one shared act across two parents; nested pagination, wrong case or redirect, partial loading, hidden/click-required elements, absent date/time/room. Use only actual stable IDs; if no identity contract exists, mark unresolved instead of deriving one from text.
3. Build a bounded adapter from the proven DOM with explicit coverage and cancellation/backoff, no new privileged network routes. Integrate with additive, recoverable storage (separate many-to-many act/filing/event edges), keep legacy rows and paths, reconcile only on proven correspondence. Separate confirmed source identity from UI grouping of simultaneous same-room hearings; different incoming IDs remain separate questions even when same slot. Never infer cancellation from missing rows. Only selected local client IDs mark client involvement; keep full dispute graph.
4. Native synthetic migration/rollback, ordinary KAD no-regression, complete and partial snapshots, identity conflicts and calendar display. Test actual authorized public markup before any live feature activation. No full coverage claim before these gates.
