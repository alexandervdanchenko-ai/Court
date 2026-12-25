# Additive versioned-tariff migration, immutable snapshot and fiscal linkage

Base exact `bc269f7f51365ee9ac8e9ec55641228c4fdb31f2` (1017
raw, parent f50f), prior synthetic owner/notice/quote authority lab.
This is source-only migration candidate, no VPS deployment, no actual
price switch, no real order/charge/receipt/license or staff write route.

## Database shape and compatibility

Existing `Storage.connect` serializes additive migration in its
existing BEGIN IMMEDIATE startup transaction. New module
`server/admincenter/versioned_tariff.py` installs two tables and a
validated read view (plus append/immutability triggers):

- `tariff_price_versions`: integer minor RUB, fixed 30 days,
  immutable fiscal policy ID reference, canonical UTC published/effective
  timestamps. Strict increasing version/effective dates. Refuse
  retrospective insert that would reinterpret an existing snapshot.
- `payment_order_tariff_snapshots`: one immutable row per order,
  separate exact version id, firm/provider/shop, amount_minor, currency,
  period, policy_id, acceptance timestamp, unique consent digest.
  Existing payment_orders price/period/identity are immutable once
  bound; payment observation/status/refund/credit fields remain mutable
  only under existing verified transaction. UPDATE/DELETE/REPLACE
  of snapshot or bound order terms denied, including replacement
  with same ID. Legacy unversioned order rows are **never** rewritten,
  backfilled, assigned a guessed version or repriced.
- `valid_versioned_order_tariffs`: exact join and rechecks, including
  version in effect at accepted_at and exact canonical decimal text
  matching order amount represented as integer kopecks, currency,
  period, provider, shop, firm, no-save, manual, and immutable policy.
  Present-but-invalid snapshot must **not** silently fall back to
  interpretation as legacy 2000.

Schema installation is additive, no tariff versions seeded, no actual
price enabled. Refuse mismatched existing table/view/trigger definition
and roll back migration transaction; preserve existing legacy rows.
Migration/restart and corrupt preexisting schema tested in temporary
SQLite, no real DB. This is not a malicious-DB-admin tamper-proof
journal; triggers protect ordinary writes and view independently
checks binding; external attacker controlling DB file/schema requires
independent tamper/backup review. Future deployment requires consistent
backup/rollback test and allowlisted runtime package including the new
module; never install this candidate over the existing VPS state
without those gates. Old source cannot be assumed safe downgrade after
actual versioned orders exist.

## Writer disabled by default; no new API

The synthetic selection is enabled **only** by
`COURTMON_LICENSE_MODE=development` (explicit) and
`PAYMENT_VERSIONED_TARIFF_SYNTHETIC=1`; the licensing-only production
preflight forbids PAYMENT_ variables. Never configure this flag on VPS.
No route calls `publish_synthetic_version` or provides
`SyntheticTariffSelection`: only isolated fixture tests.
The fixture publication method is not an owner API or notice mechanism.
It accepts explicit synthetic test policy IDs, amount/version/effective
date and rejects conflicting duplicates / retroactive schedule. The
previous owner/MFA/notice/quote test-only lab is unchanged; future
production command and actual consent binding must integrate those
invariants before any actual enabled write path. Do not treat caller-
supplied digest as real legal acceptance; this stage only preserves a
trusted fixture's supplied binding.

Existing Storage.create_payment_order gains optional internal
`tariff_selection`: new versioned rows require synthetic gate and
existing personal/single-pending/rate limits. Exact current version,
price/policy and synthetic consent snapshot inserted with actual
payment_orders row in the same write transaction. Any failure rolls
back both; identical retry returns exact same immutable existing
order, even after date/price change. A legacy order cannot gain a
new snapshot retrospectively; default callers cannot silently create
or retry a versioned order. A bound versioned observation additionally
requires explicit synthetic gate and provider payload test=true before
existing payment identity, amount/currency, SBP, refund and atomic
credit checks. No actual provider integration, and the production
fiscal gate remains unchanged. This test credit is only a local
fixture simulation, never a real payment or entitlement.

## Fiscal proof

Prior C908 strict full-sale predicate remains explicit development /
synthetic test, one own read transaction, identical provider/merchant/
order/payment IDs (including existing operation_id==payment_id
restriction), paid/succeeded/SBP, exact matching payment ledger,
RUB, manual/no-save, 30 days, zero refund, no order/firm review hold,
exact credited_until and independently registered receipt with matching
immutable expectation. Legacy orders lacking a snapshot must be
**exact** original 2000.00/30 days; unknown legacy price does not become
proof. For a known versioned snapshot, exact immutable price, currency,
period and policy_id replace the fixed-price constant inside the same
snapshot transaction; mismatched policy cannot be staged/reconciled.
Any invalid snapshot or disabled synthetic gate refuses proof, and
existing receipt identity/operational restrictions are not weakened.
This is not a real receipt authority. Точка operationId/paymentId/
transactionId split and actual cashbox evidence remain separate
reviewed work; no aliases introduced.

## Owner aggregate

Previous owner summary filtered only 2000 and multiplied count*2000.
The new query keeps all previous owner/ledger/provider/status/refund/
month/linkage filters. Truly unversioned historical exact 2000 rows
sum as 200000 minor. New variable amounts contribute only with the
explicit synthetic gate and independently validated snapshot, using
integer minor sum. Unknown prices, absent or invalid snapshot, missing
or mismatched ledger, pending/refunded/held rows excluded; presence of
corrupt 2000 snapshot does not fall back to legacy. No support finance
access. This is confirmed credit amount, not tax/net/turnover, not
receipt registration or proof of historical payment method. Original
whole-ruble API dict and values unchanged while disabled. Enabled
fixture exposes exact integer `confirmed_unrefunded_minor`, and
whole integer rubles or exact 2-decimal text for fractional sums.
Read-only staff page must use minor integer for precise ₽ display;
no float or approximate rounding. User-visible actual new price is
not enabled anywhere.

## Remaining gates

Canonical owner proposal/confirmation, future-effective schedule,
notification policy/evidence and explicit exact quote authorization;
real desktop/web origin/CSRF/session binding; legacy-client compatibility,
manual SBP no auto-renew route, public checkout and new notification
worker; legal/merchant/cashbox policy and authoritative bank/receipt
verification; independent backup/restore, safe deployment, multi-process
and crash acceptance. Only then consider real tariff enablement in an
independent reviewed change. Current server and 2000 RUB remain unchanged.

## Native evidence

Unprivileged Linux: 45 unique exact unittest passed (13 new migration/
mixed-price tests, 8 previous full-sale, 11 prior fiscal ledger, 13
previous owner/notice/quote authority); 0 skipped. The two changed
final read-only rendering/order-preservation cases were rerun and passed,
including actual GET /staff with synthetic MFA session cookie:
`6 500,37 ₽` enabled fixture versus unchanged `2 000 ₽` legacy output.
No socket connect/connect_ex/bind/listen/DNS. Real migration of old
source-shaped DB, unchanged rows after restart, invalid schema rollback,
same-order parallel replay, duplicate consent and pending protection,
full-sale version-linked policy, stale/refund/corrupt snapshot deny.
No real bank calls, receipts, production activation or VPS.
Legacy staff pytest exact regression is a separate targeted Windows
fixture because the trusted Linux environment has no pytest.
