# Fiscal evidence: manual reconciliation until an authenticated API exists

**Source-only candidate.** No production payment switches, provider calls, real data,
credentials, receipts, KKT, deployment, ledger routes or public UI changed.

## What is and is not documented

- [Official Tochka acquiring method index](https://developers.tochka.com/docs/tochka-api/api/rabota-s-platyozhnymi-ssylkami)
  lists Create Payment Operation With Receipt, Get Payment Operation Info/List,
  Get Payment Registry, Capture, Refund and Retailers. The detailed operation
  method documents financial status, amount, payment type and transaction/order
  details; no separate confirmed FD/FN/FP evidence wire contract was located.
  [Tochka API FAQ](https://developers.tochka.com/docs/tochka-api/faq) documents
  With Receipt and Client.email for integrated cashbox/Cheki. This says how to
  issue a receipt, not how to independently query its registration.
- [DigitalKassa API description](https://digitalkassa.ru/faq/yest-li-u-oblachnoy-kassy-api-dlya-sobstvennoy-razrabotki/)
  states that an API can obtain a receipt status and OFD transmission data,
  with credentials supplied by the provider. The provider's
  [public offer (historical April 2024 edition)](https://digitalkassa.ru/wp-content/uploads/2024/06/oferta_digitalkassa_red-3-ot-09.04.24.pdf)
  specifies a cashbox account's receipt journal, CSV and API request
  reconciliation, and monitoring of outstanding OFD documents.
  [Current contract directory](https://digitalkassa.ru/dogovora-i-dokumenty/)
  lists separate agreements for the application and Cheki. These public
  descriptions do not establish which contract or permissions this merchant
  has, or provide an exact documented read endpoint/authentication/schema for
  cashbox enum digitalKassaTochka. Do not copy URLs from unofficial examples
  or invent a wire contract. The existence of a private/provider-only method is
  not excluded. Request official method docs from the merchant's provider.
- [FNS receipt verification](https://www.nalog.gov.ru/rn32/news/seminar/16630385/)
  describes verifying operation type, date and time, amount, fiscal
  accumulator number (FN), fiscal document number (FD) and fiscal sign (FP)
  in the official service or mobile app. [Tochka OFD guide](https://tochka.com/knowledge/acquiring/kak-posmotret-cheki-v-onlayn-kasse/)
  describes verifying documents in OFD cabinet and distinguishing return
  receipt from correction receipt. An official check can corroborate that a
  receipt exists; it cannot bind a receipt to an arbitrary CourtMonitor order
  based only on equal price and time.
- [Tochka correction guide](https://tochka.com/knowledge/acquiring/kak-sdelat-chek-korrekcii-na-onlajn-kasse/)
  says the procedure depends on the fiscal document format (FFD), original
  details and reason. Correction is not evidence that money was returned.
  Do not auto-issue correction or refund or declare settled from a correction
  record.

## Manual reconciliation protocol (proposed internal controls, not a provider API)

1. Read authenticated bank order/operation status and individual approval or
   refund event (not only a webhook, QR success page, amount or screenshot).
   Record immutable local order, operation and distinct event IDs, paid/refund
   amount in kopecks, type, seller/merchant, timestamp and approved fiscal
   policy version in a restricted reconciliation journal. A refund requires
   the original confirmed sale/advance and its ID, plus independent payment
   event; each partial refund has separate amount/event. No collection of
   buyer contact details in audit records unless necessary.
2. Authorized accountant/operator signs into the contracted DigitalKassa/Tochka
   Cheki cash register journal and independently locates this event by their
   provider correlation reference or authenticated bank/operator evidence.
   If the journal has no exact order/operation binding, ask bank/provider to
   attest it; matching amount/time alone is insufficient. Verify exact seller
   INN and KKT registration (for agency schemes, confirm authoritative seller
   fields), tax/subject/method, line names/quantities and amount, date/time,
   transaction direction, merchant/contract and recipient delivery evidence.
3. Obtain the actual document from journal/OFD, and corroborate via authenticated
   OFD or official FNS receipt verification using FN+FD+FP/type/date/time/amount.
   Store necessary metadata and source reference in protected journal;
   retain originals securely outside source control. Require documented
   delivery to buyer where applicable. Operator's self-asserted JSON, bank
   APPROVED, PDF alone, unauthenticated callback or missing FNS result cannot
   independently establish fiscalization. No token, receipt, e-mail or buyer
   details should appear in code or public reports.
4. Check globally durable registry of FN+FD (different FP for same document
   number is inconsistency), full FD/FP key and one separately approved event
   per receipt. Duplicate/replayed receipt or another document for the same
   event is review, never a new entitlement or fiscal operation. Registry
   must be complete and transactionally enforced in future integration.
5. Pending/not-found: check provider journal/OFD again and flag unresolved.
   Explicit authenticated KKT failure: urgent manual escalation; do not
   reissue blindly, double-charge or auto-correct. Mismatch/duplicate: preserve
   existing observations, reconcile operator/contract records and obtain
   approved corrections only if legally required. Do not automatically
   deactivate a legitimate paid license solely from the pending fiscal state;
   release policy and consumer remedies require separate approval.
6. Correction: accountant verifies separate correction document and original
   reference or documented reason, FFD and tax obligation; no automated
   resolution. Advance/settlement pair requires separate matching evidence
   and approved accounting treatment; no automatic pairing here.
7. For actual integration obtain official current operation-specific
   status/receipt endpoint, schema, auth/permissions, provider correlation ID,
   OFD confirmation and document key semantics, error/retry guarantees,
   return/correction/settlement support and approved cashbox contract. Perform
   separately authorized controlled sale/refund and verify receipt with OFD/
   FNS before enabling production. Real payments remain blocked.

## Test model

The isolated classifier uses synthetic fixture-prefixed identifiers and a
synthetic numeric document tuple; these are not provider field names or
validated real document lengths. Its context flags represent tests of trusted
operator observations, not authentication. It deliberately refuses any non-
synthetic call with blocked_no_wire_contract, and success is only
synthetic_match_only. No durable database or timestamp/correlation proof is
implemented here; intended ledger integration requires atomic globally
unique document/event registry and verified source binding. Tests cover
absence, pending, explicit failure, registration without independent source,
mismatched order/event/amount/seller/KKT/policy, duplicate document or event,
same FN+FD differing FP, return original evidence, correction and advance.
