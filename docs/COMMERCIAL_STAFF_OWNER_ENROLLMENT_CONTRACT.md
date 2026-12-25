# Protected owner enrollment: isolated synthetic contract (review only)

## Verified gap

Exact private synthetic staff pilot `70931deb2af99cc11f42efcc2df78a468c7adbbb` and commercial projection base `87bff4a8e49db6bced165bfeb0fec381502385ed`:

- `server/admin_tool.py:216–219` constructs Staff from the canonical store. Lines 222–237 and 253–262 create/reset MFA and print the TOTP seed to stdout. Interactive getpass covers the password only; terminal scrollback, stdout redirection, automation transcripts and remote logs are not a protected enrollment channel. The warning not to record the seed is not a guard.
- `server/admincenter/staff.py:21–23` defaults staff_users.enabled to 1; create_staff (pilot 112–122; current 113–123) commits enabled account before proof of enrollment and returns plaintext seed. reset_staff_mfa (pilot 140–152; current 141–153) updates encrypted seed, revokes old sessions and returns plaintext seed. Existing TOTP login/replay checking remains useful but does not prove a safe initial handoff.
- `staff_mfa.py` already encrypts seeds with Fernet and implements RFC 6238 verification. There is no recovery-code mechanism in these inspected staff paths. No real credential or account was inspected; this is source evidence.

## New bounded fixture

The new test-only PendingEnrollment is a model of admission and recovery; it is **not wired** into CLI, production storage, web, projection or Unix service. It uses actual existing staff_mfa functions, in-memory ephemeral Fernet key and synthetic memory handoff. No owner account exists outside the test. The handoff object is an explicit test double; its identity acknowledgment does not prove any real secure delivery.

Expected state: exact local attempt identity; seed issued once to independently proven protected sink, never stdout/chat/log; pending disabled until exact capability + current TOTP confirmation; five invalid attempts or expiry abandon; uncertain delivery does not repeat; only confirmed protected backup-code delivery enables; stored recovery entries are keyed digests, no plaintext. Recovery is deliberately restrictive: a single valid recovery code starts a locked recovery state, revokes session generation, invalidates all codes and old seed; it never creates an owner login, session or command permission. Test concurrent duplicate verification is serialized.

## Before actual independent staff owner provisioning

1. Keep licensing DB, WAL, signer and keys isolated; use dedicated staff auth storage and service identity. Do not execute legacy canonical admin_tool staff-create/reset for actual owner access.
2. An authorized local operator establishes a short-lived, single-use enrollment attempt for one owner, with authenticated owner-controlled protected device handoff (separately reviewed channel; no chat, stdout, command-line args, environment variables, logs, screenshots or shell history). Prove destination identity and permissions before issuing. No public registration, email seed, QR screenshot or automated disclosure. If handoff fails/uncertain, revoke pending attempt and require fresh explicit local authorization.
3. Persist enrollment disabled, nonce/capability digest, expiry, attempt count, encrypted seed, replay floor and exact transaction generation in staff-only DB. Deliver once using durable state transition, then accept current TOTP proof. Avoid holding DB transaction/locks across delivery; confirm atomic reservation and state transition under serialized transaction. Encrypt seed with separate protected key (0600 owner-only, no licensing signer); maintain revocation and failure audit with no credential content. Prevent concurrent replay, crash resend and restart recovery bypass.
4. Only then enable owner. Actual recovery codes: high-entropy independent random codes, protected one-time delivery; separate protected pepper/key, per-account domain binding, hashed entries, atomic consumption, rate limits and reset/revocation. Treat backup use as recovery request requiring explicitly authorized operator/owner proof and full re-enrollment, not direct administrative access. No automatic account takeover, fallback role or owner promotion. Never store raw codes server-side. The fixture's memory lock/epoch are not a durable transaction or real session revocation.
5. Native acceptance must show protected local handoff under exact ownership/permissions, no credential output in transcripts/logs, expired/replayed/duplicate/uncertain attempts blocked including restarts and concurrent requests; actual staff-only session revocation and isolation must be proven. The Unix peer proof and HTTPS/tunnel/owner-auth deployment are separate gates, public staff remains off.

No production runtime paths modified by this review. No VPS, real database, account creation, credentials or network operation.
