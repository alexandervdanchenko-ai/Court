# FirstVDS Ubuntu licensing-only pilot — operator runbook

Exact source: `e52903b0e0d1f6e5ebdf9dd29c011d256cf0dcb3` (C908),
tree `46596d33af9daea0669fdf9bbbf97cac6cfb903d`.
Target supplied by owner: clean Ubuntu 24.04, 1 CPU, 2 GB RAM, 40 GB.
No production deployment has been run by the preparer.

## Scope and stop conditions

This reviewed service is a **licensing-only pilot**. Production startup
explicitly rejects enabled staff dashboard, staff MFA key, SMTP, payment
credentials, debug, non-loopback host, runtime overrides and invalid origin.
Do not bypass: the current /staff owner/support UI is NOT deployable under
this pilot's exact admission contract. No public admin, real registration,
customer data, payment QR or fiscal activity. A separate reviewed admin
deployment mode, genuine FQDN/TLS, provider terms and owner approval remain
required. Do not invent a hostname to pass validation: confirm a real domain
owned by the operator and its DNS/TLS plan. No customer accounts needed for
initial local health.

## Exact transfer artifact

`courtmonitor-licensing-pilot-e52903b.tar.gz` (111982 bytes),
SHA256 `62ad009f037b6ad9b5119fa991f4a047c6fe1e43773871ed89d48a337b6f10ef`.
Adjacent `SHA256SUMS` SHA256
`2bc12c311f89060a7a835fd0f2654e5184634ed1f1ec452053f2dd6d1109e6a2`;
`runtime-inventory.json` SHA256
`4728d80eefc8e8714e416d8c0c5b62863c0b646a028f50eb403c8f7af6115a29`.
The archive contains 35 regular files only: server/admincenter Python/static
sources, run.py, deploy_preflight.py, deploy_readiness.py, requirements.txt,
and reviewed service template. No server/keys (including development private
key), test scripts, desktop/mobile source, environment files, secret or DB.
The dormant shared-link and payment fixture modules are not active routes.
Archive members are relative paths, mode 0644, no symlinks or traversal.
Both archive contents and SHA manifest were checked independently.

On the new server, upload via the operator's authorized secure transfer to
a **new** private staging directory. In that directory:

```sh
umask 077
sha256sum courtmonitor-licensing-pilot-e52903b.tar.gz SHA256SUMS runtime-inventory.json
# Compare against the three hashes above before extracting.
mkdir extract
tar -xzf courtmonitor-licensing-pilot-e52903b.tar.gz --no-same-owner --no-same-permissions -C extract
cd extract
sha256sum -c ../SHA256SUMS
find server -type f | wc -l   # exactly 35
```

A missing/changed file, unexpected member or existing target aborts. Do not
copy a Git checkout or development signing key onto VPS.

## Install prerequisites and private paths

Operator Bash root shell, confirmed clean server, no existing CourtMonitor
installation. If any of these paths or the courtlic account already exists,
stop and review rather than changing its permissions or overwriting data.

```sh
apt-get update
apt-get install --no-install-recommends python3 python3-venv openssl ca-certificates curl
getent passwd courtlic && { echo 'STOP existing service account'; exit 1; }
for p in /opt/courtlic /var/lib/courtlic /etc/courtlic; do
  [ ! -e "$p" ] && [ ! -L "$p" ] || { echo 'STOP existing path'; exit 1; }
done
useradd --system --no-create-home --user-group --shell /usr/sbin/nologin courtlic
install -d -o root -g root -m 0755 /opt/courtlic
install -d -o courtlic -g courtlic -m 0700 /var/lib/courtlic
install -d -o root -g courtlic -m 0750 /etc/courtlic
# Run from verified staging extract directory. Do not preserve the
# private staging directory's 0700 permissions in root-owned runtime.
umask 022
find server -type d -print0 | while IFS= read -r -d '' d; do
  install -d -o root -g root -m 0755 "/opt/courtlic/$d"
done
find server -type f -print0 | while IFS= read -r -d '' f; do
  install -o root -g root -m 0644 "$f" "/opt/courtlic/$f"
done
# Verify installed tree against the staging SHA256SUMS again.
python3 -m venv /opt/courtlic/.venv
/opt/courtlic/.venv/bin/python -m pip install -r /opt/courtlic/server/requirements.txt
/opt/courtlic/.venv/bin/python -m pip check
```

