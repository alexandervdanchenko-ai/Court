# Commercial Android cabinet — proof-bound status adapter contract

Source-only design; no route, migration, issuer, signer or runtime feature enabled. Android base
`630ca7f5645fded1f7887ef1036b2b5cbe4b9fff`; distinct current server base
`111d0fa294b5e4d006bedd22b86a3b753df9a4d3`. Do not transplant older account schema into current server.

## Actual incompatibility

- `CommercialBuyerCabinetPresentation` expects separately verified account email, entitlement label,
  access deadline and short display deadline. It is not a verifier and cannot authenticate a response.
- Existing old `read_mobile_cabinet` accepts bearer-only `MobileAuthority`; it cannot consume a
  proof-bound session and is not an allowed fallback.
- Current `MobileKeyAuthority.issue_status` signs v1 audience, device, grant tag, request nonce,
  checked_at, and one short access_until (maximum 60 seconds). It does not disclose identity,
  entitlement kind or the actual finite account/session deadline. A successful v1 assertion cannot
  be translated into "paid", "trial" or an account email.
- Current canonical `personal_entitlement` supplies trial, paid and complimentary owner semantics;
  owner's lack of entitlement end is not a permanent phone credential.

## Proposed typed read-only adapter, review before implementation

1. Keep v1 status/logout and existing signed document fields unchanged. Introduce a distinct
   cabinet-specific protocol version and audience; separately bind the request challenge to the
   cabinet scope and exact canonical request. Do not silently reinterpret status v1 or introduce
   a generic signed-message API. Disabled by default; no route until review and issuer provisioning.
2. On completion of the fresh proof, resolve the same current personal account, session, device
   and canonical entitlement in the existing authority transaction. No caller-supplied email,
   account ID, trial flag or paid-until. Recheck revocation/replacement and payment-review state.
   Read only that account's own email, and map canonical kinds to typed display entitlement:
   trial, paid, complimentary. No checkout, bill, payment receipt, person list, documents, case
   data, grant for commands or data certificates. Do not expose internal database account IDs.
3. Proposed response fields: version, distinct fixed audience, signer key ID, device binding,
   domain-separated recipient/grant tag, exact fresh client nonce, self email, entitlement kind,
   checked_at, effective phone admission deadline, and display_until. Strict canonical bounded
   parsing and signature verification with the explicitly approved pinned purpose-specific verifier.
   For ordinary finite trial/paid, admission deadline is minimum of session and canonical end;
   for complimentary owner it remains bounded by session and current short admission boundary.
   display_until must be later than checked_at, no later than either deadline or 60 seconds
   after checked_at. Unknown/inactive/expired/review/revoked or malformed states return
   unavailable without identity disclosure.
4. Sign and consume proof atomically under same transaction semantics as existing authority:
   failed signer must not permit reuse; recheck completion time, do not persist a display
   assertion as authorization. No default signer, dummy keys, local test issuer, or key discovery.
5. Native adapter accepts only the verifier's typed output for current foreground request generation,
   immutable approved production HTTPS origin, exact current protected phone identity, expected
   account binding and one-use nonce. Convert to cabinet view state only after this check. Reject
   v1 status, old bearer projection, mismatched account/device/origin, replay, clock rollback,
   pending proof replacement, revoked or uncertain response. Clear on logout/background expiry,
   cancellation or identity change. No persisted identity from a successful transport alone.
   Extend existing view state explicitly for complimentary owner; never label it as bank payment.
6. Only outbound authenticated HTTPS to the agreed backend; no incoming phone/PC listener, customer
   ports/tunnel, local peer address or shared PC bearer. Keep phone/PC entitlement slots independent.
   CMDC1 data-device certificate/relay consent is separate and not supplied by this adapter.

## Required synthetic regression cases (design acceptance; NOT executed)

| Case | Expected |
|---|---|
| Same-account ordinary trial, finite deadline | trial; exact canonical/session cap; 60 s max display |
| Ordinary paid, canonical expiry earlier than session | paid; earlier canonical cap |
| Verified complimentary owner without entitlement end | complimentary; finite phone cap; no payment claim |
| Expired, blocked, review, revoked accounts | unavailable; no email |
| Wrong device, recipient tag, nonce, key ID, audience, malformed/duplicate fields | unavailable; no email |
| v1 status / old bearer response presented to cabinet | reject without fallback |
| Valid old proof after device replacement or password reset | reject |
| Signer fails or response generation expires | unavailable; proof consumed |
| Duplicate proof, repeated nonce, stale/out-of-order foreground completion | reject |
| PC transfer while completed phone remains valid | phone cabinet remains independent |
| Actual logout or account switch | immediately clear identity and display |
| No signed acceptance or approved fixed HTTPS origin | no feature visible or network request |

## Release gates still open

Review server and Android contract together, implement native signature verification and protected
device credential lifecycle, verify exact authorized signer/origin on isolated API26/28/36 devices
(never downgrade proof on older devices). Review current metadata and permissions of actual release
artifact, use authorized Android APK distribution signer distinct from device/authentication and Windows
keys, preserve legitimate package and signer continuity. A signed APK must independently pass
`apksigner verify --print-certs`, package/version and merged manifest inspection, then clean
installation/upgrade and actual account/expiry, consent, reset and monitoring acceptance. Do not
publish debug/preview or claim completion from this document.
