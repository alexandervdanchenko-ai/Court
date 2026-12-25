# Durable synthetic Tochka acceptance

Parent b1ca13c488bff5556f8ae514b1be33a0a7bf9f50. Additive, explicit
development-only candidate. Existing memory-only lab and all application
entry points stay untouched. Requires PAYMENT_TOCHKA_DURABLE_LAB=1 and
PAYMENT_VERSIONED_TARIFF_SYNTHETIC=1 and development mode. Creates an exact
private /tmp/cm-tochka-synthetic-* fixture; reopens by device/inode,
private mode, nonce marker, exact path and SQLite mode=rw. No existing DB
initialization and no arbitrary backing DB. Threads/processes reopen
separate pinned connections and use BEGIN IMMEDIATE with a 250ms busy
timeout. The fixture API is not a production or HTTP API.

Persistent quote, consent snapshot, canonical manual payment order,
account/firm, customer/merchant, business reference, operation, payment,
approval and receipt associations. The mock provider's independent
commit models an ambiguous create: retries look up the exact saved
business reference before creating, preserving one operation after a
crash. This is a mock of the provider boundary, **not** evidence that the
actual bank offers exactly-once create/idempotency/retrieval semantics.

The mock GET and independent typed receipt registry do not consume
client evidence or wire receipt flags; actual fiscal proof acquisition
remains a separate task. Credit uses the exact Storage canonical ledger
and receipt association in one transaction. Duplicate unique identities
rollback, old paid time and tariff snapshot survive restart, no automatic
debits or saved methods. Expiration can close only a provably uncreated
fixture order; ambiguous created operations must be reconciled, late
approval enters review. Refunds/disputes preserve existing paid time
and enter review; no automatic refund/reversal.

16/16 native Linux/Python SQLite synthetic tests passed: actual fork
exit after independent provider create and abrupt exit after uncommitted
ledger write; two connections race create and credit; bounded contention;
crash before/after quote acceptance, bind and settlement; restart replay;
old 2,000/30-day quote; wrong account, merchant, amount, source and revoked
session; duplicate payment/approval/receipt; expiry; refund/dispute;
pinned fixture and extra DB rejection. Exact base Accounts.session and
Storage are used; Flask/Werkzeug unavailable and unused import-only
stubs were supplied, so no HTTP, login or password hashing validation.
Audit harness blocked sockets/external processes and nonfixture DB and
file writes. All successful run fixture directories were removed. The
first harness hit URI-path guard before tests; 12 precisely identified
empty synthetic DB directories from that run were verified by marker and
removed.

No live bank call, secret, production DB, app route, VPS setup, active
license or real payment. The mock registry shares the isolated fixture DB
with separate transactions; it does not simulate remote service outages,
network uncertainty, actual fiscal service or distributed two-phase
commit. Independent live/sandbox provider semantics, approved fiscal
policy, durable migrations, deployment review and real acceptance remain
gates before any commercial opening.
