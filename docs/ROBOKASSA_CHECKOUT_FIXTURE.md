# Robokassa checkout fixture (offline only)

The earlier ResultURL + ledger contract is extended by a stand-alone outgoing
payment form fixture. No HTTP, public callback, provider credentials, real
orders or licenses are connected. The URL ends in .invalid. The fixture
consumes the immutable synthetic order amount in integer kopecks, including
the 2,000 RUB example, not a second subscription price constant.

- Explicit synthetic receipt policy and separate test Password #1/#2.
- Compact UTF-8 Receipt JSON has numeric exact amount; URL-encode once for
  signing, then encode again as part of the ordinary form envelope.
- Shp_environment and Shp_order are covered by the signature and match the
  existing ResultURL/independently obtained provider evidence fixture.
- A successful form redirect or callback alone does not grant 30 days.
- DirectPayment is explicitly live-only according to the provider docs; this
  fixture models the ordinary payment interface with IsTest=1 instead.
  The alias used here is synthetic; it is not evidence that real SBP is
  enabled for the agency's store.

Before actual integration, obtain provider confirmation: legal seller,
merchant identifier, tax system and receipt item/settlement/return policy,
actual SBP alias/method availability and amount limits (GetCurrencies),
separate test technical passwords, selected hash algorithm, whether SBP
test mode supports the desired checkout and independent status API,
authenticated method/currency/operation evidence and fiscal receipt
verification. Keep real credentials server-side; never provide them to the
desktop/mobile clients. Confirm recurring SBP separately (recurring cards
are not equivalent). No production payment is authorized by this fixture.

Official references:
- https://docs.robokassa.ru/ru/pay-interface
- https://docs.robokassa.ru/ru/testing-mode
- https://docs.robokassa.ru/ru/direct-payment
- https://docs.robokassa.ru/ru/fiscalization
- https://docs.robokassa.ru/ru/notifications-and-redirects
- https://docs.robokassa.ru/ru/xml-interfaces
