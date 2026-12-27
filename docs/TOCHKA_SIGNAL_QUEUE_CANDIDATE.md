# Unmounted payment confirmation scheduling candidate (49406)

Reuses existing durable settlement adapter rather than the older synthetic
inbox worker which required separate fiscal receipt confirmation. No HTTP
route, loop, credential, service, bank request or startup activation is added.
Migration/queue/worker entry points are closed by default. Explicit reviewed
composition must enroll only a known accepted local order (not a callback's
order); a callback after authentication can coalesce a wake-up for that
already enrolled order. No raw callback, receipt or bank data is stored.
The queue leases one order at a time; claims are generation-fenced, retries
are bounded, unknown signals do not create rows, terminal review is not
reopened by duplicate notifications. No cross-database atomicity is claimed.
The payment adapter, not the queue, owns credit and replay authority.
Only exact typed existing ProductionCheckout / SettlementResult are accepted
by the bridge; its receipt_status is intentionally ignored. Generic financial
confirmation failure can indicate contradictory evidence and is sent to review,
not silently retried as normal pending. Only known read timeouts retry.
The actual trusted prepared-order resolver, callback admission, bank-specific
pending classification, periodic polling if callback never arrives, protected
worker startup, migration deployment review and pilot remain unimplemented.
Never operate against live DB or mount the existing WSGI.

Tests: 10 local SQLite synthetic tests with actual temporary files and reopen,
including migration rollback, stale lease, duplicate signal, bounded retries,
and mock-only checkout composition (receipt status not observed, wrong order,
transient/ambiguous results, replay after lost completion). No real transport
or ledger was invoked; mock replay models, but does not independently prove,
the historically tested settlement kernel's idempotence.
