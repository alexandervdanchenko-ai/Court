# Android-core JVM interoperability fixture (test only)

Exact Python synthetic lab source 0567f13b57291aa5e56aeebd6a2c1afa9a932ceb.
The generator checks the three protocol source Git blob hashes and emits a
public known-answer transcript, ephemeral Ed25519 public keys/signatures,
X25519 public values, key hashes and AES-GCM encrypted frames. The X25519
known-answer scalars are generated in memory from **public test labels**;
not real credentials or secret entropy. No raw AES key, shared secret,
X25519 scalar or Ed25519 private key is written to the fixture or logs.
Ed25519 signer keys are fresh ephemeral and discarded. All data is synthetic.
The generator uses the existing exact Python `_transcript`, `_keys` and
`sync.seal`, and has an offline socket/subprocess guard. No real device keys,
application routes, database or production trust parameters.

Kotlin test-only JVM17 code independently reconstructs canonical sorted compact
ASCII JSON + domain, verifies Python server and client Ed25519 signatures with
distinct signing roles, verifies the two known X25519 public values and shared
secret, derives separate HKDF-SHA256 keys via the preexisting standard
BouncyCastle HKDF implementation, and checks exact Python key hashes and
AES-GCM frames with existing `SyncKey`. Wrong direction and modified GCM tag
reject; distinct signing roles and changed signed data reject. A separate
random ephemeral JCA key agreement/signature test proves the installed JVM
provider only; there is no provider substitution. The test resources are only
under core `src/test`, generator under tools, no app code/UI or APK changes.

The Android apps have minSdk26. Existing core Ed25519 verify uses preexisting
BouncyCastle lightweight API, and device Keystore code holds AES keys only.
This test does **not** establish Android API26 JCA Ed25519/X25519 support,
Android Keystore/non-exportable signing/agreement capabilities, hardware-backed
availability, iOS compatibility, real device key enrollment/trust, remote
challenge transport, production server identity, or a runnable mobile channel.
Any future client must explicitly reject an unsupported device/provider, retain
platform security policy, and be verified on actual devices. No production
protocol is enabled; commercial reader and personal data remain unchanged.
