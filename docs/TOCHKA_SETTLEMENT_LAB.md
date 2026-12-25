# Tochka settlement rehearsal — isolated only

Base: `e30df0bcf96b270c81360fd36866df28e312514e`.

## Concrete integration boundary

- `Storage.create_payment_order` currently freezes the provider as YooKassa. `observe_order_payment` and `apply_order_payment` accept only YooKassa.
- Existing versioned cabinet acknowledgement and provider-provenance stages are deliberately non-creditable, with independent SQLite guards. They must not be bypassed or reclassified as paid.
- Other Work candidate `dbedf5b9482f9e943ef8408ca991bdfc89529e81` exposes a Tochka GET status candidate, not an entitlement or fiscal authority.

This rehearsal adds a separate dormant module. It cannot be used with a file-backed or attached database, a production configuration, or real provider transport. It requires `COURTMON_LICENSE_MODE=development`, `PAYMENT_VERSIONED_TARIFF_SYNTHETIC=1`, `PAYMENT_TOCHKA_SETTLEMENT_LAB=1`, and an authenticated synthetic web account. No application import, route, migration into a real database, payment link, receipt, webhook registration or actual network request is introduced. Existing synthetic guards and production defaults are unchanged.

The independent in-memory mock registries deliberately use normalized fixture fields, not claims about the real bank receipt schema. A quote is frozen to the authoritative version and session, then bound to a new canonical payment order and tariff snapshot. A separate mocked final provider GET and final fiscal lookup must agree with the order identity, subscription, operation, payment, amount, RUB and SBP method; user return, image, externally supplied paid flag and webhook cannot submit payment evidence through the reconcile entry point.

The canonical ledger write, receipt uniqueness and credited_until change share one SQLite transaction. Existing paid periods extend from their actual end, not the current price. Refund/dispute or contradictory terminal state holds the account for review instead of guessing entitlement. A repeated paid observation cannot credit again.

## Verification

15/15 isolated Python 3.12 unittest cases passed against exact existing Storage and Accounts.session SQL (in-memory); host lacks Flask/Werkzeug, so only their unused import surfaces were stubbed. No HTTP, password hashing/login, real database, network or process invocation was exercised. Guard blocked file writes, network/process actions and non-memory SQLite during suite execution. This is not a production or end-to-end bank integration claim.

Still required: merge separately verified transport, signature/readback and fiscal adapters; prove actual bank response fields/receipt semantics; introduce reviewed durable canonical provider identity binding and atomic order/consent/receipt migrations in a separate candidate; review server-side permission and tariff/refund policy; verify in authorized sandbox and protected deployment; obtain explicit approval before any real payment. The mock registry is ephemeral by design and cannot certify restarts or cross-worker durable production settlement.
