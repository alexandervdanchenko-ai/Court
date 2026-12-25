# Separate private staff pilot — review gate, synthetic/read-only only

Base: exact commercial C908 `e52903b0e0d1f6e5ebdf9dd29c011d256cf0dcb3`.
This candidate does **not** change the licensing-only stage, its `run:app`,
preflight, database, key, networking, package, or production installation.
It has not been installed or started on a VPS. No permission to deploy
it publicly, process real payments, manage real subscriptions or customers.

## Isolation and entrypoint

The prior private staff lab proved actual UI/auth in a test-only Flask
worker. This candidate adds a separate fixed WSGI import
`private_staff_run:app`, dedicated admission `private_staff_pilot.py`,
direct TLS Gunicorn config and review-only systemd template. The latter is
not an installer. A direct run under an ordinary or root account cannot
admit the service; only Linux user `courtstaff` with distinct fixed paths
and stage. Do not copy the existing `courtlic` account, database, key,
configuration, service file, backup or secrets. Do not add `courtstaff` to
the licensing group. Separate application checkout, venv and package
allowlist, root-owned code files/directories (no service write access),
separate root-owned config directory, service state 0700:

| Path | Expected |
|---|---|
| /opt/courtstaff/server | root-owned reviewed source; not writable by service |
| /var/lib/courtstaff | courtstaff:courtstaff 0700 |
| /var/lib/courtstaff/synthetic-staff.sqlite | courtstaff, regular 0600, one link |
| /etc/courtstaff | root:courtstaff 0710 or 0750 |
| /etc/courtstaff/staff-pilot.env | root 0600, systemd injects; no service read |
| /etc/courtstaff/synthetic-signing.pem | courtstaff 0600, unique synthetic Ed25519 key |
| /etc/courtstaff/tls-cert.pem | courtstaff 0600, dedicated self-signed leaf |
| /etc/courtstaff/tls-private.pem | courtstaff 0600, matching dedicated TLS key |

The fixed unit uses one synchronous worker at 127.0.0.1:8443 with direct
TLS, no access logging, no proxy protocol, no forwarded scheme headers
or IP trust. It explicitly denies access to /opt, /etc and /var/lib
courtlic and allows only localhost IP at service sandbox level. No generic
public reverse proxy, no public DNS record or Nginx route, no public
port forwarding. `Restart=no` on any admission/error. Verify actual systemd
and Gunicorn behavior before accepting; source alone does not prove it.

The environment is separate. Required values (keys/pins are inert
placeholders, generate only during explicitly approved dedicated bootstrap):

```
COURTMON_PRIVATE_STAFF_STAGE=private-staff-synthetic-readonly
COURTMON_LICENSE_MODE=production
ADMINCENTER_DB=/var/lib/courtstaff/synthetic-staff.sqlite
LICENSE_PRIVATE_KEY=/etc/courtstaff/synthetic-signing.pem
PUBLIC_BASE_URL=https://courtmon-staff.localhost
STAFF_DASHBOARD_ENABLED=1
STAFF_MFA_FERNET_KEY=<unique protected fixture Fernet key>
COURTMON_LICENSE_PUBLIC_KEY_SHA256=<unique fixture signer SPKI DER sha256>
COURTMON_STAFF_TLS_CERT_SHA256=<exact dedicated leaf certificate DER sha256>
```

No licensing-pilot stage, payment/SMTP/Webhook or runtime override
variables. No provider credentials. Internal production mode here means
existing initialized DB, explicit private signing key and fiscal payment
creation denied; it is **not** production readiness.

## Offline fixture bootstrap acceptance (not executed against any server)

Use a fresh dedicated 0700 state directory. Create the DB with O_EXCL,
never overwrite or import any backup. Generate fresh synthetic Ed25519
signer, dedicated TLS key + short-lived self-signed host leaf, and separate
Fernet MFA key. Require exact cert SAN DNS courtmon-staff.localhost, non-CA,
serverAuth, currently valid, matching key. Record only public SHA256
fingerprints out-of-band. Use the actual C908 factory in isolated
development bootstrap process with explicit fixture key and no listener;
register one exact dummy customer
`synthetic-customer@example.invalid` through the local fixture challenge
and completion, create two staff test identities
`synthetic-owner@example.invalid`, `synthetic-support@example.invalid`
via existing Staff.create_staff (unique passwords and authenticator seeds,
owner enters enrollment through a protected local console; never log
or copy values into source, shell history, chat, shared settings or
GitHub). Setup `_courtmon_private_staff_marker(kind TEXT NOT NULL)`
with exactly `courtmonitor-private-staff-synthetic-v2`. This is a fixture
marker, not an authority for imported data. Verify actual seven-day trial,
2000.00/30 days/one-seat tariff, no payments/receipts/relay/session customer
data, and no existing licensing state. The bootstrap process is separate
from WSGI; entrypoint does not initialize a missing or empty DB. The exact
native fixture test demonstrates this process programmatically with random
throwaway secrets. Enrollment on a real VPS and owner device remains a
separate reviewed action. On restart only staff authentication state may
persist; old TOTP replay is denied. Any WAL/SHM/journal at admission is a
fail-closed stop pending explicit offline inspection, not deletion.

