# Personal LAN sidecar convergence — test candidate

## Scope and provenance

This is a standalone, manually started source candidate for the owner's personal Windows/Android use. It does not activate a listener, install a service, change a firewall, update the working CourtMonitor, open a real case database, or establish persistent phone trust.

- Base `1624c7449ca188db7acb30389e2fc31483719035`: the standalone sidecar's explicit public-details selection and authenticated read-only v5 projection.
- `d44c961521f50d71423fd05be83335c860496d53`: adversarial lifecycle tests and their documentation.
- `31f43d0937b4436cc759639d0091ad5a56f5bd46`: distinguish source/projection failures (503/422) from explicit access rejection (401/403), preserving existing authorization lifetime and sequence semantics. Its two exact changed blobs are reused without modification.

The base sidecar is `tools/personal_lan_sidecar.py` (1a4864667f07e9aaa898e8c3409ea7601a883646). It invokes `courtmon/stable_lan_snapshot.py` (6dc2ea49dc3bcadb0013cccbb70679483875c4af), which optionally projects confirmed **public** fields via `courtmon/public_case_details.py` (e5f409a513df27149ddece3acecd920d13d37bd4). It uses `courtmon/personal_lan.py` (9c9d1743a3f65f71c737fbcfe8cdfb988e0f2345), `personal_mobile.py` for the authenticated encryption envelope, and the ephemeral certificate factory from `wifi.py` — not the legacy Wi-Fi synchronization/journal service. The sidecar's source chooser, scope and revoke controls are already implemented; no new startup hook is introduced.

## Native synthetic acceptance

Executed once on Windows in an isolated 20-source-file fixture, with each runtime/test source Git blob checked against the exact convergence inputs. Result: 37/37 passed, exit 0.

- 13 adversarial lifecycle tests, including wrong device/token, replay, grant scope, expiry during projection, restart and revoked old token (real ephemeral crypto, fake HTTP transport).
- 10 personal LAN tests, including malformed source/invalid timestamp/early read or seal error, valid empty registry, sealed sequence, 422 detail errors, 403 explicit authority expiry/stop/revoke and send failure.
- 9 read-only stable SQLite source tests; selected scope, backup/WAL integrity, public URL allowlist, large scope without silent truncation.
- 4 explicit public-details tests, including legacy schemas and actual offscreen Qt grant/revoke flow, mock server.
- 1 actual offscreen Qt sidecar selected-row/backup/revoke smoke, mock server.

No network listener, real source or credentials, real phone, browser, actual connection, or existing working program was used. This is native source/fixture acceptance, not device or published installer acceptance. The Android exact 1d9de1a core already tests 403 as LAN_SNAPSHOT_REJECTED and 503 as LAN_SNAPSHOT_RESPONSE/UNAVAILABLE; its foreground UI only removes saved pairing on explicit rejection. A transient failure does not authorize stale display beyond any existing explicit local-copy allowance.

## Safe manual path and remaining acceptance

Only after a distinct test environment and compatible Android signer/build are ready, the owner may launch the candidate manually from a dedicated source checkout with installed Python/PySide6/qrcode/cryptography dependencies. The sidecar is not part of the production EXE. Test with a completed synthetic SQLite backup first; the real database is a later explicitly chosen local source.

1. Choose the exact completed backup (then optionally a live read-only source after verifying existing WAL/SHM conditions); choose rows or explicitly authorize all. The default projection is number/court/instance/next hearing. Public links/UID and public case details have their own opt-ins. Never export notes, documents, credentials, or unknown private links.
2. Select a private IPv4 interface. No automatic port/firewall changes, public forwarding, VPN modification, router change, background service or autostart. If blocked, identify the exact listener/application and scoped private network rule separately before any change.
3. Display one-use QR in the dedicated window; owner scans in the corresponding Android pairing interface. The QR stays local, valid up to 120 seconds. Source testing does not verify physical camera or same-network reachability.
4. The owner-side consent is at most 2 hours using wall and monotonic deadline; each handshake/snapshot lease is bounded to 60 seconds. Close or revoke ends access; a new session requires a fresh QR. A local retained copy, if explicitly enabled on the phone, remains subject to its own grant/expiry; no remote wipe claim. Do not recover old trust after restart or infer persistent discovery.
5. Verify the pair using synthetic cases and actual scoped network, including transient 503 recovery with the same pairing, revoke 403, stop/close, explicit details-only scope and actual independent phone monitoring if enabled. Only then consider an owner-selected real source. The delivered APK and signing remain separate acceptance decisions.

