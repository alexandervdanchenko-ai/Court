# Independent mobile pairing/status transport — hold, no route activation

Exact audit source: commercial a4b8f81b (canonical entitlement correction
db562cbf7cfaa3997dea989ab6176dcf4b1df25d), Android 5e0fc999958b46824d3323b5e0a801d19fbbeb92,
iOS 3630098bcc1d8698c1ea818d1a8a2cc05d3d31b8.

## Existing contracts, not production endpoints
- mobile_authority.begin_pair(web_token,device_id,consent,replace): live web
  session only, explicit consent, one mp2_ offer for 5 minutes, device ID and
  expected old token digest; replacement confirmation required.
- complete_pair(pairing_token,device_id): consumes offer once under SQLite
  admission; returns pm2_ token plus device ID and 30-day session expiry.
  authorize_locked(token,device_id) checks current account/phone/session and
  canonical subscription inside the operation transaction. Independent of PC.
- revoke_phone(web_token,consent), logout_phone(token,device_id): revoke exact
  phone/pending offers independently of the desktop and even when unpaid.
- mobile_status.issue_mobile_status(authority,token,device_id,nonce,key_id,signer):
  existing v1 signed display envelope {payload,sig}, exact audience
  courtmonitor-commercial-mobile, v/key_id/device_id/grant_tag/nonce/checked_at/
  access_until; TTL at most 60s and bounded by entitlement/session. No offline
  permission, no node/data/payment grant. Signer injected, no production key.
- app.py has no independent mobile route or startup schema registration. Existing
  legacy /api/account/desktop/sync-token and GET /api/sync/snapshot ps1_ are
  desktop-linked, disabled by default, not interchangeable with mp2_/pm2_.
  Android legacy reader flag false/origin empty; iOS legacy origin empty.
  Native independent display and page receivers are pure validators with no
  account transport, pinned-key loading, pairing or secure token storage.
- SharedLinks, durable generation, proof/channel and paging code are lab-only;
  /_lab/v1/shared-links exists only in isolated TestClient. No promotion or
  extension of case/document relay in this task.

## Blocking gap demonstrated by characterization fixtures
The existing begin/complete/authorize methods take an identifier string, not a
device public key or proof. Their schema holds token hash and device ID only.
A copied offer + same ID can be consumed; a copied pm2_ + same ID can authorize
and receive fresh signed status. Status nonce binds response to request, not
device possession. Existing post-bearer lab proof of a caller-supplied key does
not prove it was the device the owner actually paired.
Therefore no production HTTP adapter is safe on these contracts alone.
Do not implement an adapter that simply forwards these methods at public paths.
The fixture deliberately characterizes this gap; its pass is NOT acceptance.

## Narrow proposal requiring architecture approval
Bind the exact device-generated public key fingerprint at owner consent and
one-use pairing completion, with proof of possession over a fresh challenge
bound to that offer, account/device and approved purpose. The private key
never leaves the device; use platform protected storage and explicitly review
supported algorithms/storage on Android and iOS before choosing them.
Persist only the reviewed public binding plus existing token digest, never
private key or raw offer. Subsequent phone admission must require the same
bound-key proof with nonce/replay/freshness checks. Explicit replacement
rotates the binding; password reset/revoke/logout and account deletion
invalidate it atomically. No silent key rebind from bearer possession or old
ps1_ credential. Existing methods/schema lack these fields: this requires an
approved additive migration/protocol change and cross-device test fixtures.
Minimum migration compatibility: use a versioned, additive schema/transaction
with exact schema verification, backup/restore rehearsal and independent
deployment approval. Existing dormant sessions without the approved key
binding must fail closed rather than be silently upgraded; no automatic
rebind or forced legacy migration. Permit a fresh explicit owner/device pair
only after the new proof contract is accepted. Keep legacy ps1_ rows/clients
unchanged and disabled; never convert their desktop-bound authority.
If any partial or unexpected binding/schema is found, deny; do not repair
it by granting authority or resurrecting stale credentials.
Exact wire fields, signature transcript and URLs remain unapproved; do not
invent them here. No cloud-case protocol change.

## Future route adapter acceptance contract (not implemented)
Suggested isolated source file server/admincenter/mobile_authority_routes.py,
server/tests/test_mobile_authority_routes.py only after possession contract is
approved. register(..., enabled=False) must not construct MobileAuthority,
touch schema, create keys/flags, or mount routes. No app startup activation
until explicit approval/backup/restore/production schema verification. First
test against a standalone Flask TestClient with synthetic keys/SQLite (no
sockets), exactly as existing labs. A failed gate must stay disabled.

Operation-specific tests:
- Owner begin/revoke: use existing Accounts.session live web authority, exact
  Origin plus session-bound CSRF for cookie mutations; no fallback from invalid
  Authorization; strict JSON fields/boolean consent and separate replacement.
  Bounded body, content type, request method, rate limits and no-store.
- Completion: exact one-use offer, original web session, selected device key
  and proof; wrong token/key/device, expiry, replay, competing completion,
  stale offer after revoke/reset, malformed or duplicate JSON all deny under
  transaction. No key/token in query strings, logs, generic errors or traces.
- Phone logout: separate pm2_ family (web_auth.bearer_token only parses web
  tokens and is not the phone parser); same-key proof and exact device; never
  change desktop lease, account/payment authority or another phone.
- Status: same current bound-key phone admission, fresh nonce, existing signed
  v1 envelope only, purpose-approved pinned signing key, bounded lease/session/
  canonical subscription, no-store. Wrong key/nonce/token/device, replay,
  expired/replaced/revoked/blocked/payment review or malformed input fails.
  Native foreground receiver rejects old generation and expiry; signed status
  is not an authorization to monitor or fetch protected data.
- Explicitly assert no production or old relay activation, no generic
  web/desktop/payment/node permissions for mobile token, no new case relay.

After this adapter is accepted, wire a separate independent native account
client to existing validators (not repurpose the ps1_ reader). On Android,
generate/protect the approved key using Android Keystore where supported;
store bearer encrypted under a device-protected key, scoped to this app.
On iOS, protect the key and token in a dedicated Keychain item with
ThisDeviceOnly access protection; choose Secure Enclave-compatible
algorithm or explicitly reviewed device-protected software storage only
after actual platform capabilities are accepted. No shared legacy
Keychain item, no automatic token migration, no plaintext preferences,
logs or backup exports. Require secure storage failures to fail closed;
explicit logout/replace clears only the independent phone binding.
Native foreground transport, physical phone and Apple build/device
acceptance remain open. No real routes, accounts, credentials,
phone installation, production schema or device key contract was changed here.