Requirements direct pins: Flask 3.1.3, cryptography 50.0.2, gunicorn 23.0.0,
requests 2.34.2. Use approved package sources; do not silently substitute
dependencies on installation failure. Transitive hash-locked wheel set is
not included. Existing 2-worker systemd template is preserved; resource use
on the actual 1 CPU/2 GB VPS is unmeasured.

Root must own code and service definition; application runs only as courtlic.
Do not relax state or key/environment permissions. No PYTHONPATH, debug,
Gunicorn argument overrides or shell-loaded secrets in service config.

## Offline first initialization

Only on acknowledged empty pilot. Do not use production factory to create
a missing DB. Bootstrap must run offline with ephemeral signing key,
no listeners/providers/mail, no customer rows. Operator sets ORIGIN to the
confirmed actual HTTPS origin (without path/query; not a placeholder).

```sh
# Example only: ORIGIN must already contain the confirmed actual origin.
test -n "$ORIGIN" || exit 1
cd /opt/courtlic/server
runuser -u courtlic -- env -i PUBLIC_BASE_URL="$ORIGIN" /opt/courtlic/.venv/bin/python -B - <<'PY'
import os, tempfile
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter import create_app

state = Path("/var/lib/courtlic")
db = state / "admincenter.db"
fd = os.open(db, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
os.close(fd)
with tempfile.TemporaryDirectory(prefix="bootstrap-key-", dir=state) as d:
    key = Path(d) / "temporary.pem"
    raw = Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption())
    fd = os.open(key, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
    os.environ.update(COURTMON_LICENSE_MODE="development",
                      LICENSE_PRIVATE_KEY=str(key), STAFF_DASHBOARD_ENABLED="0")
    app = create_app(db, public_base_url=os.environ["PUBLIC_BASE_URL"])
    store = app.config["STORE"]
    for table in ("firms", "personal_accounts", "payments", "staff_users"):
        assert store.conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0] == 0
    store.close_current()
print("EMPTY DATABASE BOOTSTRAP OK")
PY
```

If bootstrap fails, stop and preserve the newly created partial DB for
review. Never retry by silently deleting, truncating or replacing a database.
For later recovery, use a separately verified backup/isolated restore policy;
the synthetic backup tool is not a production backup utility.

## Dedicated pilot signing key and service environment

Generate a distinct pilot key once into the fixed private path; never use
the checked-in development key, never paste key contents or credentials
into chat, never overwrite a key. The public DER pin is not a secret.

```sh
test ! -e /etc/courtlic/license-private.pem && test ! -L /etc/courtlic/license-private.pem || exit 1
(umask 077; set -C; openssl genpkey -algorithm ED25519 > /etc/courtlic/license-private.pem)
chown courtlic:courtlic /etc/courtlic/license-private.pem
chmod 0600 /etc/courtlic/license-private.pem
PIN=$(openssl pkey -in /etc/courtlic/license-private.pem -pubout -outform DER | sha256sum | cut -d' ' -f1)
test "${#PIN}" -eq 64 || exit 1
test ! -e /etc/courtlic/pilot.env && test ! -L /etc/courtlic/pilot.env || exit 1
(umask 077; set -C; cat > /etc/courtlic/pilot.env <<EOF
COURTMON_VPS_DEPLOYMENT_STAGE=licensing-pilot
COURTMON_LICENSE_MODE=production
ADMINCENTER_DB=/var/lib/courtlic/admincenter.db
LICENSE_PRIVATE_KEY=/etc/courtlic/license-private.pem
COURTMON_LICENSE_PUBLIC_KEY_SHA256=$PIN
PUBLIC_BASE_URL=$ORIGIN
STAFF_DASHBOARD_ENABLED=0
EOF
)
chown root:root /etc/courtlic/pilot.env
chmod 0600 /etc/courtlic/pilot.env
```

Systemd reads root-owned environment; courtlic may lstat it but must not
read it. Do not chmod or copy its contents for the service user. No payment,
SMTP, staff MFA or runtime override variables. The fixed path and real
origin must pass `deploy_preflight.assess`.

