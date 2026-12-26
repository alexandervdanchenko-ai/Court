# CourtMonitor: controlled Tochka production enablement (not enabled)

Current account/staff stage: a31623daed85bd274fdb4852e2ec28bd8fd7daf7.
Its existing WSGI endpoint allowlist and preflight reject payment provider
environment variables and routes. Retain them: do not simply set a live
payment flag or put bank credentials into that process. The payment source
union is dormant and the new composition uses only canned fixture responses.
No fixture can issue a real entitlement or prove a registered receipt.

## Exact documented payment contract

- One-time manual SBP, not recurring bank debit. Official product URL
  [Create Payment Operation With Receipt](https://developers.tochka.com/docs/tochka-api/api/create-payment-operation-with-receipt-acquiring-v-1-0-payments-with-receipt-post)
  documents POST `/acquiring/v1.0/payments_with_receipt` on
  `https://enter.tochka.com/uapi`. Merchant/customer, immutable unique
  paymentLinkId, positive exact ruble amount, purpose, SBP only, no card
  storage or two-stage authorization; pass buyer email and one service
  item with approved tax, VAT and payment method/object. Bank handles
  cash receipt issuance; CourtMonitor does not retrieve/poll receipt data,
  assert independent receipt issuance, or gate entitlement on receipt state.
- Official [Get Operation Info](https://developers.tochka.com/docs/tochka-api/api/get-payment-operation-info-acquiring-v-1-0-payments-operation-id-get):
  independently authenticated GET `/acquiring/v1.0/payments/{operationId}`.
  Validate one operation, exact identities, amount and implicit RUB; any
  contradictory fields hold for review. Before displaying the link, GET
  must corroborate its exact URL, status CREATED, no approval/refund
  rows and known customer/merchant/order. Merchant and order may be optional
  in both wire schemas: require matching evidence in at least one of the
  bound responses, never fill these fields from a guess.
- Actual paymentType SBP (separate from offered paymentMode) and APPROVED,
  one matching full approval, stable payment/transaction IDs, no refund
  or contradictory status are required for new 30-day credit. No duplicate
  credit on repeat observations, no automatic refund, renewals manual.
- Unique paymentLinkId is not documented as a retry/idempotency token.
  A timeout or ambiguous result is held; never perform a second automatic POST.
  Link readback limited to the current authenticated browser account, not
  another account or desktop bearer. App expiry from committed claim time
  plus requested TTL; optional missing bank TTL is not asserted as proof of
  bank-side expiry. An accepted real payment must still be reconciled.
- Public docs assets confirming exact request/response field requirements:
  [create schema](https://developers.tochka.com/assets/js/c3304cb1.32269419.js),
  [GET schema](https://developers.tochka.com/assets/js/fdd921da.92e5dfa8.js).
  These are published documentation assets, not bank API calls. Their
  payment-link examples use placeholder domains; do not approve those,
  infer an actual payment host or use wildcards.

## Owner-controlled configuration before a pilot

1. Confirm seller agency identity (INN/KPP), agency Business customer code,
   single registered Internet acquiring merchant ID and exact courtmonitor.ru
   merchant profile. SBP and Tochka digital cashier previously observed,
   recheck via the reviewed read-only transport after rotation. Never use an
   individual's customer code. Obtain exact allowed payment-page HTTPS origin
   from authenticated bank merchant configuration or official provider
   confirmation; a complete private buyer/payment URL is not needed.
2. Approve current offer and tariff version, amount 200,000 kopeks (2,000 RUB)
   for 30-day service access, seven-day no-card trial, immediate first paid
   access and manual renewal only. Keep prior accepted order prices, terms
   digest, consent and tariff version immutable. Confirm actual seller,
   support/refund policy and personal-data terms. Confirm accountant's tax
   and receipt classification for this service: stated UСН income, no VAT,
   requested full payment, service item. Use bank's documented
   `usn_income`, `none`, `full_payment`, `service` only with approved
   policy metadata; this document does not establish a legal conclusion.
   No automatic refunds; support handles any return separately.
3. Revoke the previously chat-exposed temporary JWT in the owner's authenticated
   bank UI; create a fresh scoped JWT, only requisites/customer and acquiring
   read/create scopes (`ReadCustomerData`, `ReadAcquiringData`,
   `MakeAcquiringOperation`). Do not enable outgoing payment creation/signing,
   bank balance/statements or other unrelated scopes. If optional callback
   administration is later used, separately review `ManageWebhookData`;
   callback body is not entitlement authority. Independent authenticated GET
   is sufficient for financial confirmation.
4. Owner directly provisions the new JWT into an approved protected VPS
   credential input (no chat, command-line argument, terminal history, GitHub,
   desktop, screenshots or assistant-visible value). Use a separate reviewed
   payment service identity and systemd credential `tochka-jwt` with
   least-privilege filesystem access and protected backups. No plaintext
   environment or logs; remove any old staging copy only via approved scoped
   secret rotation. Current account-only WSGI service must not receive it.
5. The non-secret metadata inspector accepts exact keys:
   enabled=false, api_base, customer_code, merchant_id, seller_inn, seller_kpp,
   policy_id, policy_evidence_digest, terms_version, terms_sha256, approval_ref,
   tariff_version, amount_minor, period_days, currency, payment_mode=manual_sbp,
   auto_renew=false, receipt_delivery=bank, tax_system, vat_type,
   payment_object, payment_method, payment_link_origins, payment_ttl_minutes,
   credential_name=tochka-jwt. The inspector checks shape only and
   always returns activation_allowed=false in this stage. No output leaks
   identifiers or secret values. Never manufacture policy approval or digest.

## Remaining engineering and acceptance

- Review actual production transport with fixed HTTPS API endpoint, dedicated
  trusted CA, redirects disabled, bounded time/body, no generic network methods.
  Permit the exact documented fiscal-create POST only after a committed
  immutable dispatch claim. Authenticate independent operation GET internally;
  typed responses are not browser request fields. Never use fake fixture
  responses, credentials or fixture gates as production authorization.
- Replace fixture-only composition/settlement with a reviewed production
  worker and explicit approved migration, account+session+CSRF+exact Origin
  buyer route, rate limits, no changes to complimentary owner access, no
  public registration or payment route by default. Keep old account process
  and paid ledger isolation. Verify operator configuration, merchant binding,
  origin pin, offer approval, backup/recovery, signed license issuance,
  pending/collision/race handling, status/replay and rollback independently.
- Only after owner approves the exact isolated pilot, rotate and stage real
  credential securely, run restricted read-only checks, create one approved
  low-risk order, have authorized payer confirm and actually pay; independently
  check provider approval and 30-day entitlement once. Owner verifies the
  bank-delivered receipt for pilot acceptance, not a program receipt polling
  gate. No production public sales until pilot and release checks pass.

References: [Tochka payment link scopes and instructions](https://developers.tochka.com/docs/tochka-api/opisanie-metodov/platyozhnye-ssylki),
[Tochka key exposure guidance](https://developers.tochka.com/docs/tochka-api/ai-agenti/skills).

## Single-order pilot transport source (successor of 7129aab)

The reviewed candidate now implements an **unregistered** production-shaped
pilot adapter, not merely a canned-fixture interface. The live account/staff
WSGI remains unchanged and cannot construct it. It has no public route,
running worker or service unit yet; do not activate by environment flag.

- Proposed fixed protected metadata file:
  `/etc/courtmonitor/tochka-pilot.json`, root-owned, no other-user
  access, no writable ancestors or symlinks. Contains **only non-secret**
  metadata described above plus exact keys `mode=single_order_pilot`,
  `metadata`, `metadata_sha256` (canonical sorted compact ASCII JSON),
  `approval_ref` matching immutable offer, `rotation_confirmed=true`
  only after owner actually rotates key, `approved_order_id`,
  `approved_request_digest`, `approved_until` (dispatch deadline,
  max 24 hours ahead), `ca_sha256`, and exact canonical
  `database_path=/var/lib/courtmon-commercial/admincenter.db`.
  No config or approval file was created by this source-only work.
- Proposed separate non-root service credential file:
  `/run/credentials/courtmonitor-tochka-pilot.service/tochka-jwt`.
  Provision via reviewed systemd LoadCredential workflow. Owner should use
  hidden terminal/password prompt directly on VPS, not chat, shell argv,
  script literal, environment var, browser console, GitHub or diagnostics.
  No credential file, input prompt or service has been deployed here.
- Proposed scoped public CA file `/etc/courtmonitor/tochka-ca.pem`,
  root-owned/protected, SHA256 pinned by owner-approved manifest; certificate
  parsing/hostname and TLS verification remain mandatory. No global
  trust/proxy override or certificate bypass. Actual bank JWT read only at
  request time from fixed protected credential reference. Old token must
  be revoked first and new limited key provisioned by owner.
- Source adapter `ProductionCheckout.from_protected_pilot(..., enabled=True)`
  also requires the valid protected manifest and exact DB, not a fixture
  flag. It will not start unconfigured; do not call it before separately
  reviewed migration and owner authorization. The current metadata inspector
  by itself intentionally always reports activation disallowed.
- One actual immutable accepted quote, terms checksum, policy digest and
  merchant/tariff matching reviewed metadata; pin order ID/request digest
  after consent, commission one dispatch. The raw claim key is returned
  once by committed journal, stored digest alone cannot authorize a POST.
  GET reconciliation remains available for the bound order after dispatch
  authorization expires. Payment status and direct provenance required.
- The production settlement table is explicit/additive, separate from the
  fixture table; no automatic migration or startup behavior. It uses the
  same canonical credit transaction tested in rehearsal and verifies the
  authenticated independent GET evidence again under the transaction.
  No receipt polling or independent receipt assertion.
- If POST may have succeeded but reply is lost, the order stays in terminal
  review. The restricted operator-only original-order projection reads
  complete bounded pages (fixed claim-date window, at most ten 50-row pages,
  consistent totalPages; no provider pagination URLs or status filter)
  and independently GETs only the uniquely matching original operation.
  It never returns a payable link or creates a replacement. A separately
  reviewed recovery binding/migration is still required to release or
  credit a terminal ambiguous order; incomplete, duplicate, inconsistent
  or unmatched evidence is held. Do not repair by modifying journal rows.
