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
not silently retried as normal pending. Only known read timeouts and the separately classified clean CREATED status retry.
The actual trusted prepared-order resolver, bank-specific
periodic worker scheduling and protected
worker startup, migration deployment review and pilot remain unimplemented.
Never operate against live DB or mount the existing WSGI.

Tests: 10 local SQLite synthetic tests plus 4 pure pending classification tests with actual temporary files and reopen,
including migration rollback, stale lease, duplicate signal, bounded retries,
and mock-only checkout composition (receipt status not observed, wrong order,
transient/ambiguous results, replay after lost completion). No real transport
or ledger was invoked; mock replay models, but does not independently prove,
the historically tested settlement kernel's idempotence. The clean CREATED classifier uses exact order identity and amount, empty event list, absence of payment/transaction/refund fields, SBP-compatible method, no preauthorization and valid timestamp. The independently authenticated adapter surfaces a fixed pending code only for that case; other pending-like or contradictory results remain review. Real production adapter end-to-end rerun remains future acceptance.

Callback bridge addition: `tochka_signal_callback.accept_bound_notice` stays unmounted and default closed. It resolves a caller-selected local canonical order through a trusted internal resolver, reuses the established signature/identity verifier, validates the coalescing digest, and only queues an existing known order. Non-payment or review notices return a manual review disposition without credit; no automatic refund action. Signature verifier itself is historical existing evidence; five new mock-verifier/real in-memory SQLite glue scenarios passed, including disabled, ordinary/replay, wrong local binding, rejected or non-payment hint, and unknown order. Neither real signature keys, actual bank, HTTP, nor settlement were used.

Fallback addition: `tochka_expired_signal_scan.admit_expired_bound_orders` is one bounded, closed-by-default selection/admission pass using the same canonical SQLite reservation connection and schema checks. It only considers operation-bound existing unresolved orders with matching accepted terms and persisted validated link whose local expiry has arrived. Local expiry is NOT a bank financial cutoff: a late paid order must still be independently confirmed/settled; review and done queue rows remain untouched and review remains an explicit operational follow-up. No new payment or provider request; no timer, route, or actual scheduler activated. Five new synthetic tests use a mocked canonical reservation boundary with actual SQLite query and temporary-file reopen; do not claim exact canonical trigger migration/integration acceptance. Scheduler start/stop, recurring interval, processing of review holds and actual financial adapter composition remain release gates. No bank expiry policy was invented.
