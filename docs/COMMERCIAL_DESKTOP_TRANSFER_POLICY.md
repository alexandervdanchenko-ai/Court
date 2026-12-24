# Explicit desktop transfer: commercial source-only

Baseline 076108c used unconditional desktop session revocation for every successful password login,
even another PC. A new PC could make the old session unusable without a separate transfer confirmation,
although the 72-hour signed offline lease barrier prevented two active permits. Synthetic Flask/SQLite
baseline reproduced a normal second-PC HTTP 200 waiting_for_previous and old PC HTTP 403 replaced.

The server checks for a live unrevoked, unreleased, unexpired **different installation** within the same
BEGIN IMMEDIATE transaction as session issue/revocation, after credential validation. Ordinary login
returns HTTP 409 transfer_required, no token/license, no revoked session or released lease. Only a
literal JSON boolean transfer:true explicitly confirms transfer. The Windows commercial UI maps the
authenticated conflict to a typed local message and asks the user, default No, before a second request.
Cancel performs no transfer. Same-install login behavior remains unchanged. Web login is separate,
not a replacement. Prior explicit logout/password reset leaves the old signed offline horizon intact;
a new login can wait for an already-revoked previous session without revoking a live different PC.
All ordinary transfers still wait for previous release after drain, or signed lease expiry (up to 72h);
the permission is not accelerated by another login or new device type. No platform-specific extra PC seat.

The phone is not a second desktop. However, the current experimental personal_relay (disabled by default)
ties mobile_read credentials and node access to the parent desktop session; an **explicit** desktop transfer
or a same-install session replacement still interrupts that phone's relay access. It does not silently rebind or change token/node/keys. A refused
ordinary second-PC login now leaves both existing desktop and phone relay credentials untouched.
Do not enable relay for commercial release until independent phone authority is implemented/accepted:
one separately authenticated phone slot per account, its own expiry/revocation and password-reset semantics,
explicit trusted pairing/device replacement, stable account-level encrypted case-list identity with controlled
data/key migration, and account/tenant isolation. Do not achieve continuity by ignoring parent revocation or
giving a new PC access to old encrypted nodes. No real service, release channel, credentials or users used.
