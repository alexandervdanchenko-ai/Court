# Signed durable webhook inbox to durable settlement (synthetic only)

Base 4233bbfd1113a1cfbc3e287ab4edb5b052109930, keeping exact strict
transport contract blob 2f454ee90461e1a011e3129c9051646a841f0e78.
Selectively add only durable settlement's three new files from 2799f4cb,
the signed/keyring fixture dependency and its tests from bb40a068,
and the three exact durable inbox files from bb40a068. The old transport
contract and old contract tests are NOT imported or used to override
the newer strict base.

The delivery boundary: direct fixture WSGI verifies synthetic RS256,
immutable order and approved key; accepts/ACKs only after durable inbox
commit. No raw claims are saved. The worker takes only a pinned synthetic
inbox, an isolated durable settlement object and the authenticated
synthetic owner's token, validates the exact canonical order, customer/
merchant, amount, operation and immutable business ref against the
persisted mock create. Wire identity literals are mapped only to the
known synthetic registry literals; none are real business credentials.
No webhook status, normalized candidate, payment or receipt flags are
accepted as financial/fiscal proof.

The inbox claim is generation/lease/token fenced before settlement.
The worker independently reads the durable typed bank observation and
separate typed final fiscal receipt registry, exactly as durable
settlement does. A known pending/unavailable proof retries with bounded
backoff; a disputed, refunded, contradictory or invalid proof enters
review. Credit is exactly once in the canonical ledger transaction,
not in the inbox. Inbox completion is CAS-fenced, after settlement.
A crash before ledger commit rolls back; a crash after ledger commit
before inbox completion is retried and sees the exact existing credit.
No cross-database atomicity is claimed: a lease may expire during the
independently authorized ledger transaction, but stale completion cannot
complete a newer lease. Review holds are explicit, not infinite automatic
retries. No callback from the bank is simulated except in-process signed
fixture WSGI; poll fallback uses the same typed proof.

Verification: 64/64 actual Python/Linux tests (16 durable settlement,
17 RSA/WSGI fixture, 20 inbox, 11 new worker). Includes real generated
ephemeral RSA signing/verification, separate SQLite files; actual fork exit
after ledger commit/before finish, retry after commit loss, crash before
settlement, two workers racing, stale claim and dirty replay, wrong
account/order/amount/operation, unregistered/mismatched receipt, forged
signed status with missing independent evidence, polling fallback and
refund/dispute review. Existing 117 transport/fiscal tests were previously
run on the strict base; this run does not re-count them. Exact Accounts
and Storage with unused Flask/Werkzeug import stubs; no login/HTTP service.
Audit harness blocks sockets, external process calls, and all nonfixture
DB/file writes. Test fixture files deleted. No live provider API, actual
credential, real DB, production schema/routes/jobs, VPS service,
install/main or real payment.

Remaining release blockers: actual authenticated provider operation and
independent fiscal receipt acquisition; explicit actual merchant policy,
server-side worker authority independent of a browser session,
production durable multi-order inbox, resilient job ownership/recovery,
real provider idempotency/retrieval semantics, deployment/rollback,
approved test transaction and production reviews. This module is a
synthetic direct composition, not a production callback receiver or
payment enablement.
