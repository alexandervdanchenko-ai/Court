# Dormant signed endpoint pairing ceremony for E2E hearing deltas

Source-only synthetic contract; no actual QR rendering, account issuer,
end-device keys, operating-system key storage, data permission, routes,
network, database or production migration. Existing status-only phone authority
is unchanged; this contract is not a way to turn that grant into sync access.

## Independent authority and local confirmation

Both endpoints must independently obtain the same trusted account scope,
expected distinct PC and phone device digests, and purpose-approved issuer
public pin. None may be learned solely from the QR/relay. A distinct, signed
short-lived data-device certificate format `CMDC1` binds account, role, device,
Ed25519 identity public key, serial, issue/expiry (<=900 s). Its signature has
a dedicated data-device-certificate domain; a prior signed status or bearer
grant cannot qualify. Actual issuer registration, possession checks, one PC +
one phone authority, explicitly selected sync data consent, revocation and
pinned trust lifecycle require separate production review. The only issuer in
these tests is a public synthetic-label fixture; no production signing key.

The desktop creates an ephemeral X25519 public offer, signed by its certified
Ed25519 identity. The QR would contain only the public offer (`CMPO1`, pair and
generation IDs, ephemeral public key, issue/expiry, data grant expiry, public
certificate and signature); offer <=300 s, data grant <=900 s and within both
certificates. No symmetric/private key, credential or local court content in
the QR/relay. Phone independently verifies the expected desktop certificate,
signature and expiry; responds with own certified ephemeral public key and
signed hash of that exact offer (`CMPR1`). Desktop verifies expected phone
certificate, response and offer binding before displaying any confirmation.

Both endpoints display the full SHA-256 fingerprint of the exact signed offer
and response. The user must compare the independently displayed fingerprints
and explicitly confirm on both endpoints; a UI must never auto-confirm its own
computed fingerprint or accept a shortened/unchecked code. A replaced offer,
response or certified peer produces a different fingerprint; acceptance without
that comparison is outside this contract. The code only takes an explicit
boolean consent and exact displayed value; it cannot prove the human action.

Standard X25519 key agreement and HKDF-SHA256 derive a 32-byte endpoint master
with complete transcript hash and versioned purpose. A distinct HKDF-derived
confirmation key authenticates standard HMAC-SHA256 tags over each signed
phase: desktop consent, phone consent bound to desktop proof, final desktop
ack bound to both. Both signatures and key-confirmation tags are mandatory.
Phone produces no established channel until verifying desktop ack; desktop
cannot establish before verifying phone proof. Lost ack is not proof of rollback
or remote completion. The existing E2E delta envelope then derives distinct
PC-to-phone and phone-to-PC AES-256-GCM keys from this endpoint master and
binding; never reuse server transport or legacy sync keys.

One-use pair/generation state is synthetic in-memory only, bounded 64 records,
separately on each endpoint. Each account permits one pending or active pair;
revoke/abort/expiry retains one-use tombstones for pair and generation; capacity fails closed rather than evicting them. Rekey requires
new pair/generation and separately explicit owner ceremony. Established state
may use only its own sender direction and peer receive direction. Local revoke
invalidates that endpoint; actual authority must also invalidate the remote
capability and delete queued ciphertext. Previously released data cannot be
recalled. Pairing code cannot establish an active production route or promise
durable replay/rollback/crash safety. Production must persist pair, generation,
consent, authority, replay counters, revision and expiry atomically and fail
closed if state becomes stale or untrusted; no key recovery from logs or relay.

## Future platform storage (not implemented)

Windows: same-user DPAPI in a dedicated purpose/account/device/generation-bound
protected store with owner-only ACL; separate device identity from short-lived
endpoint master. Never store raw key, QR credential or master in existing wide
settings, backup, sync outbox, diagnostics or command history. Prefer ephemeral
X25519 private material in process memory until confirmed/expired; locally
revoke on logout/account switch, use a fresh generation rather than restore old
session keys. DPAPI protection is not a hardware-backed or memory-zeroization
claim. Existing commercial profile/lease and account ownership remain gates.

Android minSdk26: actual Keystore Ed25519/X25519 support and non-exportable
provider behavior vary by device/API and must be measured, not inferred from
JDK tests. Prefer supported non-exportable device identity. If the agreed
platform policy supports wrapping encoded key material, it must use a dedicated
Android Keystore-backed AES wrapping key and authenticated account/device/
generation metadata, app-private no-backup storage, versioned atomic writes,
logout/revocation deletion and explicit unsupported-device denial. Never silently
fall back to plaintext, general shared preferences, cloud backup, or legacy
bearer token. Android secure hardware availability and real device verification
are distinct acceptance gates. iOS Keychain policy requires separate review.
No external key service is introduced.

## Proof and limitations

32 native Python synthetic tests cover two-sided consent/ack, actual both-way
E2E envelope use, alternate signed peer requiring real displayed comparison,
wrong role/account/issuer/purpose, offer/response/proof/tag tamper, low-order
X25519, expiry/replay/regrant/revoke. Three pure JVM tests independently verify
Python public known-answer certificates, X25519/HKDF master hash, both direction
key hashes, phase signatures and HMAC tags, and rejection of altered inputs.
The fixture uses deterministic **public synthetic labels** only, never actual
entropy or credentials; it stores public wire bytes and hashes, no raw master,
private key or directional key. Pure cached JDK17/Kotlin2.3.20/BC1.87 testing,
not Android build/device/Keystore acceptance. No actual user data or network.
