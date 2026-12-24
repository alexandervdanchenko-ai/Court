# Personal LAN: adversarial access lifecycle acceptance

This regression suite exercises the actual Python server dispatch, HTTP routing,
native ephemeral certificate creation and AES-GCM envelope using synthetic
records and a stub listener. No socket is bound, no live databases, device
tokens, real case data or persistent trust are used.

## Native checks

- Concurrent claims of the same one-use QR have exactly one winner.
- Stolen expired QR, revoked/not-yet-used invitation and all-device revocation
  cannot reach the account guard or source. Wrong-device bearer also fails
  before source access.
- Wrong node, wrong account, expired guard and lease expiry during source read
  deny access; the last condition does not increment server sequence.
- Stop while a provider is producing data denies the response with no new
  ciphertext or sequence. Native server lifecycle through a fake HTTP
  listener generates a new certificate pin, node and per-device key after
  restart; old tokens/invites fail, sequence starts at one for a fresh pair.
- AES-GCM reference v3 decoder rejects wrong device key, changed node/record
  AAD and tampered ciphertext. Only expected projection is exposed.
- HTTP responses explicitly disallow caching and access lease cannot exceed
  the paid term. Duplicate/conflicting Content-Length or Transfer-Encoding
  is rejected before authentication dispatch. The original baseline failed
  duplicate Content-Length because an empty value meant both absent and
  duplicate; the corrected transport passes this test.
- Ungranted/default local readers never receive v5 details. Both old
  unclaimed and old claimed basic QR grants remain v4 if current server
  scope later expands. A new explicitly detailed grant can receive v5 only
  for its own bearer; suppressing current scope downgrades even that grant.
  Commercial/cloud strict v3 remains unaffected.

- Invalid or oversized v5 projection is a transient 422, not 403 access
  revocation. No sequence is assigned and no ciphertext escapes. The same
  grant remains valid for a subsequent correct snapshot (sequence one).

Native Windows Python 3.12, 13/13 tests passed with corrected personal_lan.py
blob 3486b06f7cbe11e89a8582ca2968e5015147551f. No actual TLS client socket or
mobile UI is tested: certificate identity is native, socket layer stubbed.
 
## Remaining trust gates

Current QR is a time-limited bearer invitation containing a device identifier,
key and pin. Sharing a still-valid QR could let the wrong physical phone claim
it first. One-use and expiry prevent replay but do not authenticate hardware
identity. Before durable automatic trust, require a pending pairing flow with
a fresh short confirmation code on both PC and phone, explicit PC confirmation
of the intended device, token only after confirmation, denial/timeout cleanup
and no further prompts after successful approved pairing. A trusted-device
key should be protected by the device keystore, bound to the recorded grant
and revoked when the device or key rotates. Scope change should stop/restart
the local session, not silently expand previously issued invitations.

Do not add automatic rediscovery that trusts hostname/IP/mDNS alone; any
candidate endpoint must present the already-approved key/pin and a fresh
bound challenge, with replay/expiry and account scope checks. Pin or identity
changes require fresh user confirmation, not silent fallback. Cached client
snapshots require authenticated expiry and sequence checks, and malicious
replayed or tampered records must not reset access or freshness. These are
future actual mobile/device acceptance checks; the synthetic server test is
not proof of durable trust, real TLS pin enforcement or device cache policy.
