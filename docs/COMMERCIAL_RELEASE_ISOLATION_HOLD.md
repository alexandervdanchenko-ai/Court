# Commercial release isolation (source-only hold)

Commercial candidate 8f9c4ef8 and personal b219 375d2c7 share a repository but not
a GitHub latest channel. The commercial tree inherited the old personal build
workflow, including generic v...-build... releases and implicit latest selection.
It is intentionally disabled on this commercial candidate: no push/tag trigger,
no write token, no release command. Do not copy this workflow to the personal branch.
Personal b219 retains its own guarded publisher and release assets.

The separately named commercial installer is CourtMonitorCommercialSetup.exe,
tag commercial-windows-v<version>-build<build>, and both draft creation and final
publication must specify make_latest=false. The commercial update package/manifest
belong to the separate signed HTTPS Ed25519 service, not GitHub releases/latest.
Do not put the generic signed internal package filename on a GitHub Release.

commercial_release_contract.py is pure namespace validation, not a publisher or
binary provenance proof. Future publication must also establish exact reviewed
commercial branch/commit, non-synthetic commercial identity and keys, native
installation/update acceptance, actual signature/asset digest and bot identity,
absence of the tag from paginated inventory, then verify the exact tag and draft
assets before publishing. Snapshot personal releases/latest and verify it after
publication; on mismatch stop and investigate, never auto-delete or overwrite.
Require separate authorization before actual release. No CI, package, publishing
or deployment was performed here; GitHub Actions capacity remains a blocker.