## Start locally and verify

Use the exact reviewed template, not direct development Flask or
`admincenter:create_app()`. Install a unit only if its path does not exist.
The template uses User/Group courtlic, WorkingDirectory /opt/courtlic/server,
UMask=0077, ProtectSystem=strict, ProtectHome, ReadWritePaths limited to the
state directory, no capabilities, ExecStartPre readiness and two Gunicorn
workers bound 127.0.0.1:8000. WSGI import rechecks admission. Source
readiness checks metadata, private key pin and bounded SQLite integrity/FK
schema; it does not auto-create the production DB.

```sh
test ! -e /etc/systemd/system/courtlic-pilot.service && test ! -L /etc/systemd/system/courtlic-pilot.service || exit 1
install -o root -g root -m 0644 /opt/courtlic/server/deploy/courtlic-pilot.service.example /etc/systemd/system/courtlic-pilot.service
systemd-analyze verify /etc/systemd/system/courtlic-pilot.service
systemctl daemon-reload
systemctl start courtlic-pilot
systemctl is-active courtlic-pilot
ss -ltn | grep ':8000'
# Must show 127.0.0.1:8000 only. No public bind.
curl --fail --noproxy '*' http://127.0.0.1:8000/api/health
# {"ok":true,"format":"courtmon-license/1"}
curl --fail --noproxy '*' http://127.0.0.1:8000/api/pubkey | openssl pkey -pubin -outform DER | sha256sum
# Must equal PIN.
curl --silent --output /dev/null --write-out '%{http_code}\n' http://127.0.0.1:8000/staff
curl --silent --output /dev/null --write-out '%{http_code}\n' http://127.0.0.1:8000/api/staff/me
# Both must be 404. No real login/checkout or customer record.
```

On failure, stop service; use sanitized readiness status and root-only
local logs. Do not bypass readiness. Do not enable on boot until accepted
local smoke. No service/public exposure was tested remotely by the author.

## HTTPS and admin boundary

Do not publish Nginx or a default HTTP site automatically; Ubuntu package
installation may start its default listener. Once real domain, DNS, approved
CA-issued cert and exposure policy are ready, operator may separately stage
Nginx with **loopback-only** initial TLS listener and exact HTTPS names,
default deny. Do not expose ports or modify SSH/firewall by assumption.
Example local smoke vhost shape (real cert paths only):

```nginx
server {
    listen 127.0.0.1:8443 ssl;
    server_name CONFIRMED_FQDN;
    ssl_certificate /approved/path/fullchain.pem;
    ssl_certificate_key /approved/path/privkey.pem;
    location = /api/health {
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_pass http://127.0.0.1:8000;
    }
    location = /api/pubkey {
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_pass http://127.0.0.1:8000;
    }
    location / { return 404; }
}
```

Validate nginx -t, inspect listeners, use curl with correct DNS/resolve and
valid CA trust, never disable TLS verification. This local vhost does not
expose licensing operations, admin or payments; any later route exposure
requires explicit acceptance. Keep /staff disabled; **separate code review**
needed to support a restricted owner/admin mode with MFA and its own secure
access boundary. No provider, SMTP or fiscal activation.

## Synthetic evidence, not actual acceptance

Linux uid1000, exact runtime allowlist35 before/after hashes. Offline
O_EXCL bootstrap rejected reuse; zero firms/accounts/payments/staff rows.
Temporary bootstrap key disposed; distinct synthetic pilot key used.
Actual WSGI code imported with real read-only DB/key pin verification and
simulated service-account/fixed-path metadata only. Real cloud account
admission denied as expected. Actual Flask test-client health and public pin
matched; staff routes 404 and production payment creation disabled. Socket
connect/DNS/bind/listen and Flask run blocked. No external service or real data.
Log SHA256 `85606e13a2bbce6d333a2b82ae9c0130f1efcf1cdb187a4a2f34b32ec053ad47`.
Actual Ubuntu package install, systemd user unit, DNS/TLS, VPS permissions,
resource load, production key custody and operational backups still require
operator verification. This document is a preparation and safety gate.