The existing trust-policy/DPAPI/held-handle branches are not enabled in this candidate. Restoring a revoked grant from stale protected state must remain impossible: an independent current revocation/anti-rollback anchor and actual device-bound handshake/negative tests are prerequisites to future automatic rediscovery after restarting PC or phone.

## Integration dependencies for current Windows editions

Checked exact current personal `27dcac2ce0dac440df01be9ee4e3c6908f49e2bf` and commercial `805da367aa7544a20f2dbdc6e38676b9424abaec`. Neither contains `personal_lan.py`, `stable_lan_snapshot.py`, or the dedicated sidecar entry point. Copying only the error-handling fix into either would create orphan code.

Personal: existing Settings has legacy iPhone QR and installation UI, not this transport. A future separate, manual "Локальное подключение телефона" action could open a packaged **reviewed** sidecar, with explicit DB/scope and visible stop/revoke, without importing the migration-capable main Database or changing existing sync. Ensure exact dependency closure and preserve settings/edition isolation; test synthetic initial install, launch, cleanup, and no secret in logs.

Commercial: existing Settings has a separate legacy Wi-Fi/Bonjour path and `ui_personal_phone.py` / `personal_mobile.py` relay panel under its experiment switch; those are not this read-only LAN endpoint. **Do not use the owner's standalone two-hour grant as a commercial licensing bypass.** A separate direct-LAN panel must bind each explicit QR to the current authenticated commercial account, active PC entitlement, approved public scope and revocable phone grant. Its guard must be rechecked under the same authoritative access lock before issuing/sending data and must expire/revoke on account/session change or entitlement loss. Keep old QR, relay, and download QRs distinguishable; no global opt-in or activation before full test coverage.

Both editions require an exact build/package test and physical Android/iPhone acceptance before installing or claiming automatic sync. iOS native client/OS acceptance and persistent discovery are separate work. The standalone candidate does not change or merge either current edition, `main`, source of truth database, or published stable release.

## Exact tested dependency inventory (Git blobs)

| Relative path | Git blob SHA |
|---|---|
| `courtmon/__init__.py` | `42048855b815483cd3d8889733a4cc30162d33b0` |
| `courtmon/build_config.py` | `3d104650e23ca4d796a9316c283dae5430fd6a8d` |
| `courtmon/license.py` | `cd10a58edd6b56aa01d52491917006a8921c1c5b` |
| `courtmon/paths.py` | `05f10ed2da9cef6c4d331e680f3af62d62dfce90` |
| `courtmon/personal_mobile.py` | `1dab5450d4ee814dff7f5fdd90ca530cc9b85223` |
| `courtmon/public_case_details.py` | `e5f409a513df27149ddece3acecd920d13d37bd4` |
| `courtmon/relay_sync.py` | `276f84f62cd98221835988e872af10e7f39f6711` |
| `courtmon/secretstore.py` | `424f61059e843863cffb66b5254e5fa1dbd53e4b` |
| `courtmon/stable_lan_snapshot.py` | `6dc2ea49dc3bcadb0013cccbb70679483875c4af` |
| `courtmon/sync.py` | `236924ccd2eddc27748d0b91e619472a35d1f3d8` |
| `courtmon/wifi.py` | `a626444bb5d2727e60c2572eab15f58852f45559` |
| `tests/test_stable_lan_public_details.py` | `735d9c50cb026ca51c1bcca305e7756b39a22bc3` |
| `tests/test_stable_lan_sidecar_ui.py` | `093e15a23c0e71cef272c72742b3e6251506f959` |
| `tests/test_stable_lan_snapshot.py` | `60955096a9f35afd77ab27854535185b450de3d7` |
| `tools/personal_lan_sidecar.py` | `1a4864667f07e9aaa898e8c3409ea7601a883646` |
| `courtmon/relay_channel.py` | `47691a87204f254c94e707b749e7b2677bf0aa0a` |
| `courtmon/relay_client.py` | `3c58ad088b4cb7289d1ae3c9ffc43b2505af3d25` |
| `courtmon/personal_lan.py` | `9c9d1743a3f65f71c737fbcfe8cdfb988e0f2345` |
| `tests/test_personal_lan.py` | `efbba383d4d836f102fbbec4e862d9b1e05ac1f7` |
| `tests/test_lan_lifecycle_adversarial.py` | `bc7cab1726d725689ba25d3a4e5e54c7c4fb6e71` |
