# Commercial WSGI Linux startup acceptance — synthetic

Source commit: `ccbc163e03fbf0c6d2a0e56a694afe4e9a1ac69a`, tree
`e3263ce380e31d9e44d88c309fce5abf09aa663b`. Reviewed private source, not a deployment.

## Verified

- Linux 6.18.64 x86_64; effective uid 1000 (no root); Python 3.12.16,
  SQLite 3.55.0, existing Flask 3.1.3 and cryptography 50.0.2.
- An isolated, exact 35-file source subset was retrieved by commit SHA from
  GitHub, each raw Git blob hash verified before and after the test. The complete
  902-file tree was previously verified on Windows; this Linux subset is not
  represented as a second complete-tree checkout.
- 13 exact `test_deploy_readiness.LocalReadinessTests` tests passed. These were
  Linux-only skips on Windows. Actual SQLite read-only readiness sees committed
  WAL violations, rejects damaged or missing DBs, missing required table/column,
  FK violations, wrong public pin, incorrect key permissions/symlink, and
  confirms health is not proof of readiness.
- 5 exact `test_deploy_linux_metadata_native.PosixFixtureMetadata` tests passed,
  using genuine POSIX temp permissions, link types and ownership metadata.
  Root-owned **role labels only** were modeled, not OS users or chown. An actual
  local CLI invocation by the ordinary non-service user denied before artifact
  checks.
- 14 exact `test_deploy_preflight.DeploymentChecks` tests passed. First run
  yielded 31 passing and one missing locally materialized systemd template
  fixture; the exact unchanged template was retrieved and the single test
  rerun passed. No source was changed.
- **32 distinct exact unittest tests passed, zero skipped; no failing test
  remains in that set.** 13 are the previously skipped readiness tests.
- Pytest is not installed in the cloud runtime or available local dependency
  cache. No package was downloaded. Two other prior Windows skips were **not**
  collected or executed by pytest. Independent equivalent assertions under
  Linux passed: actual Ed25519 synthetic key readable by group/others was rejected
  (private mode accepted), and production DB identity refused an actual symlink
  and a hard-linked database. These are **two equivalent assertions**, not two
  exact pytest executions.

The test harness patched Python socket connection, DNS, binding and listener
operations to fail; no server or payment provider was contacted. All databases
and signing keys were generated in temporary fixture directories. No real
`/etc/courtlic` path or service account was used, no step changed root-owned
files, and no Gunicorn service was installed, activated, or listened on any
port. The supported production entrypoint remains `run:app`, guarded by the
same pilot readiness as ExecStartPre. Production release remains blocked on
actual separately approved VPS provisioning, exact deployed service identity/
permissions, backup/restore and HTTPS acceptance; this is native synthetic
evidence only.

## Evidence

- First Linux unittest log SHA-256:
  `07a2b13e75811ed18ae75290316bf29e6ec78488b57fff44a949b212e7baef47`.
- Follow-up single-test and two equivalent assertions log SHA-256:
  `3e9b7c2ac27f16b9574b8e22a421f05b24a56ba1b072b88b4ecadd8692da8c90`.
- No private data, key bytes, tokens, court records or credentials are included.

| Exact source path | Git blob SHA-1 |
|---|---|
| `server/admincenter/__init__.py` | `64e919fa3ddb41371015da35b206d5be32d60551` |
| `server/admincenter/account_pages.py` | `a5afcc941e336d7ffccf43a0539a137e1828c378` |
| `server/admincenter/accounts.py` | `1eac799d79b593beb11887f44ceb96c63190e931` |
| `server/admincenter/app.py` | `5ab28b9b4d8e762625a10eb8225f39a11cf7759d` |
| `server/admincenter/fiscal_contract.py` | `bfd86301f4878e2a665b6f5462cc75d805361d47` |
| `server/admincenter/fiscal_ledger.py` | `5b03f29615fb6d3dbf8afffee2804a6eb57e209a` |
| `server/admincenter/keys.py` | `c84b87749a797550051c96f463ffde37595d60c3` |
| `server/admincenter/mailer.py` | `b4fc9810d853206046f126bafc2b559045152c8a` |
| `server/admincenter/mobile_authority.py` | `869b865b8a973eeee404dc94e8079ef6f4781bd7` |
| `server/admincenter/mobile_status.py` | `92adbf2537f0d29cb77bc4147e0a494ba0308661` |
| `server/admincenter/personal_checkout.py` | `d4d2d989562a27e5988852551dd211cbed2ef2ae` |
| `server/admincenter/personal_relay.py` | `cf6e315305641806386ece2e958f3470b6e7c7a1` |
| `server/admincenter/reconciliation.py` | `7c8e8588e8da394f239097b6a6697e7693d4092d` |
| `server/admincenter/relay.py` | `00058b2b149d1ca89e36e7f6e0404c960074655c` |
| `server/admincenter/renew.py` | `59d2c45ba0693ad1240603b816a6d2749b07b6c3` |
| `server/admincenter/robokassa_checkout_fixture.py` | `f354cfcd0473317a01d8852f7fc27bb1cf4962b2` |
| `server/admincenter/robokassa_contract.py` | `043b08c9c5a766df37279ee35433304787b5c931` |
| `server/admincenter/shared_link_sync.py` | `7e2332de4d8f0616de2d6119ad5cb268e85814d3` |
| `server/admincenter/staff_mfa.py` | `dba717d36268bec7723455de356b82f513e1852b` |
| `server/admincenter/staff_pages.py` | `d11a4214ca224e5beff2fa3e5041371bc49b58ab` |
| `server/admincenter/staff.py` | `9da7b354660ce88da9d0c05189c005156779a20c` |
| `server/admincenter/storage.py` | `1f69a260cd905363146f6a914a02cd5e62fed7bd` |
| `server/admincenter/support_reports.py` | `bc9b7cc1a7f087143da8e146a53d0186c63d2523` |
| `server/admincenter/web_auth.py` | `d44dd34677ff760aba5b362ec2083d90b7759518` |
| `server/admincenter/yookassa.py` | `cf5a092f4cf05ab05630ed8e1344662060de28df` |
| `server/deploy_preflight.py` | `e5f4cf472639393c0186ad2084ff427d7861a574` |
| `server/deploy_readiness.py` | `3a8fdcbc87fc71b46d7490aa1799e6054903bd41` |
| `server/deploy_backup_fixture.py` | `a2329a4fb851068c9e56dab8702ad44ab3ba6a94` |
| `server/run.py` | `23c20646023adb147e15c70bade16e38c534f165` |
| `server/tests/test_deploy_readiness.py` | `7f88936c5e709a5860e59803c78e7a46e828f562` |
| `server/tests/test_deploy_linux_metadata_native.py` | `147724d8478f6518f76e531138e3a98fa66e18b5` |
| `server/tests/test_deploy_preflight.py` | `451a89446d1db81416a8ff5bd3129f3cacaa03d3` |
| `server/tests/test_wsgi_production_startup.py` | `2f6b82e3b16d77a786068b946cdb673e705ad847` |
| `server/tests/test_production_keys.py` | `f794827f7e40b2132e43ce2d527ad595e38cc9ab` |
| `server/deploy/courtlic-pilot.service.example` | `11512fb71a15fdc443b1a87032db643f63db5562` |
