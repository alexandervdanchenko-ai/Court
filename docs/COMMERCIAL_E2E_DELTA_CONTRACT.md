# Dormant small endpoint-to-endpoint hearing delta contract

Source-only contract. No production transport, QR, data authority, database
migration, phone app, native device keys, or release acceptance is enabled.
The prior encrypted POP lab encrypts *endpoint to server* and the server can
read its selected public links. It is not endpoint-to-endpoint encryption.
The new frame is intended for an opaque HTTPS mailbox: the relay can validate
routing/expiry metadata but cannot decrypt the payload or attest its contents.
Neither the old lab nor this contract authorizes a data route.

## Required future pairing and authority gates

Reuse the reviewed one-PC desktop lease and separate one-phone authority.
The existing dormant MobileKeyAuthority requires a live web owner explicitly
to create and confirm the exact device fingerprint; its offer lasts 300 s and
request proof 60 s. It authorizes status/logout only. A dedicated reviewed
sync data capability and native proof are still missing. Do not silently use a
legacy bearer grant as data permission.

The future pairing UX must carry a short-lived single-use offer and the
public endpoint identity in a local QR; never include a symmetric secret,
private key, password, cookie, bank or portal credential. The phone proves
its own key, and the owner explicitly verifies/confirms both endpoints and
requested data scope. A separately reviewed authenticated ephemeral X25519
exchange must bind the full account, pair, PC/phone public identities,
generation, consent, expiry and both contributions; both endpoints verify the
same transcript before deriving an endpoint-only secret. Server identity and
device authority remain independent; a transport-only server key is never
used as the endpoint secret. No actual key ceremony is implemented here.
Native Android Keystore/iOS Keychain capability, secure desktop secret store,
key rotation/revocation, loss recovery, backup rollback, and real-device
verification are separate release gates. If unsupported, fail closed.

## Encoding and boundaries

The caller supplies an independently authenticated binding with 32-byte
opaque account and distinct PC/phone device digests, 16-byte pair and generation
IDs, explicit boolean consent and grant TTL <=900 s. No bearer credential.
A standard HKDF-SHA256 library derives independent 256-bit directional keys
from the endpoint-only 32-byte secret, salt SHA-256(binding context), and
versioned distinct directional label; no key is serialized or returned to the
relay. A new generation changes the key context. Keys must never be reused as
legacy sync or server-side transport keys.

Frame: 58-byte big-endian header `CMDE1`, pair16, generation16, sender1
(PC=1/phone=2), sequence4, issued8, expires8, followed by random 12-byte nonce
and standard AES-GCM ciphertext/tag. AAD is fixed domain + account/PC/phone/
pair/generation context + exact header. Frame length <=64 KiB, sequence
1..1,000,000 per sender/generation, issued/expiry within active grant and
frame TTL <=300 s. No compression, arbitrary text, JSON ambiguity or command
fields. Cipher suite is the established cryptography/JCA AES-GCM and HKDF;
no custom cryptographic primitive. The opaque relay may see pair/gen/role,
sequence/expiry and frame length, not payload. Its admission must independently
verify the live authenticated sender, account, device, exact generation and
revocation on every send/read, enforce shared quotas/rate limits, discard old
generations and expire queued frames. The in-memory relay test is a model,
not durable storage, route, or complete authorization implementation.

Payload is fixed binary: base/new revision uint64 (new=base+1), sorted distinct
add/remove counts uint16 and each length-prefixed already-canonical ASCII
public card URL (existing shared-link validator), followed by up to 128 sorted
distinct event records (canonical link, explicit UTC hearing start uint64,
last confirmed observation uint64, kind 1 hearing/2 preliminary). Combined link
operations <=128. Event observation <=issue and no older than seven days;
future start <=366 days. Unknown times, unconfirmed/scalar/portal-private
metadata, party/client names, free text, notes, documents, cookies, settings,
local files, raw IDs or remote commands have no representation. The codec
cannot discover or attest court-source truth from bytes. The future producer
must explicitly select links through the existing canonical selection guard
and prove hearing metadata from last successful confirmed court sources; it
must not use legacy wide snapshots. This source-projection hookup is not built.

Receiver authenticates frame and strictly validates all binary fields, then
stages an immutable shared view. Event links must already be selected in the
resulting view. Per-sender next sequence and shared base revision must match;
duplicates, gaps, stale concurrent changes, and old generations fail closed.
Tombstones remove only the shared view link and associated shared events,
never a local case or document. A rejected frame has no local mutation.
Future caller must atomically persist generation, replay counters, revision and
staged state *before* admitting effects, recheck current authority before
publication/application, and require explicit resynchronization on a conflict.
No claim is made for durable restart, backup rollback, concurrent process or
actual network readiness. No permanent tunnel or remote shell is needed.

## Proof and limitations

The new Python codec and opaque in-memory fixture passed 37 synthetic tests.
Three pure JVM tests independently checked known-answer encryption/decryption
in both directions with Python, tamper/wrong-context/direction/expiry denial,
and authenticated malformed payload rejection. The nine existing receiver
regressions also passed. Test vectors use only a public synthetic label, a
fixed test-only nonce (different directional keys), and invented public-link
shapes. No private key, production trust pin, credential, QR, real court data,
network, APK, device, or installed profile was used. Pure JDK17/Kotlin2.3.20
JVM tests were compiled with existing cached dependencies; no Android build.
