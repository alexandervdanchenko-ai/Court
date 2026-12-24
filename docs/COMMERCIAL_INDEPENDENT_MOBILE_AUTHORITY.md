# Dormant independent phone authority — source/test only

Baseline 90923f (explicit desktop transfer). The current experimental personal_relay
is disabled and remains untouched; its mobile_read token references the previous
desktop session, so confirmed PC transfer still interrupts that retired mechanism.
No token rebinding, new public routes, relay/node permissions, credentials, actual
service, mobile build, or production schema installation in this increment.

## Contract

The future phone is **one independent slot per personal account** (the approved
one-PC + phone model), not a second Windows/Mac desktop lease. Mobile authority
uses stable account_id and its current firm, independent of desktop tokens once
paired. Web login is only the authority to begin an explicit, fresh pairing.
No authorizing or auto-pairing from an existing legacy relay token. An ordinary
browser logout cancels pending offers from that web session, not a completed phone.
Desktop logout, revocation, explicit transfer and the old signed 72h desktop lease
barrier do not touch the new completed phone session. The session itself has a
30-day expiry, active subscription/review check and exact device identifier. No
offline paid permit, no automatic renewal or background re-pairing is granted.

A fresh explicit consent creates one short-lived (5 minutes) high-entropy
device-bound offer, stored as a hash; only its exact device may consume it once,
under the same write transaction as session creation. The initiating live web
session must remain valid. One pending offer per account. A different live phone
requires a separate literal replacement confirmation; the old phone remains
valid until successful consumption. The offer snapshots the old mobile token
hash; a revoke/re-pair/reset while it waits cannot silently resurrect a phone.
The mobile bearer is a distinct token family, stored only by SHA-256, with no
desktop, payment, node, journal, or remote command authority. Wrong-device
bearers are rejected. Web account-owner explicit phone revoke and exact phone
logout cancel that authority and pending offers, even if its subscription lapsed
(revocation uses live web auth, not a paid lease). Account block/payment review
denies phone authorization. Account password reset removes paired and pending
authority atomically with the existing password_hash update and desktop/web
revocation, through the additive trigger; account delete uses FK cascade.
Never use a stale identity for data access: reauthorize under the same admitted
transaction immediately before any new protected operation.

## Integration gates

The module is dormant: no import/route/config in create_app, constructor
enabled=False denies before DB access. Only the isolated tests explicitly
instantiate enabled=True and create its additive schema. Exact table/trigger
definitions are checked; a partial/changed schema fails closed instead of
silently resurrecting tokens. Before any real migration, require backup/restore
rehearsal, verified server schema/version and migration transaction, and separate
authorization for deployment; do not activate the existing experimental relay.

Future UI and transport: pair a new phone only after explicit user consent,
validate device identity with challenge confirmation, handle independent phone
replacement/revocation and expiry in account UI, protect secrets in Android
Keystore/iOS Keychain. No token in URLs/logs/account page or external traces;
deliver the one-use offer securely; rate-limit both issuance and completion,
use TLS, CSRF/session binding, input limits and audit events without raw secrets.
No device list or account identity exposed to arbitrary bearer. Independently
authorize encrypted account-level case-list sync, with a stable resource/node
identity and explicit end-to-end key/data migration from the old PC. Preserve
legacy ciphertext and node ownership until proven/pairing authorized; don't
rebind tokens, bypass old parent revocation or silently copy private case data.
Real cross-device acceptance (PC A + phone, transfer PC B while A drains,
phone revoke/reset/expiry/payment review, two phones competing, account
isolation, offline checks defined) and independent mobile session transport
remain prerequisites to commercial release. This is data-layer source and
synthetic verification only, not a deployed mobile account service.
