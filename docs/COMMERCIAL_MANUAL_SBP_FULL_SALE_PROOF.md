# Synthetic manual SBP full-sale evidence gate

Base `a6774b9bc8941886fd739aa104d12889e1f9d918`, tree
`8ea53def6626fd3d559d643eb49fb177cfe1af0b`. This is a read-only
development fixture proof, not a payment provider, fiscal policy, license
authority or production activation.

The personal tariff stays 2,000 RUB per 30 days, 7-day trial without card.
Actual synthetic account registration confirms the trial duration. The
existing payment order and receipt ledgers deliberately represent separate
observations; a receipt alone or a paid event alone is not combined
evidence. Historical manual payment rows do not persist authenticated
method or test/live provenance; the new proof therefore requires explicit
trusted normalized synthetic evidence for both, and never accepts raw
callback data or infers payment from a manual license extension.

`FiscalLedger.manual_sbp_sale_proven` requires:
- explicit development environment and separately admitted synthetic ledger;
- exact provider, merchant, order, original payment/operation, amount and
  currency, test environment, succeeded/paid, method SBP, no refund;
- a personal manually paid order for 2,000 RUB/30 days, no saved payment
  method, exact immutable linked credit in the payment ledger, no recorded
  refund and no unresolved account review (including another order);
- exact independently registered full-sale receipt for the same immutable
  identity and synthetic fiscal policy.

The predicate reads a single transaction snapshot and writes nothing. It
does not extend or revoke entitlement, decide when licenses should be
delivered, create a receipt, send an invoice or contact any provider. A
legal fiscal policy may validly require separate advance/settlement receipts
or registered refund operations; one full-sale receipt is only this fixture's
scope and does not establish a universally sufficient legal scheme.
A resolved hold cannot make a refunded order an unrefunded full sale.

## Native synthetic proof

Linux uid1000; exact 46-file source subset by commit/raw Git blobs verified
before/after. **36 exact unittest tests passed, zero skipped:** 8 new
combined-evidence tests, 11 fiscal ledger, 11 Robokassa contract and 6
checkout fixture. Tested both callback/receipt orderings, replay/idempotence,
manual extension alone, mismatched order/merchant/provider/amount/method/
test/status/credit, pending and failed receipts, partial/full refunds, hold
resolution, separate unresolved account hold, alternate synthetic provider
row binding, explicit production/missing environment denial and no write.
No real QR, payment account, receipt, key, credential or network request.

- Final native log SHA-256:
  `1eaa4b53688ebce8af4d2c8da9388b5f80a824bed1f9e3b8d21dc5c07cb60d4d`.
- Changed fiscal ledger blob:
  `164796d5425efbc969e5630dfbfb20b069f0cc0c`.
- New combined proof test blob:
  `ad9fa4e4b8f2e5481a6866f429a88a31b1c60f2f`.

## Provider onboarding acceptance (pending written terms and approval)

Manual monthly SBP QR on desktop only; no card requirement during trial or
automatic renewal assumed. Require verified bank/seller agreement, legal
fiscal policy, explicit merchant/test/production separation and authenticated
provider source for exact dynamic QR/order. Callback must be independently
confirmed with authenticated provider status, immutable order/payment identity,
currency/amount, method and environment; replay and reconciliation must not
repeat credit. Pending/canceled, mismatched or ambiguous events remain
unconfirmed. Actual fiscal receipt registration must be checked independently
of payment; establish number/type of documents, fiscal IDs and per-refund
operation IDs before implementation. A business-policy decision is required
for license issuance and exceptions, refunds, receipt failures and fiscal
settlement; this fixture does not make that decision.

Written bank response, merchant connection, cashier/OFD terms, actual SBP QR,
sandbox authentication and receipt/refund verification are not available in
this proof. Production payment creation remains disabled. No provider
connection or contract has been authorized by approving an information query.