## Private transport acceptance

Existing origin verification permits HTTPS default/443 only. Do not
weaken it for a local port. User browser origin is strictly
`https://courtmon-staff.localhost/staff`, no :8443. A separately reviewed
dedicated SSH forwarding identity should have no shell/session
(MaxSessions 0), no agent, X11, PTY, remote forwarding or tunnel device,
local forwarding only and PermitOpen 127.0.0.1:8443. The user-controlled
local tunnel binds **127.0.0.1:443 only**, to VPS loopback 8443. SSH host key
verification mandatory using trusted out-of-band fingerprint, no bypass.
Example conceptual invocation (not an instruction to run before review):
`ssh -N -L 127.0.0.1:443:127.0.0.1:8443 <dedicated-forward-account>@<verified-host>`
with `ExitOnForwardFailure=yes` and strict host-key checking. Never use
the administrative root SSH key for browser access. If local port 443
is unavailable, stop; no insecure HTTP or arbitrary-origin fallback.

Before using browser, independently compare actual leaf DER SHA256 to the
trusted out-of-band pin and validate hostname and TLS chain. Dedicated leaf
trust should be scoped to a dedicated browser profile if supported;
do not weaken CA verification system-wide or click through a certificate
warning. Confirm DNS/hosts resolves only to loopback (no public record)
and actual browser accepts exact host. If browser cannot safely trust
this leaf, stop and design a separately trusted internal CA, not bypass.
No real browser trust, local tunnel, Gunicorn socket, systemd, client
certificate acceptance or VPS firewall tested here.

WSGI rejects non-127.0.0.1, non-HTTPS, wrong Host, forwarded/proxy/rewrite
headers, Authorization header, and paths/methods outside explicit allowlist
before Flask. Only staff read-only GET/HEAD routes and exact same-origin
MFA login/CSRF logout are accepted; all account registration, activation,
license change, report import/change, public pages, payment, webhook,
health/pubkey, relay and unknown paths are denied. Existing MFA/Secure
HttpOnly SameSite cookie, CSRF, owner/support roles maintained. Actual
staff UI shows unmistakable synthetic read-only banner and omits mutation
controls. Owner-only finance/audit views show fixture data (zero finance);
support cannot access global finance/audit. This is a business read-only
pilot: staff sessions, MFA replay markers and throttling may write to the
private fixture DB, not subscriptions or payment records.

## Next gate, before starting this separate service anywhere

- Reconstruct exact private branch runtime allowlist; exclude server/tests,
  all development keys, all data, secrets, desktop/mobile, logs.
- Verify unit with actual Linux systemd and installed pinned Gunicorn
  (`--check-config` and controlled disposable service); verify its TLS
  callback contract, no implicit scheme/proxy trust, exact loopback bind,
  separate UID/GID, inaccessible licensing files, and no external ingress.
- Actual controlled offline synthetic direct HTTPS GET/login/logout and
  restart; wrong hostname/pin/cert, forwarded headers, untrusted origin
  and replay are refused; verify no real public listener or reverse proxy.
- Actual dedicated restricted SSH forwarding and browser certificate/
  MFA enrollment under owner review. No system-wide trust exceptions.
- Verify licensing loopback health/public key independently and /staff404
  on original service. Verify original DB and key remain untouched.
- Private backup/restore test of fixture only; no off-host/production
  backup claim. Close service and remove private temporary enrollment
  artifacts after pilot if requested.

## Eventual real administration — not implemented

Do not attach this synthetic worker directly to canonical licensing DB,
share DB file/SQLite WAL or copy the real licensing signing key to staff.
A real owner dashboard should use a separate authenticated read projection
and a least-privilege canonical command boundary, ideally local Unix socket
with peer credential check. The licensing service remains sole writer and
sole signing authority. Explicit owner re-auth/MFA and CSRF, exact account
identity, expected prior state, bounded command allowlist, one-time operation
ID/idempotent transaction, immutable audit record, no arbitrary SQL, no
manual simulated payment credit, and clear response/reconciliation are
mandatory. Support must not inherit owner commands or finance totals.
Real customer/payment operations, canonical DB migration and public
distribution require independent acceptance and user approval.

## Evidence

Unprivileged Linux native exact 8 unittest cases passing, no skip, actual
Flask routes, MFA/replay persistence and actual OpenSSL TLS MemoryBIO
handshake with exact pinned leaf/hostname, refused incorrect cert/pin/key.
Socket connect, connect_ex, bind, listen and DNS denied throughout test;
no actual network. Also Node syntax check on changed staff.js. The direct
WSGI test first proves current wrong OS identity denied, then models only
courtstaff identity and fixed tree metadata while real application, DB,
TLS and pin checks run on isolated temp artifacts. Gunicorn/systemd are
not exercised by this test; no actual service, browser or server accepted.
