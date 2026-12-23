# Local licensing readiness gate

The existing unauthenticated /api/health reports only liveness and the
public protocol format. It can still return 200 if a signing key has been
damaged after startup. Do not mistake that response for service readiness,
and do not add a public readiness endpoint exposing diagnostics.

The independent server/deploy_readiness.py is a local, manually invoked
Linux probe for the previously defined licensing-only pilot. It first
requires the fixed-path licensing-pilot preflight; it does not start the
application, create a database, migrate a schema, open a listener, make
HTTP requests, send mail or activate payments.

The operator must configure COURTMON_LICENSE_PUBLIC_KEY_SHA256 as the
lowercase SHA-256 digest of the Ed25519 public key's DER SubjectPublicKeyInfo
(the same public key pinned in the intended desktop release), obtained
through the approved build/release process, not by trusting the live server.
Do not place private key bytes in that variable. The probe verifies the
private key's type and matching public digest, rejects the known development
key, and performs an in-memory non-entitlement signing self-test. It does
not print key data, digest, signature, DB path or contents.

The DB connection uses SQLite mode=ro, query_only, bounded quick_check,
required core licensing/account/payment-schema columns, and foreign_key_check.
It deliberately does not ignore WAL or instantiate application Storage,
so it cannot silently initialize/migrate a missing database. SQLite may
coordinate normal read-only WAL sidecars. It is not a full database audit,
backup, recovery, or performance test.

When run under the intended unprivileged Linux service account after
preflight, stdout is only {"ready":true} or {"ready":false}, with exit 0
or 2 respectively. Keep the probe local, not an unauthenticated HTTP
endpoint or a frequent public health target. Separate preflight can provide
sanitized diagnostic codes. Do not automatically start/enable any service
on success and do not point this tool at real data before deployment approval.

The test builds a new synthetic database and generated Ed25519 key in a private
temporary folder and uses only Flask test_client for existing /api/health
and /api/pubkey. It demonstrates liveness remaining true after key damage,
while the local readiness probe fails. No real VPS, apps or credentials are
involved. Actual Linux service owner, pin provisioning, filesystem,
operational backup, TLS/DNS, firewall, and runtime acceptance are pending.
