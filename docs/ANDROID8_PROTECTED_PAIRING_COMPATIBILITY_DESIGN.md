# CourtMonitor Android 8+ — protected pairing compatibility design (review only)

Date: 27 December 2026. Exact Android integration base:
[5be7361c6426ccefbd339fd24cd4caf0fd8157d3](https://github.com/alexandervdanchenko-ai/Court/commit/5be7361c6426ccefbd339fd24cd4caf0fd8157d3)
(tree e8eae041e4fdeadfa4dd81873751cb2cbbafb5b5).
Owner chose Android 8+ minimum SDK 26, **not weaker security**. No production
code, crypto implementation, keys, device test, build, routes or CI in this
document. Nothing here authorizes changing the disabled reader or relay.

## 1. Verified platform boundary

| Phone OS | Native capability to validate | Proposed product state |
|---|---|---|
| Android 8–11 / API 26–30 | AndroidKeyStore P-256 ECDSA identity and AES-GCM storage protection are available as platform capabilities (API 23+); hardware level and actual authorized operation still device dependent. No supported AndroidKeyStore ECDH key agreement purpose on this API range. | Keep installation, local registry, calendar and independent public monitoring where licensed/implemented/tested. Protected PC pairing remains unavailable until a separately reviewed compatible profile is implemented and accepted. |
| Android 12/12L / API 31–32 | KeyMint introduced ECDH, PURPOSE_AGREE_KEY from API31. Validate P-256 ECDSA signing and distinct P-256 ECDH nonexportable key operations. Older vendor implementation may still fail. | Candidate versioned P-256 protected-pairing profile; only enable on verified capable devices after end-to-end approval. |
| Android 13+ / API 33+ | KeyMint v2 introduced Curve25519 signing and agreement. Actual AndroidKeyStore Ed25519/X25519 capability must succeed; SDK alone is insufficient. | Existing CMDC1 / Curve25519 path unchanged, once physical-device and authority acceptance are complete. No silent alternative on provider failure. |

Android Keystore keeps its own key material nonexportable. This is separate
from hardware backing, StrongBox and remote attestation. Validate KeyInfo
security level where API allows, otherwise the older hardware indicator;
policy must define acceptable TEE vs StrongBox, not claim StrongBox
Curve25519 is guaranteed. StrongBox arrived on API28 and its documented
algorithm subset includes P-256, not a guarantee of Curve25519. The platform
provider and actual vendor Keymaster/KeyMint capabilities vary. Never treat
a locally reported security level as independent remote attestation.

Primary sources: [Android hardware-backed Keystore and KeyMint versions](https://source.android.com/docs/security/features/keystore),
[Android Keystore system](https://developer.android.com/privacy-and-security/keystore),
[KeyGenParameterSpec](https://developer.android.com/reference/android/security/keystore/KeyGenParameterSpec),
[KeyProperties / PURPOSE_AGREE_KEY](https://developer.android.com/reference/android/security/keystore/KeyProperties#PURPOSE_AGREE_KEY),
[KeyInfo](https://developer.android.com/reference/android/security/keystore/KeyInfo),
[NamedParameterSpec](https://developer.android.com/reference/java/security/spec/NamedParameterSpec).

## 2. One product, separately accepted capability profiles

Retain application minSdk26, package ru.danchenko.courtmonitor and the
separate personal/preview packages. Do not fork APK by cryptographic suite or
change installed application identity. Maintain registry/calendar/background
state independent from the pairing and PC action authority. This does not
grant a license offline, create cases from unverified links, or enable the
currently dormant worker. Separate actual standalone acceptance for API26,
28, 30, 31, 32, 33 and current target devices, including interruptions,
battery/storage constraints, background limits, restart/upgrade, denied
consent and expiry. No cloud dependency for individual public-site checks
after legitimate local authority/registry is implemented. No case files,
tokens, private notes or credentials enter relay/pairing capability data.

Modern CMDC1 wire format, canonical signed fields, issuer, scopes, account
and endpoint binding, one-use expiry, transcript/fingerprint confirmation,
generation changes, revocation and mailbox admission remain exact. Existing
fixture compatibility must not be changed to accommodate another key type.

For the next independently reviewed profile use standard P-256 signatures
and agreement, not a replacement curve inside an unchanged CMDC1 envelope.
Reuse current reviewed endpoint trust, mutual confirmation and relay-only
transport model, cryptographic libraries and standards; specification of new
wire suite, canonical public encoding/signature format and actual endpoint
implementation is separate security work. No new cryptographic algorithm.
One explicit signed issuer capability policy, with separately identified
profile/version; no dynamic flags from QR, relay, user preferences or SDK.
The phone advertises only independently accepted capabilities and the PC
must support the *same* independently accepted profile. Authentication,
enrollment, peer proofs, transcript and directional encrypted frames must
agree on the same pair, policy generation and selected suite. Any change in
profile or endpoint keys requires a fresh confirmed enrollment; no reuse of
previous authority across suite versions. No retries by weaker algorithms
after bad signature, unsupported device, timeout or transport failure.
Present clear status rather than silently pretending to connect.

## 3. API26–30: explicitly compare the choices

A) **Recommended immediate release constraint:** standalone Android8+ with
PC pairing unavailable until a compatible profile has passed independent
crypto and device review. Keep modern two-native-key requirement intact. It
meets installation compatibility, not yet full PC synchronization coverage;
do not advertise the latter.

B) **Recommended research direction for full legacy pairing:** long-lived
device identity remains hardware-backed/nonexportable P-256 ECDSA; a
standard authenticated ephemeral ECDHE protocol can perform short-lived
agreement in process memory, with no persistent/exported private agreement
key and no server-held secret. This is a different security profile, NOT
proof of equivalent hardware key custody. Short-lived application-held
secret can be exposed by a compromised process; memory cleanup is best effort
on managed runtime. Standard signature-authenticated TLS 1.3 ECDHE is a useful
reference ([RFC 8446](https://www.rfc-editor.org/rfc/rfc8446)), but ordinary TLS
to our VPS terminates at the server and is not end-to-end. Nor is TLS1.3
platform availability on older devices assumed. Any chosen library/profile
must support the intended asynchronous relay use without storing a long-lived
exportable agreement private key, and receive distinct review and explicit
security-policy acceptance. TLS tunnel transport must not replace signed
endpoint/scope authority or asynchronous consent/revocation. Until all these
conditions hold, no implementation or automatic fallback.

C) AES-GCM with a device-bound AndroidKeyStore AES key protects local session
state at rest (fresh nonces, exact metadata association, no backups containing
live secrets). Encrypting an exportable long-lived private agreement key
with AES-GCM does **not** make its use nonexportable: plaintext in app
memory remains exposed. Not a substitute for CMDC1. Android9 encrypted
key import design is a different operation and does not create ECDH API on
Android8–11. Prefer protected state for admitted sessions only if separately
reviewed, never persistent software-wrapped identity private keys.
[Android cryptography](https://developer.android.com/privacy-and-security/cryptography).

D) Hardware-backed RSA-OAEP key transport is possible on older devices, but
not recommended as the legacy design: static-recipient transport has no
automatic forward secrecy, and AndroidKeyStore OAEP MGF1 digest defaults
differ from other providers (SHA1 vs main digest). No accidental parameter
fallback, raw decrypt endpoint or novel RSA protocol. [Android cryptography,
OAEP](https://developer.android.com/privacy-and-security/cryptography).

E) Standard HPKE ([RFC 9180](https://www.rfc-editor.org/rfc/rfc9180)) offers
P-256 KEM and standardized AEAD/KDF composition, but it does not by itself
provide replay/downgrade prevention or the full mutual QR ceremony, durable
revocation, relay admission or forward secrecy against receiver long-term key
compromise. It is not a drop-in CMDC1 suite. Prefer reusing the reviewed
protocol with an explicitly versioned standard P-256 profile after review,
rather than inventing encryption around RSA or claiming HPKE resolves all
requirements.

## 4. Authority and capability are separate

Issuer must retain strict current CMDC1 schema/signature acceptance, reject
foreign algorithm/key/profile claims, and not issue a pairing/sync grant by
SDK alone or local UI claim. Future design requires separately versioned
issuer schemas and explicit per-profile admission, tested on both old and
new parsers (unknown schema never accepted as old). Preserve application
license/account/device scopes across profiles; real PC/phone authority,
peer verification, owner consent and local independent-monitor authority
remain distinct. Server/relay is not a key escrow service; no arbitrary
commands, untrusted URLs or personal documents accepted. No implicit
approval of a less protected device based on registration or owner election
to support old OS. Unknown capability, absent attestation if policy requires
it, incomplete pairing or revoked consent remain blocked. UX: "Подключение
к ПК недоступно на этом устройстве. Локальные функции доступны при действующей
лицензии." Offer a supported device, not disable protection.

## 5. Existing exact source references and integration order

- [Application packaging](https://github.com/alexandervdanchenko-ai/Court/blob/5be7361c6426ccefbd339fd24cd4caf0fd8157d3/android/app/build.gradle.kts)
  blob 016d55f1e78939a6f86580f732535e575ef96587; catalog
  [versions](https://github.com/alexandervdanchenko-ai/Court/blob/5be7361c6426ccefbd339fd24cd4caf0fd8157d3/android/gradle/libs.versions.toml)
  explicitly min26, compile/target36. Reader flag false; empty origin, do not change.
- [Device proof acceptance](https://github.com/alexandervdanchenko-ai/Court/blob/5be7361c6426ccefbd339fd24cd4caf0fd8157d3/docs/ANDROID_DEVICE_PROOF_ACCEPTANCE_CONTRACT.md)
  blob f37cfceba158211cac123b72fe82166e5acf5748 explicitly rejects unsupported
  API<33 for Curve25519; actual test requires separate device authorization.
- [Release acceptance matrix](https://github.com/alexandervdanchenko-ai/Court/blob/5be7361c6426ccefbd339fd24cd4caf0fd8157d3/docs/MOBILE_SYNC_RELEASE_ACCEPTANCE_20261227.md)
  blob 0087f2e99f857d3cd4077a6288c9e39f226b302d.
- [Commercial packaging](https://github.com/alexandervdanchenko-ai/Court/blob/5be7361c6426ccefbd339fd24cd4caf0fd8157d3/docs/ANDROID_COMMERCIAL_PACKAGING_PREFLIGHT_3834.md)
  remains admission check, not crypto approval.
- [Scheduler boundary](https://github.com/alexandervdanchenko-ai/Court/blob/5be7361c6426ccefbd339fd24cd4caf0fd8157d3/docs/COMMERCIAL_ANDROID_INDEPENDENT_MONITOR_SCHEDULER_PRIVATE.md)
  contains dormant JobScheduler port, service absent, no invoker.

Coordinated with the independent issuer design audit, which confirmed the current
CMDC1 pairing exact source ref 39ae6a1 uses Ed25519/X25519. The existing
accounts.py blob 1eac799d79b593beb11887f44ceb96c63190e931 at c9e303c holds
desktop permit token_hash/install_id/lease/release; mobile_authority.py blob
869b865b8a973eeee404dc94e8079ef6f4781bd7 is legacy bearer authority.
Status authority blob 3c6264654bdde53173e18d7b51d3e7c509dc73e7 at parent
aa161e9ecf32a837e296a4a1d8eb3f95bbbc5120 scopes status/logout exclusively.
These sources are references from that separate audit, not independently
re-executed here. Future issuer binding records must distinguish provider
policy revision, suite and exact role/key/account/PC-phone capability,
independently authenticated compatibility decision and signer pin version.
Never reinterpret status, login, legacy bearer or desktop permit as a new
pairing grant.

Integration: retain exact modern fixtures; define and review versioned
issuer/endpoint capability policy with mobile-sync owner; agree legacy
security requirements before choosing alternate session design; implement
separate native provider capabilities then local authority/UI boundary;
complete standalone older-OS tests; complete Android/PC cross-platform
known-answer and negative tests of supported profiles; only later build one
legitimately signed APK and test approved device profiles. No old profile
activation until all gates pass.

### Required checks (not executed)

1. Synthetic canonical and real native public operations on each profile:
   unsupported OS/provider, nonexportable key handle, correct authorized
   operation, actual security level; verification interoperability between
   PC and Android; distinct key roles/signing vs agreement; no private key
   printing/extraction. Physically validate representative old vendor TEE
   devices and API31/33/newer, not only emulator. Test key invalidation and
   interrupted enrollment on separately authorized disposable device.
2. Versioned protocol/issuer rejection matrix: unknown/mixed profiles,
   altered capability declaration, missing mutual confirmation, device or
   role mismatch, stale generation and revoked approval, re-pair, expiry,
   interrupted acknowledgement, loss of local authority, no silent fallback,
   legacy parser rejects new schema and vice versa; unchanged modern test
   corpus must pass byte-for-byte. Independent audit of cryptographic claims.
3. Native lifecycle: actual local calendar/registry on API26–30, OS job
   restrictions, permissions denied, long suspend/restart, unpaired device
   still uses its own licensed data when available, no phantom sync/PC work,
   clear unavailable state, license expiry blocks protected features without
   erasing file data. Pairing capability failure never erases local data.
4. Production acceptance is separate: exact signed release APK and same
   signer continuity, reviewed merged manifest, physical upgrade/preservation
   and isolated authority/relay pilot. Current source-only proof does not
   establish any live route, actual pairing, job execution, release signing
   or distribution readiness.
