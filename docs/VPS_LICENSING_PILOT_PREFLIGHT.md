# VPS pilot preflight (licensing only)

This offline preflight is a deployment prerequisite, NOT a completed server
installation, security review, real payment activation or readiness for sale.
The supplied unit is a review template only, not a generator/installer.

1. Prepare on a selected Linux VPS as a separate dedicated unprivileged user
   courtlic. Keep root-owned code and virtual environment under
   /opt/courtlic and a dedicated private state directory
   /var/lib/courtlic (owned by courtlic, mode 0700).
2. The real database must already exist at /var/lib/courtlic/admincenter.db
   (owned by courtlic, mode 0600, no links). Missing/zero-length database
   fails closed; do not let an ordinary service restart recreate one.
   First initialization or restoring a verified backup is a separate
   controlled operation. Preflight checks only metadata and does not
   validate SQLite contents, restore or migration.
3. Root-owned /etc/courtlic must allow traversal by service group (0710 or
   0750). The signing key is /etc/courtlic/license-private.pem, owned by
   courtlic with mode 0600. Generate a new production Ed25519 key securely
   on the target, never copy a development key. The preflight does not
   read key bytes; application startup separately validates key material.
4. The root-owned private EnvironmentFile /etc/courtlic/pilot.env (0600)
   must supply COURTMON_LICENSE_MODE=production,
   COURTMON_VPS_DEPLOYMENT_STAGE=licensing-pilot,
   ADMINCENTER_DB=/var/lib/courtlic/admincenter.db,
   LICENSE_PRIVATE_KEY=/etc/courtlic/license-private.pem and
   PUBLIC_BASE_URL set to the eventual exact HTTPS DNS origin. Do not
   include any real payment, webhook, SMTP or staff-dashboard secrets.
   They remain outside this pilot. Do not publish this file or keys.
   Preflight now validates the fixed EnvironmentFile metadata (root owner,
   mode 0600, unique regular nonempty file on the same filesystem as its
   parent). The service account needs only directory traversal to inspect
   metadata; it never reads the root-owned file. Effective environment must
   not contain nonempty GUNICORN_CMD_ARGS, PYTHONPATH, PYTHONHOME,
   PYTHONSTARTUP, PYTHONINSPECT, PYTHONUSERBASE, LD_PRELOAD or LD_LIBRARY_PATH.
   Any such override is rejected before probing even the fixed paths.
5. Run the preflight as the intended OS service account before starting.
   The unit template additionally applies a restrictive umask, disables
   debug/public host bindings by preflight, binds Gunicorn to loopback,
   sets a read-only system/code filesystem and permits state writes only
   where explicitly necessary. Root owner must separately verify
   actual EnvironmentFile content/supply chain, nginx/TLS, firewall and systemd sandboxing;
   no public reverse-proxy configuration or port opening is included.
   The metadata and environment checks cannot retroactively protect a Python
   process launched under a malicious loader environment. Do not invoke
   Gunicorn directly: run:app currently does not independently enforce the
   complete readiness gate, and a database removed after ExecStartPre can
   still race the application Storage initializer. A fail-closed production
   startup admission and no-create database opening need separate acceptance.

Before actual VPS deployment: select Russian hosting and seller/account;
verify OS patching, SSH access, encrypted off-host SQLite backup and restore
drill, DNS and TLS, privacy of proxy logs (pay-token URLs must not be
logged), provider egress rules, startup via Linux systemd/Gunicorn, health
and signed licensing checks and failure/restart behavior. The existing
/api/health is only liveness, not proof of database readiness. Registration
needs a later verified SMTP configuration; payments and staff dashboard
need their own acceptance gates. Do not apply a generic VPS provisioning or
reconciliation script with real credentials in this stage.

The automated tests use fake POSIX path metadata on Windows and never
create a service, VPS, database, listener, or network request; native Linux
systemd deployment remains untested.
