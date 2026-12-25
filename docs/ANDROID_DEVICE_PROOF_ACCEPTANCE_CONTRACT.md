# Android physical-device proof capability acceptance (not executed)

The Java17 JVM fixture at `69ef88d` demonstrated the synthetic Python protocol
wire primitives, not device support. This instrumented test is an additional
explicitly opt-in future capability gate. No production source, UI, account,
reader, sync route or signing setup changes; only test APK resources and test
dependencies already pinned in the core. Do not execute it against a working
user installation; use a disposable authorized test/emulator profile.

Official evidence: [Android Keystore system](https://developer.android.com/privacy-and-security/keystore)
explains key generation using provider and key authorization; [KeyMint versions](https://source.android.com/docs/security/features/keystore)
identifies Curve25519 support introduced in Android 13 KeyMint v2; [KeyProperties](https://developer.android.com/reference/android/security/keystore/KeyProperties)
marks key agreement purpose API31. [AOSP Curve25519 CTS](https://android.googlesource.com/platform/cts/+/refs/heads/master/tests/tests/keystore/src/android/keystore/cts/Curve25519Test.java)
uses AndroidKeyStore `EC` generator plus `ECGenParameterSpec` for the precise
Ed25519 signing and X25519 agreement curves, and standard JCA Ed25519/XDH
operations. The platform implementation and verifier availability are separate;
a newer provider can still fail actual acceptance. This contract does not
substitute another key provider or another curve. API <33 is explicitly
unsupported for this Curve25519 acceptance path, with no silent fallback.

Only run after explicit device test approval with instrumentation option
`deviceProofAcceptance=true` (otherwise test skips, not a passing acceptance).
`DeviceProofCapabilityTest` has two tests:

1. Generate opaque test-only Ed25519 and two X25519 handles under three fresh
   random aliases in the test profile; reject preexisting alias collisions.
   Verify exact curve SPKI public material, private handle has no export
   format (never call private getEncoded), correct AndroidKeyStore KeyInfo
   alias/purpose. Report only API/purpose/security level, no key bytes or
   signatures. Sign the canonical synthetic transcript and verify the proof
   plus wrong role rejection. Both XDH sides must derive the same nonzero
   32-byte value, clear it in finally. Delete only the three reserved aliases
   in finally, verify each gone, fail on cleanup error. This is capability,
   not attestation/hardware-backed guarantee; a forced process death may
   leave only disposable test aliases, never scan/delete other aliases.
2. Reuse an exact byte-for-byte public Python lab fixture in androidTest assets
   (pinned SHA-256). Verify signed transcript on actual device JCA, derive
   known-answer X25519/HKDF directional keys and decrypt exact AES-GCM frames.
   Public test labels derive temporary known-answer scalars in memory, not
   real device/private keys. No fallback provider or raw production key.

The target's min SDK remains 26. Unsupported or failing provider reports
explicit diagnostic, not a fake passing result. If Ed25519 verification or
nonexportable X25519/Ed25519 is absent, a reviewed compatible production
protocol must be designed and version-negotiated; no downgrade or software
key workaround is authorized by this test. Hardware-backed level policy,
owner consent, genuine server trust, enrollment/revocation, iOS and actual
end-to-end transport acceptance remain independent gates. No actual device,
emulator or APK run was performed for this source-only stage.
