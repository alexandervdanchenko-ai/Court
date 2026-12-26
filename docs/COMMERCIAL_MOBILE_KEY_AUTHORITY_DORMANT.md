# Dormant internal key-bound phone authority

Source-only candidate. Constructor disabled by default; only isolated test
construction creates additive mobile_key_* schema. No Flask registration,
production migration, network, real phone, cloud case relay or legacy activation.
The prior MobileAuthority remains dormant and unchanged.

Pairing uses the existing mp2/pm2 token families, but distinct key-bound storage.
A live web owner explicitly creates a device-bound short offer and unique
nonce. A device proves possession of an Ed25519 key by signing the exact
offer/device/fingerprint/nonce/deadline transcript. Claiming returns no grant.
The initiating live web session must explicitly confirm that exact claimed
fingerprint (shown on the actual device in future UX). A second fresh
device proof consumes the confirmed offer and returns the phone grant only
to the device. Old keyed phone remains valid until completed replacement.
Different live device or key requires explicit replacement consent. Legacy
bearer-only rows are refused by this new authority; no automatic deletion,
rebind or migration. A separately reviewed migration is needed if such rows
exist.

One session per account, public key and token digest only. Request challenges
are bound to internal account/session digest, device, key fingerprint, exact
scope and payload digest with fresh nonce and 60-second limit. One outstanding
challenge cannot be overwritten by bearer possession; status issuance is
account-rate-bounded, only the matching signed proof consumes it. Scope is
status/logout only. Status uses the existing v1 display envelope and injected
purpose-approved signer; signs only after proof is consumed in the same
transaction. Failed signing consumes proof, no status is returned. Logout
requires the bound key but can remove an expired/unpaid session; explicit web
revoke and password reset remove keyed sessions/pending offers. No desktop
lease or data permissions result.

The transcript and methods are internal synthetic contract, not approved
HTTP wire endpoints. Native Android/iOS device key generation/storage,
possession-bound QR confirmation UX, request/transport rate limits and
pinned status-signing identity, production schema backup/restore review,
route adapter acceptance and physical-device tests remain separate gates.
No release acceptance is claimed.
