# Private staff pilot boundary — synthetic only

Base `e52903b0e0d1f6e5ebdf9dd29c011d256cf0dcb3` (C908),
tree `46596d33af9daea0669fdf9bbbf97cac6cfb903d`.

## Decision

Do not change the existing licensing-only WSGI admission. It explicitly
rejects staff activation, MFA key, payments and SMTP, and this remains
verified. A separate private admin mode is needed for an actual server.
This branch adds a **test-only read-only staff worker** under server/tests,
not a new deployable service, global WSGI app, listener, public endpoint,
license administrator, real database access or production payment path.
It is excluded from the verified 35-file licensing runtime archive.

The worker uses real existing Flask /staff rendering/authentication on an
explicitly dedicated fresh synthetic database only. It refuses root or
non-POSIX execution, missing exact synthetic stage and production internal
mode, public origin, missing MFA secret, provider/SMTP/runtime overrides,
wrong paths, root not private/current-owner, linked or unprivate DB/key,
wrong public key pin or SQLite readiness, missing marker, nonfixture
identities or any existing payment, account/staff session, report, license
or installation state. Only the exact three dummy identities (one trial
customer, one owner, one support) are admitted in the fixture; no real user
or arbitrary customer backup is allowed. A marker is not authority for an
untrusted arbitrary DB. Production internal mode disables new charges.

An outer WSGI boundary rejects requests **before** dispatching any app
hook/route unless direct loopback address, HTTPS scheme and exact synthetic
Host are present; no forwarded/proxy headers, Authorization or path prefix
are trusted. Only exact staff read endpoints plus three staff CSS/JS assets
and staff login/logout are admitted. POST requires exact Origin, in
addition to existing session/CSRF/MFA checks. All account, payment, license,
relay, public health, nonallowlisted static and staff management/import
routes are denied. Owner/support financial aggregate scope follows existing
staff authorization. Owner mutation buttons are intentionally not usable in
this read-only lab; this is not a claim that full admin operations have been
accepted here. Actual production support per-account financial scope still
needs separate review before customer data.

## Exact native evidence

Linux uid1000; exact 35-file runtime allowlist plus two test-only files,
37 raw source blobs checked before and after. **7 exact unittest tests
passed, zero skipped.** Actual Flask test-client owner/support login with
TOTP, Secure/HttpOnly cookie, owner summary and support financial denial;
logout requires CSRF and same origin; other hosts, HTTP, remote addresses,
forwarded headers and extra routes denied; owner cannot extend licenses
or import reports in this read-only worker; missing MFA/stage/pin, unsafe
permissions/links/marker/payment row and unchanged licensing preflight
denial verified. Python network, DNS, binding, listener and Flask.run
blocked. Only short-lived generated synthetic signing/MFA credentials
and test database used; no actual VPS/service/certificate/network.
Native log SHA256:
`d4073dec1f817c790d1fb9bc2145058aa001829f9f5cfe2ae43a63986ef080de`.
New lab blob `6c7bce6747a757047b925dca045699d720732cde`;
test blob `533d9c381b5d22097b7a114044a68ebf7c88608e`.

## Future private VPS admin deployment (not implemented)

1. Leave existing courtlic licensing-pilot environment unchanged. Separate
   reviewed admin service mode and entrypoint, distinct unprivileged
   service identity and root-controlled environment, no shared production
   DB or signing-key privileges by default. For initial live observation
   use a consistent read-only snapshot and review data minimization;
   owner mutations later need a separately authorized transactional API.
2. Dedicated operator-only access: bind only loopback on a separate port,
   authenticated SSH tunnel, or equally isolated explicitly reviewed
   direct TLS worker. Never expose /staff or /api/staff through a public
   vhost, and do not trust arbitrary forwarded headers. A local tunnel is
   not proof of HTTPS. Existing Secure __Host cookie and trusted-origin
   policy require actual valid HTTPS and exact canonical host; nondefault
   ports need an explicit reviewed origin design. Use approved certificate
   or explicitly trusted private CA, not disabled TLS verification. The
   synthetic .invalid hostname cannot become a real production origin.
3. Dedicated owner/support credentials and encrypted MFA key with
   independent secure custody; enforce MFA enrollment, revocation,
   authenticated origin, CSRF, least privilege and sanitized audit.
   Explicitly review per-account finance visibility and operator rights.
4. Actual network bind, TLS trust, SSH access restrictions, host firewall,
   service user/permissions, backup/restore, logs and real browser flow
   must be verified before an admin service starts. No production merchant,
   SMTP, payment QR or customer access until separately approved.
   No simple flag change or reuse of development Flask satisfies this gate.

The existing licensing pilot can proceed independently when its own
real VPS prerequisites are satisfied; admin remains disabled there.
