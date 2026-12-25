# Isolated Ubuntu payment acceptance package (no activation)

Source authority: 0b5f450dae06aafcdfe472f659c8a35f08fea476 tree
d6e9886b997c4603e860ee2008c39c4293d10961, with server P0 baseline fd1b091f.
The package includes only the 38 manifest-listed source/assets and test/runner files needed by the local
buyer smoke, separate signed-config internal wiring fixtures and the
existing standalone read-only adapter preflight, plus one-shot runner
and 15-version CPython 3.12 dependency lock (reference only; actual installation uses the separate hash lock). Manifest records raw source
SHA-256 and Git blob per file, and exact reference installed distribution
RECORD SHA-256 and wheel tags. It has **no dependency wheels** and no
secrets, actual JWT, seller records, private key file, payment data,
production DB, generated license or full repository checkout.

## What was actually accepted

On unprivileged Debian 13 cloud Linux / CPython 3.12.16 with the pinned
dependencies, the minimal extracted-source layout was executed:
- a synthetic nonempty TOCHKA_* marker closed startup (exit 2);
- actual Flask buyer test client registered/logged into the artificial
  account, loaded existing cabinet/static assets, confirmed the 2,000
  RUB/30-day quote with 7-day trial, got non-payable local order and no
  confirmation URL; real provider adapters were denied; no payment or
  entitlement change; old generic webhook denied in the synthetic app;
- explicit manual-only profile (auto_renew=false, auto_renew_allowed=false,
  next_charge_at=null); checkout and enable requests rejected by the
  existing fixture-only 503 boundary; direct storage enable/save denies
  via ManualRenewalOnly; a synthetic seeded historical consent yields the
  separate legacy marker, real scheduler function skips before reservation
  or provider call, revoke retains the historical row and paid period;
- 29/29 offline Node cabinet UI scenarios passed on the exact new script;
  Node is optional for the target smoke, not a new runtime dependency;
- Werkzeug listened on a random 127.0.0.1 port, actual HTTP GET
  /api/health succeeded, POST and all other paths were rejected by
  a health-only WSGI wrapper, then the socket was closed and a new
  connection refused; no new application route or port is exposed;
- 17/17 actual offline tests of the exact b209 adapter gate and latest
  signed-config internal wiring fixtures passed, with all sockets,
  external subprocesses, and SQLite denied in that separate test run.

The one-shot runner reports only fixed booleans. On success
synthetic_only, buyer_no_credit, loopback_start_health_stop, manual_sbp_policy are true;
bank_network_used and payment_ready are false. Its ephemeral Ed25519
fixture key is generated in memory and its artificial DB is created in
a new private /tmp directory, removed after completion. The runner
rejects root, production mode and nonempty payment/credential env
values. It allows socket bind/connect only on numeric loopback and
only its ephemeral port. No daemon, scheduler, webhook registration,
bank transport or credential-file read is enabled.

## Compact transfer and install sequence (review first, not executed)

Use a fresh non-root acceptance account on a separately approved
Ubuntu 24.04 sandbox, not the existing courtlic service account.
Do not modify /opt/courtlic, /etc/courtlic, its database, nginx, DNS,
systemd, firewall or existing licensing endpoint. The active licensing
pilot e52903b is independent and must remain untouched. Ubuntu 24.04
native execution is still required: the recorded acceptance was Linux
Debian, not Ubuntu.

The administrator transfers only the new source archive and independently
verified SHA-256 sidecar; no credentials or DB. Reuse the already verified
wheelhouse unchanged from c7fdd54b6a16bb885d1c8340deeffc51acad1817:
courtmonitor-tochka-wheelhouse-ubuntu24.tar.gz (6,263,948 bytes,
SHA-256 4f550e3db6934b9484d48d76bdd4a7d1b694544588de0845ac91542ee009f6a4).
The separate requirements-hashed.lock SHA-256 is
2b235ae9d9703750fe31337bbcc706bb79c0ed724bb4b844518b2545690df6d4.
Reuse these exact 15 CPython 3.12 Linux x86_64 wheels, no fresh download
or alternative version. Verify every wheel against the existing wheelhouse
manifest and SHA256SUMS (no extras). The previous wheelhouse README
references the old 7d72 source archive; use this new source archive instead.
The reference RECORD hashes in our manifest describe the verified
cloud installation, NOT universal wheel hashes or a substitute for
reviewing the actual Ubuntu wheelhouse. Do not fetch a missing package
from an unrestricted index. The already installed verified wheelhouse was used for this refresh; no new pip install or network access was performed.

