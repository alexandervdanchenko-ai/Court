# Commercial device classes and local pairing

## Confirmed account rule

* One commercial account has one active desktop installation lease at a time, one 7-day trial, a 2,000 RUB / 30-day subscription, and no case-count restriction. A phone pairing is **not another desktop seat**.
* A second desktop login may wait until the old desktop acknowledges release or its previously signed offline lease expires. New login does not shorten the old offline lease. Revoked sessions cannot obtain new leases.
* Mobile and desktop publisher sync credentials are scoped; they cannot authorize desktop login/lease/release, payment, account cabinet, paid operations, MCP, submissions or commands. Mobile read access and publisher grants can be revoked without canceling the desktop subscription.

## Existing gated cloud-relay protocol (not the future local pairing rule)

The experimental server relay is disabled by default. Its legacy SQL constraint `UNIQUE(account_id, scope)` and issuance logic allow only one token per purpose, so a new phone pairing replaces its previous read token. This is **not a decision on the number of permitted phones**. Android and iPhone may potentially coexist under one subscription; their number remains unspecified. Do not silently extend or enforce a cap in local trusted-device discovery or redesign the inactive cloud protocol without a product decision.

Experimental relay credentials remain bound to the authorizing active desktop session: a new desktop login, account password reset, or expired/blocked subscription prevents relay access. Re-pair from the active desktop after a safe PC transfer. Revoking the phone independently leaves the desktop lease and publisher unaffected; revoking the publisher independently leaves the phone's latest authorized read access unaffected. This access only covers encrypted snapshots; the relay is not being enabled by these tests.

## Local Wi-Fi pairing requirements

Explicit first pairing with the intended peer, then automatic discovery and re-sync among already trusted devices in the same network. Discovery is not authorization: authenticate both peers, use encryption before transferring the monitored public case-link list or any selected public details, and retain scoped device-specific grants securely. Do not send raw desktop account bearers or signed desktop leases to phones, expose links or identifiers in discovery announcements, publish a relay, or forward court documents, accounts/passwords or private notes. Revoke an individual device without revoking the desktop lease. Preserve last successful data offline. Optional direct mobile polling of public links is independent of PC availability and bounded by OS background/network policy. Implementation and native-device acceptance remain separate tasks.

## Verification

Synthetic Windows server Flask/SQLite regression tests, desktop signed-permit checks and token-scope tests are tracked separately; no real accounts, court data, payment, external relay, network or production installation were used. The tests do not constitute a real Android+iPhone local-network or end-to-end synchronization acceptance.