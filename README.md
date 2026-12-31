# CourtMonitor — iPhone presentation review

Status: source-only candidate; not a release. This branch is an inert review archive containing no executable, workflow, installer, signing material, or application source tree.

The patch makes missing-hearing text and visual emphasis use the same whitespace-aware presentation predicate. It also extends the existing synthetic fixture assertion. It changes no date parser, grouping, spoken summary, authorization, storage or network behavior.

- Source reference: `a9695c03a6ec270a40f2ccbfde45919586e5e82f`
- Patch SHA-256: `1075018d72083ba4200279fca68479f05701ae2f14d30d84c3ab2c6d32754d5a`
- Independently checked: exact two preimages, four replacements, reversible byte-for-byte, exact postimage hashes.
- Native compilation, simulator/device acceptance, merge and release: **HOLD**.

Do not treat this branch as a downloadable application or a production rollout.