From the acceptance user's own scratch directory:

```sh
umask 077
sha256sum --strict -c courtmonitor-tochka-acceptance-0b5f450d.tar.gz.sha256
mkdir courtmonitor-tochka-acceptance-0b5f450d
tar -xzf courtmonitor-tochka-acceptance-0b5f450d.tar.gz \
  -C courtmonitor-tochka-acceptance-0b5f450d
cd courtmonitor-tochka-acceptance-0b5f450d
python3.12 -I -S - <<'PY'
from pathlib import Path
import hashlib, json
root = Path.cwd()
m = json.loads((root / "server/deploy/tochka_acceptance_manifest.json").read_text())
for item in m["files"]:
    p = root / item["path"]
    assert p.resolve(strict=True).is_relative_to(root) and not p.is_symlink()
    raw = p.read_bytes()
    assert len(raw) == item["bytes"]
    assert hashlib.sha256(raw).hexdigest() == item["sha256"]
    assert hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest() == item["git_blob"]
print("SOURCE_MANIFEST_OK", len(m["files"]))
PY
# WHEELHOUSE is the separately verified extracted archive root, not /etc/courtlic.
(cd "$WHEELHOUSE/wheels" && sha256sum --strict -c SHA256SUMS)
test "$(sha256sum "$WHEELHOUSE/requirements-hashed.lock" | cut -d' ' -f1)" = \
  2b235ae9d9703750fe31337bbcc706bb79c0ed724bb4b844518b2545690df6d4
python3.12 -m venv --without-pip .venv
env -i PATH=/usr/bin:/bin PIP_CONFIG_FILE=/dev/null \
  python3.12 -m pip --isolated --disable-pip-version-check --python "$PWD/.venv/bin/python" \
  install --no-index --no-deps --only-binary=:all: --require-hashes --no-compile \
  --find-links "$WHEELHOUSE/wheels" -r "$WHEELHOUSE/requirements-hashed.lock"
timeout --signal=TERM --kill-after=3s 30s \
  env -i PATH=/usr/bin:/bin "$PWD/.venv/bin/python" -I -B \
  server/deploy/tochka_acceptance_runner.py --synthetic-start-stop
env -i PATH=/usr/bin:/bin PYTHONPATH="$PWD/server:$PWD/server/tests:$PWD/server/deploy" \
  "$PWD/.venv/bin/python" -B -m unittest \
  test_tochka_adapter_gate test_tochka_internal_wiring_lab
# Optional, if Node is already installed: node server/tests/test_synthetic_tariff_cabinet_ui.js
```

The example court-tochka-preflight.service.example is included unchanged
for later review only. **Do not install, enable, start or populate it**
on the active VPS during the above acceptance. No persistent service
is needed for this run. The one-shot binds loopback and stops itself;
repeat in a new disposable fixture. Remove the acceptance directory
after keeping manifest/test output, subject to normal operator review.

## Controlled real-bank acceptance blockers

1. Confirm actual Business/retailer pinned identity and approved
   configuration/credential rotation separately using scoped read-only
   route and approved CA, no bearer in command line, log or source.
2. Approve accounting/legal seller fiscal policy, independent receipt
   API/source, required fields and reconciliation. Active cashbox /
   approved financial status alone is not receipt proof.
3. Approve canonical commercial offer, signed tariff/quote authority, explicit manual SBP consent only; prove provider create idempotency/retrieval, durable multi-order
   mappings, actual worker authority independent of browser session,
   replay/refund/dispute and recovery with reviewed synthetic/sandbox
   environment and exact provider contract.
4. Obtain explicit separate authorization for a controlled test
   transaction and for production deployment; configure real credentials
   only in locked dedicated service context, no public Nginx routing,
   production POST or license grant until every gate and rollback plan
   is reviewed. This artifact grants no such authorization. This source package does not incorporate subsequently reviewed tariff UTC or trial amendments; another exact source refresh is required if those are selected.
