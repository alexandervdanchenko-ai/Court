# Commercial update mirror: deployment contract (planning only)

Reviewed source: `972262566d1afb57cd2f1057908535a1027a3968`, parent `cb63c3ecba018a2f9afbffc57864a584cc043d53`. This is not a service, production key, domain, release or authorization to deploy.

## Existing client contract

- `courtmon/signed_updates.py`: channel `commercial-windows-x64`, Ed25519 canonical signed payload, exact HTTPS manifest URL, same hostname and port for both assets, no userinfo/query/fragment, no redirects, no proxy/netrc/environment trust, TLS verification, HTTP 200, 64 KiB manifest cap, 1 MB–1 GiB asset bounds, signed size/SHA-256, monotonic build. Validity at most seven days; expired/future/invalid manifests fail closed. Discovery accepts the current build; download requires a strictly greater build and the signed ZIP; loose EXE download is denied.
- `courtmon/build_config.py` and `tools/packaging/generate_build_config.py`: production commercial build needs a licensing public key/origin and a distinct update public key/origin. Unconfigured update pair is empty. Synthetic builder uses disposable keys and invalid example origins; it cannot be activated as production.
- `courtmon/updater.py` and `ui_main.py`: saved automatic check/install defaults on, first periodic check after roughly a minute then hourly. The signed commercial path will not fall back to personal GitHub release/PAT handling. Manual checks remain; idle gate, saved-setting rechecks and maintenance are separate from transport.
- `courtmon/commercial_package.py`, `commercial_install.py`, `commercial_update_health.py`: verify signed ZIP, inner manifest/checksums, installed layout, current pointer and database compatibility, backup before switch; startup health/rollback must be verified on actual disposable Windows. Expired manifest may be used for preserved historical recovery under its existing narrow rules, not a new update.

## Recommended mirror

Use a Russian-hosted VPS with an independently selected HTTPS DNS name, fixed path and normal publicly trusted certificate. No provider, DNS or public delivery is selected yet. Example paths are placeholders only:
- `https://updates.example.invalid/commercial/windows-x64/latest.json`;
- `https://updates.example.invalid/commercial/windows-x64/releases/<vid>/CourtMonitor-win64.zip`;
- a signed entry for the EXE asset required by the existing v1 schema.

The server returns the exact signed bytes directly, with no redirection (even same-origin redirects are refused). Do not use GitHub's release download or CDN URL in the commercial manifest; redirect and query-based targets fail this client contract. Do not reverse-proxy arbitrary user-provided URLs. Prefer uploading the approved exact local build directly over an authenticated administrative deployment channel; the public static server needs no repository token, signing private key, license private key or customer data. A future CI ingress must be separately reviewed and must fetch approved immutable artifact identities only, never send a token to clients or redirected hosts.

This client currently performs unauthenticated GETs. Public artifact delivery is therefore a product decision, not an implied authorization. The standalone runtime EXE is not downloaded by the commercial updater or exposed through customer UI, but v1 requires an actual EXE asset descriptor and the existing signer hashes the raw application EXE. If the requirement is *no publicly retrievable standalone app executable*, resolve that contract before deployment: do not advertise a fake URL or put the setup EXE into a circular manifest (the setup itself embeds that manifest). A new, explicitly versioned ZIP-only update contract and compatibility/migration test would be needed. A private-artifact requirement would also need a separately designed authenticated transport; a hidden URL is not access control. The ordinary download landing page should expose the installer only, if distribution is approved.

## Build, stage, publish

