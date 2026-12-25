# CourtMonitor: fiscal acceptance for a single Tochka retailer

**Status:** source-only; synthetic test identifiers; no bank calls, payment operation,
receipt, refund, production configuration or deployment. The result is a read-only
admission, not permission to accept funds.

## Provider evidence / boundaries

The official [Get Retailers overview](https://developers.tochka.com/docs/tochka-api/api/get-retailers-acquiring-v-1-0-retailers-get)
and [payment links guide](https://developers.tochka.com/docs/tochka-api/opisanie-metodov/platyozhnye-ssylki)
describe registration status REG, active=true, merchantId of 15 digits, paymentModes,
site url and cashbox (information about a connected online cash register).
The rate field is the card rate, not the SBP tariff.
The sanitized observed live response shape is Data.Retailer (list), cashbox string
digitalKassaTochka, isActive JSON boolean, url https://courtmonitor.ru. No primary
public mapping of the literal digitalKassaTochka to a specific plan/contract was
found. Tochka [cash register FAQ](https://tochka.com/questions/kakie-kassy-podojdut-dlya-raboty-s-internet-ehkvajringom-tochki/)
distinguishes its cloud cash register and partner DigitalKassa. Its [Cheki product](https://tochka.com/rko/acquiring/check/)
is a separate service. The enum is a configuration marker, not proof of OFD
registration, a Cheki contract, or the successful issue/delivery of an individual receipt.

[Tochka API FAQ](https://developers.tochka.com/docs/tochka-api/faq) calls for
Create Payment Operation With Receipt when a cloud cash register or Cheki is
connected, providing Client.email. [Method](https://developers.tochka.com/docs/tochka-api/api/create-payment-operation-with-receipt-acquiring-v-1-0-payments-with-receipt-post)
requires the fiscal line and Client details; do not infer taxSystemCode,
VAT, paymentMethod, paymentObject from merchant status. Use paymentMode ["sbp"]
for our explicitly initiated one-time purchase, not the card recurring-subscription
API. The provider warns actual paymentType can be digitalRuble, distinct from sbp.
The order/operation status API is payment evidence, not proof of receipt
fiscalization. A refund is a financial transaction, not a return receipt.

## Read-only admission checklist

- Pin the agency customerCode, INN, KPP, merchantId independently of discovery;
  verify legal seller and account ownership. Get Customers List may contain
  Personal and Business; never choose the former or select merely the first row.
  [Official clients guide](https://developers.tochka.com/docs/tochka-api/opisanie-metodov/klienty)
  documents taxCode, kpp, customerOgrn, fullName, customerType. Use Get Customer
  Info to confirm if the list omits legal details; this isolated adapter rejects
  missing INN/KPP rather than silently accepting it. It does not merge live
  responses. Code validates a unique pinned Business match, not checksum.
- The retailer record has no customerCode/INN field. An independent trusted
  transport/operator proof must bind it to the approved Business; the adapter's
  explicit context booleans are NOT trust establishment, and must never be
  accepted from the buyer or arbitrary HTTP requests. Verify authenticated
  response completeness, all pages, token scope/subject and exact retailer-to-
  business relation with bank confirmation if the API does not expose a
  customer-scoped request. Never deduce ownership from a URL.
- Require exactly one retailer in this observed configuration (no ambiguous
  additional entries), exact pinned merchantId, https://courtmonitor.ru,
  status REG, JSON true isActive, list with sbp and exact cashbox marker.
  Extra properties cannot imply a successful receipt or activated payments.
- Scope bank credentials narrowly, no credentials or real identifiers in source,
  logs or fixtures. An admitted result is always receipt_status unknown,
  fiscal_policy_approved false, production_payment_enabled false.
- Before enabling a provider, obtain seller/bank approved contract, current
  tax regime and VAT treatment, exact payment subject/name and classification
  (service, right/license or other legal characterization), payment method
  (full payment vs advance), whether settlement/advance-offset requires a
  second receipt, and policy for full/partial refunds, correction receipts,
  failed/duplicate fiscalization and rate changes. Confirm receipt sender
  email/phone acquisition and consent, legal seller's name/INN on receipt,
  site/settlement address, KKT/OFD details, settlement delivery timing,
  receipt email, and how to obtain independent fiscal document identifiers
  (FN, FD, FP, KKT/OFD registration/status or equivalent authenticated proof).
  The public site is the personally registered domain; seller is the agency.
  Reconcile the KKT merchant identity and signed contract to the approved seller.
- Obtain documentary confirmation from bank/operator of which cashbox contract
  digitalKassaTochka denotes, its activation, return receipt handling, fiscal
  status retrieval, and the actual SBP commission/fiscalization pricing.
- Confirm evidence of correct receipt for each payment/return, including
  verified amount, operation correlation, type, timestamp and fiscal identifiers
  from OFD/approved provider; ensure no missing or duplicate receipt and
  alert/reconcile failed fiscalization. Do not equate bank APPROVED with fiscal
  registration. [Official bank OFD guidance](https://tochka.com/knowledge/acquiring/kak-posmotret-cheki-v-onlayn-kasse/)
  explains verification from OFD and FNS. Never create a live proof without a
  separately authorized real controlled test.
- 7-day free trial has no card, no advance/payment/order and no automatic
  charge. Paid period 2000 RUB/30d (current commercial policy); amount from
  immutable authenticated server offer; buyer consent for new orders only.
- 54-FZ article 4.7 and FNS [receipt guidance](https://www.nalog.gov.ru/rn28/news/activities_fts/16602745/):
  fiscal receipt requires statutory fields; internet settlement has special
  website/contact fields. FNS [advance guidance](https://www.nalog.gov.ru/rn50/news/activities_fts/16201227/)
  describes general two-receipt scheme for advance and settlement and a
  limited exception under certain circumstances. It does not establish that
  CourtMonitor qualifies. Seller accountant must establish the correct
  treatment for our product before production; no default full_payment,
  no assumption of VAT exemption, no unsupported fiscal extension.
- Verify release safeguards, controlled reconciliation and explicit business
  activation independently of this read-only test.

## Tests

Pure Python fixture tests: successful read-only admission, strict envelope,
wrong/missing/duplicate Business, context trust flags, retailer duplicate/extra,
wrong store/domain/mode/status/active/cashbox, and injected receiptStatus/rate
cannot unlock production. No HTTPS call or bank data in tests.
