# Synthetic authenticated encrypted device channel

No HTTP route, deployment, actual device key or production bootstrap. The lab
explicitly enables the existing durable repository against disposable SQLite.
Unlike the earlier proof fence, the new path never calls `channel()` and
actually uses a proved key for synthetic PC/phone data round trips. Existing
trusted lab method remains for regression only; not a production alternative.

The caller authenticates the existing paid/device session and explicitly
confirms lab consent. An initial handshake can start with no generation;
a rekey pins the observed prior generation. Both parties generate ephemeral
X25519 keys; the server signs a domain-separated transcript with its pinned
synthetic Ed25519 key. Transcript binds owner, role, session/device digests,
client Ed25519 fingerprint, both X25519 public keys, server fingerprint,
current/new generation, random nonce, issue/challenge/grant expiry. Client
verifies pinned server signature and own expected identity before signing
under a distinct client-signature context. Server verifies client proof and
uses X25519 + HKDF-SHA256 with transcript hash and separate directional labels
for AES-GCM keys. Confirmation encrypted under server-to-client key binds
new generation + transcript hash; client derives its own AES keys, neither
is returned by server. No custom primitive or network transport.

SQLite retains one owner-role pending transcript digest/nonce digest/expiry;
server ephemeral key is only RAM and cannot be recovered after restart.
An independent Storage without that private key must begin a fresh handshake.
Completion checks durable pending and observed generation/authority in BEGIN
IMMEDIATE, verifies signature, derives keys, consumes pending, replaces
exact generation, clears old data nonce and binds public fingerprint in the
same transaction. No data channel until a post-COMMIT authority/generation
check. If new issuance or logout wins after COMMIT, no channel is returned;
no promise that bytes released earlier can be retracted. Lost response is not
proof of rollback. Existing durable channel closure is extracted only to
reuse its persisted nonce consumption, generation/session/expiry checks,
exact history transaction and post-COMMIT response fencing. Its trusted
single-key interface remains; new path supplies independent request/response
keys and verifies stored fingerprint binding on each admission. Both keys
exist only within server/client lab objects; no raw credential, private sign
key, X25519 private key, AES key, document or content in handshake/binding
rows. Existing link registry only stores the allowed public link data.

One pending row per owner/role; 60s maximum challenge; grant <=900s and current
authority expiry; same live session rekey does not extend grant. Expiry cleanup
up to 16 indexed DB rows and 16 memory slots per access. A crashed process
loses ephemeral context; reissue, no key recovery. Trusted server wall time,
plus monotonic within live objects; no backup rollback or OS process crash
claim. Separate official owner consent/identity, secure native Keystore and
iOS Keychain/hardware-key compatibility, pinned trust lifecycle/server key
rotation, audited transport, shared quotas, true multi-process crash/restart,
physical client interoperability and review of protocol are still required.
No external/public server identity is introduced or asserted. Test server
signing key is ephemeral, injected, never production.
