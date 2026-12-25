# P0 security patch composed with the latest buyer and durable fixtures

Parent 422ef3f4dc1c86689e62718b2b8c7a9228797cf8. Select the audit
patch 382cd7d4bd08046d89b32e0b9201bb89d2ef5476 without replacing the
newest buyer. App and strict transport old blobs match this parent's
exact blobs; select audited replacements, its two new tests and audit
doc exactly. The buyer module had changed since the audit base: transfer
only the single nonempty TOCHKA_* environment guard line, preserving
its existing YooKassa boundary and buyer features. Result buyer blob
2ab5a5166ab46bce2b462a37f3046a39c68e1667, not the older audit buyer blob.

The generic probe is disabled and the strict transport independently
rejects unapproved API paths, live writes and bearer-to-public-JWK
misuse. Legacy generic HMAC endpoint now rejects normalized Tochka
before reaching storage; it cannot grant an entitlement even with a
valid legacy HMAC. Synthetic tariff cabinet refuses nonempty TOCHKA_*
environment values at startup before installing its fixture routes.
These are additional hard boundaries; there is still no production
Tochka webhook/checkout or settlement route or live authorization.

Verification: 227/227 distinct native Python test methods and 12/12
standalone Node scenarios passed with actual Flask 3.1.3, Werkzeug 3.1.9,
cryptography 50.0.2 and native SQLite. The prior 216-method suite remains
green plus nine audited P0 methods and two new full-app tests. Actual
Flask test app with synthetic HMAC request variants 'tochka', 'Tochka',
and padded uppercase returns 400 and preserves the prior entitlement
and empty payment ledger. Actual buyer app startup rejects three
synthetic nonempty TOCHKA_* markers, and credential-free fixture buyer
still returns non-payable local reference. No real credentials were
read or passed, no live request/provider network, no production route,
database, service, installer, main, CI, or user disk writes. Network
socket audit denial and exact local Node-only subprocess allowance
remained in the test harness; all SQLite fixtures temporary.

This remains a candidate; independent receipt proof acquisition,
approved fiscal policy, provider idempotency and mapping, production
worker/queue ownership, sandbox acceptance and controlled deployment
are still prerequisites to real payment enablement.