1. Gate the exact source commit/tree, no untracked source, dependency pins, source and artifact secret scan, client CArchive/PYZ exclusion guard, signed-install/update/rollback and startup health acceptance. Keep personal and synthetic channels distinct. For production, create a trusted signing arrangement and obtain actual Authenticode signing; never reuse fixture keys, synthetic manifests or unsigned test EXEs.
2. Build the Windows versioned package with existing `tools/packaging/generate_build_config.py` / PyInstaller / launcher / `tools/packaging/make_package.py` and `installer/CourtMonitor.iss`. Use a monotonically increasing production build number, never a synthetic high-number build in customer history.
3. On the controlled signing machine, `tools/packaging/sign_update_manifest.py` creates the canonical Ed25519 envelope from exact EXE and ZIP bytes, fixed final same-origin URLs, version/build and expiry. Inputs are explicit: `--private-key`, `--license-public-key`, `--manifest-url`, `--exe`, `--exe-url`, `--package`, `--package-url`, `--version`, `--build`, `--output`, `--hours`, optional notes. The license public key and update signing key must be distinct; keep all private keys off the public webroot and public VPS process. This note does not create or inspect keys.
4. Stage immutable version directory under a separate incoming location on the same filesystem. Validate exact hash/size, signed channel/build, certificate/service route, manifest origin and file inventory before publication. Publish assets first with atomic directory rename; verify static HTTP 200 exact byte counts and hashes from an independent test host. Do not overwrite or repurpose existing version paths.
5. Publish `latest.json` last by atomic rename on the same filesystem, after confirming all its assets are reachable and independently re-verifiable. A crash before pointer publication must leave previous valid manifest intact. Static web process read-only, narrow deploy writer, no directory indexing/upload/DAV/CGI, no executable handling. TLS certificate and expiry monitored; no credentials in access logs or public paths. Manifest cache lifetime short (e.g. no-cache); immutable asset URLs may be cached, but bytes cannot change. Disable content rewriting/compression for binary assets; no proxy redirect.
6. Plan periodic re-signing of the unchanged current manifest before the expiry (default signer 24h, maximum 168h). A safe controlled signing workflow renews only an approved exact build/assets, never accepts untrusted changes. If renewal or mirror fails, leave installed client intact and report update unavailable; do not weaken validity, publish unsigned bytes, or roll back current manifest to an older build. Keep previous files for supported signed recovery according to retention and free-space policy.

## Acceptance matrix

Re-run existing synthetic tests after final exact source convergence: `tests/test_signed_updates.py`, `tests/test_commercial_package.py`, `tests/test_commercial_install.py`, `tests/test_commercial_update_health.py`, `tests/test_auto_update_preference_qt.py`, `tests/test_commercial_maintenance_qthreads.py`, `tests/test_commercial_artifact_inventory.py`, `tests/test_synthetic_commercial_build.py`.

Additional mirror acceptance (new separate deployment task; no live tests now):

- static serving for exact manifest/asset URLs, correct hostname/port/TLS chain; HTTP/different host, query, credentials, 301/302/303/307/308, cert failure, changed hash/truncation/oversize and partial file are rejected;
- unauthenticated manifest/ZIP reads contain no private key, GitHub token, user/customer data; traversal/directory listing/write attempts fail, other account/service boundaries unaffected;
- corrupted or wrong-key manifest, duplicate fields, wrong channel, future/expired time, older build, version mismatch, insufficient disk, interrupted download/activation leave prior program and data intact;
- concurrent publisher lock and crash at each stage: no manifest references missing/partial/new mutable asset; immutable URL reuse refused, atomic pointer publication only after independent verification;
- renew same-build manifest before expiry: old installed client sees no update, older installed client sees verified newer build, expired manifest fails, re-sign cannot silently change approved assets;
- disposable Windows actual signed first install, automatic/manual update, idle/drain/settings gate, backup, startup health positive and failure/recovery, retained signature history, rollback without data loss and no unsigned fallback. Clean recovery must precede rollout.
- production signing compromise/rotation and certificate loss require explicit recovery plan (current client embeds update key and origin; cannot silently change trust). Do not infer rotating the web certificate rotates the Ed25519 trust anchor.

No VPS deployment, credentials, external contacts, real payments, production publication or native tests were performed for this planning note.
