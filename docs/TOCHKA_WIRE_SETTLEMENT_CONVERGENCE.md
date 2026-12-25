# Offline Tochka fiscal wire + settlement composition

Base e30df0bcf96b270c81360fd36866df28e312514e. Independently selected
fiscal-wire b432b846, settlement d9622213, and dormant credential
preflight f053aca changes only. No wholesale branch merge.

The receipt wire requires paymentLinkId <=45 characters, whereas the old
fixture generated 48. The lab now generates exactly 44 characters and
keeps the existing synthetic prefix and full UUID entropy. Canonical
order creation, tariff snapshot, auth, ledger and existing production
payment gates remain unchanged.

`WireSettlementRehearsal` is an isolated in-memory test composition. It
derives the exact receipt-link body from the server-accepted order rather
than client-priced fields, with strictly synthetic merchant/fiscal values.
The fixture GET operation must match the order, amount, item, SBP and
journal; transaction and approval identities must not change or be
reused across fixture orders. Previous normalized observations are
discarded before processing a new raw response. A CREATED/EXPIRED link
without an approval remains uncredited. Financial readback, even when it
claims a receipt, cannot establish fiscal proof. A separate explicitly
registered synthetic fiscal observation is required; the canonical ledger
and subscription period extension are atomic. Refunds enter review, not
an invented entitlement reversal. No recurring payment, saved method,
provider POST, redirect or webhook authority. Existing 2000 RUB/30-day
order stays 2000 even after a new offer goes into effect; previously paid
time remains intact.

Verification: 52 offline tests (15 settlement, 11 fiscal wire, 6 dormant
probe, 6 wire integration, 14 preflight including unchanged exact unit).
Actual SQLite/Accounts.session; Flask/Werkzeug unavailable and only
unused import stubs were supplied, so HTTP or password/login flows are
not tested. Python import-loader harness used exact blob-matched
read-only source and denied network/process/file writes/non-memory SQL.
Dormant credential tests mocked every credential read/write and TLS
transport; preflight tests used synthetic metadata and exact static unit.
No actual credential, request, real DB, root path or real receipt was
accessed. The dormant diagnostic is NOT invoked by the application.

Remaining gates: durable provider/receipt provenance and identity
mapping, approved actual seller fiscal policy, authenticated separate
fiscal readback semantics, approved test transaction, exact deployment
and rollback, production route design and review. This composition must
not be opened to users or interpreted as bank integration completion.
