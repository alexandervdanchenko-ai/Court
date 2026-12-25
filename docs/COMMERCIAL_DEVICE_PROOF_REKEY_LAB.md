# Synthetic Ed25519 proof and durable rekey fence

This lab requires explicit enable and consent; it is not registered at any
application/HTTP route. It reuses the already authorized durable generation
and independent paid desktop/phone authority, not a second account store.
Only disposable keys are generated in tests. No usable data-channel key is
issued: `complete` rotates the existing generation and returns an informational
fingerprint/expiry receipt after a final local check. The prior lab channel
has a trusted bootstrap and cannot be treated as a production rekey handshake.

One pending row per owner+role stores old generation digest, proposed public
key SHA-256 fingerprint, single nonce digest, issue/expiry. No raw device or
session token, no private key, server secret, case URL or contents. The same
SQLite transaction verifies existing device/session authority, current
generation, and the signature over a canonical domain-separated transcript
with owner, role, generation, session/device digests, public-key fingerprint,
nonce, issue/expiry. The verifier reconstructs the transcript; the peer never
chooses owner or expiry. Each challenge expires by 60 s or original grant
expiry, whichever is earlier. A new challenge invalidates the prior one.
Valid proof deletes pending and rotates the generation and binds the proved
fingerprint atomically; the old channel's durable nonce is cleared. Original
expiry is not extended. A separate local transaction checks receipt freshness.
After a lost receipt or denied post-commit receipt, recheck the current state;
it is not evidence of rollback. Replayed proofs, old/swapped generation and
foreign key/device/role are rejected. Pending and binding rows are foreign-key
children of generation and its bounded cleanup; no per-case cap. Old rows may
remain until parent cleanup, but cannot authorize after expiry/replacement.
Server wall clock is trusted; no cross-process monotonic or DB rollback claim.

This is proof of possession of the proposed key under a trusted explicit
synthetic consent step, not proof of real device ownership or identity.
A production protocol must bind authenticated owner consent to the displayed
new device fingerprint, prove possession on device (Android Keystore/iOS
Keychain or hardware key where compatible), and derive a fresh data-channel
key via a reviewed authenticated key agreement. The current lab calls must
be replaced by one verified issuance transaction, never proof then separate
unfenced trusted bootstrap. Server secret management, remote transcript and
certificate pinning, durable replay/rate quotas, rotation/revocation, crash
and backup-rollback behavior, client response generation checks and physical
device interoperability remain acceptance gates. Existing data-channel and
transport implementations are unchanged. No production migration/route.
