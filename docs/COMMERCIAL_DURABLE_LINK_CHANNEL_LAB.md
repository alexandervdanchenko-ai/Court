# Durable generation fence (synthetic lab only)

This isolated extension adds no route, release migration, device key storage or
remote bootstrap. `DurableLinkLab` is defined under `server/tests` and is not
registered with the application. An authorized lab explicitly opens it against
its disposable SQLite file. The old in-process `SharedLinks` is unchanged.

One row per account and role stores opaque SHA-256 generation, authorized
session/device digests, original issue/expiry, and one pending nonce digest/time.
No raw token, public/private device signing key, channel AES key, document,
party or URL enters the generation table. Issuance validates the existing
independent authority in BEGIN IMMEDIATE and replaces the row. A new desktop
does not rotate a phone row. Both independent Storage instances use the same
SQLite transaction to check the authoritative row and paid/session state.

A nonce is bound to the exact encrypted request, expires at 60 seconds, and
is consumed in a committed admission transaction before touching history.
The operation uses another BEGIN IMMEDIATE and repeats generation/authority
checks before and after the operation/response sealing. A short transaction
after COMMIT repeats those checks before returning. This denies a replacement
winning after nonce consume or after COMMIT. It cannot retract bytes already
released or guarantee the time of remote delivery. A failure after COMMIT
is not proof of rollback: retry the exact original base/operation using a new
challenge in the active channel. A failure after admission leaves that nonce
spent even if the operation rolled back. Lost challenges are replaced.

One stored row/channel, one nonce, no per-case cap. New issue removes at most
16 expired generation rows using an expiry index. Foreign-key and exact
schema verification fail closed; this is not an authoritative tamper-proof
external journal. SQLite storage must be coherent and shared, and expiry
requires trusted server wall time (within a live handle also monotonic). A
process restart cannot recover a lost in-memory AES key; explicitly reissue.
Retained handles observe durable replacement and nonce consumption through
new SQLite connections. The synthetic tests exercise two Storage instances;
separate OS-process scheduling, crash failover, backup rollback, remote key
proof, rate limiting, cursor continuation and transport signature integration
are not established by this draft. No production activation is authorized.
