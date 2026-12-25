# Closed fiscal reconciliation queue: preview and decision checklist
**Source-only; synthetic data; no route, UI mounting, real user or database.**

## Preview
The owner/admin fixture renderer shows an internal order reference, transaction
kind, amount, fixed status and reason, and whether a synthetic receipt match
exists. It never labels a synthetic match as real fiscal evidence. All other
states show "not confirmed". It includes return/correction/advance states,
does not expose raw FN/FD/FP, payment event, seller details, contact details or
arbitrary provider text. No buttons, actions, URLs, scripts, grant, override,
manual receipt generation, payment, refund or ledger writes exist here.
Real identity/role/tenant authorization is not implemented by a fixture role.
Future integration must enforce it server-side and must never accept a role,
receipt proof or override from a browser. The preview is not a route.
No raw provider records should enter this view; only approved redacted
projections backed by independently verified evidence and durable uniqueness.

## Questions for accountant (approve the exact answers in writing)
1. Confirm legal seller ООО as opposed to personal domain owner: full registered
   name, INN/KPP, account and party on receipt and offer; is anyone acting as
   agent or payment intermediary?
2. Which current tax regime and VAT treatment apply to CourtMonitor as of the
   actual sale date? Is VAT exemption valid for this particular seller/product?
   What exact Tochka taxSystemCode and item VAT enum follow the tax decision?
   No default USN or VAT assumed.
3. What is the legal subject and receipt wording for 30-day access (license/
   rights vs service/other), quantity/unit and supported paymentObject?
   At payment, is the subject supplied completely, or is it full advance?
   Which paymentMethod and separate subsequent settlement receipt(s) apply?
4. For 2000 RUB per 30 days, seven days free with no payment/automatic charge:
   confirm access/delivery timing, status of tariff change, consumer refunds
   and partial refunds, and whether a cancellation/expiry triggers any
   fiscal event. Distinguish correction from a financial refund.
5. What must be retained for tax/consumer reconciliation, receipt delivery,
   missing/duplicate receipts, correction under the actual FFD, and who
   approves each remedial action? Specify seller-approved process and
   retention/access restrictions.

## Questions for Tochka / contracted fiscal provider
1. The retailer advertises cashbox digitalKassaTochka. Which precise product/
   contract is activated for this agency and website: cash register rental,
   Cheki, or another scheme? Confirm active KKT/OFD and who is the registered
   user/party on fiscal document. Which registration documents and cabinet
   demonstrate activation?
2. Confirm Create Payment Operation With Receipt is correct for this exact
   merchant and one-time SBP; provide current contract and approved
   taxSystemCode/VAT/paymentMethod/paymentObject enum mapping (including
   actual settlement, full/partial return, correction support). Is separate
   second receipt or separate fiscal API needed if the accountant selects
   advance? How is digitalRuble excluded or handled if provider offers it?
3. Provide official current read-only receipt status/document endpoint,
   authentication scopes, test environment, payload/schema, exact order/
   operation/refund correlation, receipt ID and FN/FD/FP/registration/OFD
   transmission status, and buyer delivery evidence. If no API is offered,
   specify the authorized journal/CSV and exact way to bind payment to
   receipt without guessing from time/price. Does an explicit failure or
   retry/replay issue duplicate receipts?
4. How are full/partial returns, correction and fiscal retries performed,
   tracked and deduplicated? Which independent confirmation shows the
   return receipt rather than financial refund alone? Who is responsible
   for correcting failed fiscalization? Is there a signed callback or
   documented reconciliation status?
5. What is our actual SBP rate, MCC and fiscal service tariff (including
   per-check fee, refund and settlement charges)? Retailers rate is
   documented as card commission, not SBP.
6. Confirm only our agency's Business customer + merchant binding, selected
   settlement account and minimum JWT scopes. We will not send credentials
   in chat or give buyers bank access.

## Sources
- [Tochka payment links guide](https://developers.tochka.com/docs/tochka-api/opisanie-metodov/platyozhnye-ssylki)
- [Tochka With Receipt](https://developers.tochka.com/docs/tochka-api/api/create-payment-operation-with-receipt-acquiring-v-1-0-payments-with-receipt-post)
- [Tochka API FAQ](https://developers.tochka.com/docs/tochka-api/faq)
- [DigitalKassa contracts](https://digitalkassa.ru/dogovora-i-dokumenty/)
- [FNS receipt verification](https://www.nalog.gov.ru/rn32/news/seminar/16630385/)
- See parent branch manual reconciliation document for full limitations.

The list above is a draft for the owner, not a communication sent to the bank
or accountant. No real-data or regulatory acceptance inferred from test results.
