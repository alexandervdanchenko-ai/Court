# CourtMonitor — presentation review

Status: source-only candidates; not a release. This branch is an inert review archive containing no executable, workflow, installer, signing material, or application source tree.

The patch makes missing-hearing text and visual emphasis use the same whitespace-aware presentation predicate. It also extends the existing synthetic fixture assertion. It changes no date parser, grouping, spoken summary, authorization, storage or network behavior.

- Source reference: `a9695c03a6ec270a40f2ccbfde45919586e5e82f`
- Patch SHA-256: `1075018d72083ba4200279fca68479f05701ae2f14d30d84c3ab2c6d32754d5a`
- Independently checked: exact two preimages, four replacements, reversible byte-for-byte, exact postimage hashes.
- Native compilation, simulator/device acceptance, merge and release: **HOLD**.

Do not treat this branch as a downloadable application or a production rollout.

## Desktop calendar date-button geometry

The second dormant patch addresses a narrow date button whose fixed layout could allocate a negative date rectangle. It prioritizes the date using measured layout spans, with optional weekday and count only if they fit. This is cross-platform presentation work, not a native macOS build.

- Patch SHA-256: `faf09c627668220a719111dc503a28b35195e91b9d39faf1e39e0016a1a8a6c9`
- Four isolated geometry checks reported, and 25,000 independent arithmetic checks passed; exact source diff reviewed and reversible.
- Native Qt glyph visibility, high-DPI rendering, installer integration and release: **HOLD**. Positive allocated width still may elide a date shorter than its measured advance.

## Desktop calendar fitting-date rendering R4

Apply only after the reviewed geometry patch, against the exact 10,492-byte intermediate source (SHA-256 `e837cd1bcb2798672277d34585a23040272f2ebc8e0f304e2a3f341c6b3943db`). The third inert patch keeps a measured-fitting date token whole instead of invoking Qt elision; all other labels retain the previous behavior. The R3 isolated native fixture reproduced premature elision at 93 px and 150% scaling. Independent source-only review checked 4,608 fake-metric combinations and exact reversible bytes.

- Patch SHA-256: `aba8dcf0025b9a00c0e87a10bcc1674bb70b09bfc9e3c778a203ad343b4de910`
- Native R3 diagnostic: [GitHub run 53055425611](https://github.com/alexandervdanchenko-ai/Court/actions/runs/53055425611)
- Actual product DateButton pixels, product fonts, high-DPI rendering, installer integration and release: **HOLD**. This patch is source-only; no product acceptance or deployment is claimed.

## Desktop calendar responsive date strip R5

This fourth inert source patch targets `courtmon/ui_calendar_schedule.py` (exact 20,076-byte baseline, SHA-256 `dac5be58368b98448e8308f9f136059ee47c04f9b8760f31a1f7e615493205c9`). It reserves measured date-button minima and uses a horizontal scroll area under constrained width, preserving seven buttons rather than shrinking text. The R4 isolated native fixture reported 11/12 fitting cases; its remaining 40 px at 200% is legitimately too narrow for the measured 41 px date. The matrix remains HOLD.

- Patch SHA-256: `1fb1f5dc8aa8396c76fa3dc117f5f377b685c9208077ee83deeda2021d400a3f`
- Independent review: seven reversible hunks; 7,595 fake-metric sizing combinations and four repeated-sizing checks passed.
- Actual widget and scroll viewport sizing, original fonts, focus/tab/active-date visibility, repeated resize/style/font transitions, 200% rendering and commercial release: **HOLD**. This patch is a proposed source change, not a released application.

Native scoped follow-up: the real isolated CalendarSchedule strip using the R4 and R5 source candidates passed all six viewport/focus/resize scenarios at DPR 1 and 2, using system fonts only ([run 53059759846](https://github.com/alexandervdanchenko-ai/Court/actions/runs/53059759846)). This does not resolve bundled-font or logical zoom/full application acceptance.

## Desktop calendar fractional-grid date rendering R6

This fifth inert source patch applies to the exact R4 visual source, 10,768 bytes (SHA-256 `7fddf8a2e7ebfff6b33e369bed1df6868ba89ced1551861f2e03d217a885c305`). Original-font widget R3 isolated native diagnostics measured a fractional boundary at DPR 1.5 (physical 49.5 px), with no whole ink pixel outside the continuous date/border. R6 proposes aligning only the date span to the local physical grid for exact quarter DPR ratios, preserving prior fitting span and neighbor positions; integral and unsupported ratios or infeasible fitting retain legacy behavior. No acceptance criterion is relaxed.

- Patch SHA-256: `ad6a8e9f8bfec7513479e0281a86d4a13b1a5c1fae4985353bf83ed505899512`
- Independent bounded geometry checks: 100,400/100,400; exact forward/reverse source patch accepted. Original widget R3 remains 20/24 HOLD ([run 53060676651](https://github.com/alexandervdanchenko-ai/Court/actions/runs/53060676651)).
- Native scoped R6 follow-up: **24/24 PASS**, including the four previously held cases at DPR 1.5, exact original IBM Plex Sans Regular/Bold and independent date-pixel comparison. [Run 53062719469](https://github.com/alexandervdanchenko-ai/Court/actions/runs/53062719469), exact isolated fixture `0ac0d40cc13ac12e66efba716ea9c35ca97e0dc8`.
- Joint actual R6/R5 CalendarSchedule with original IBM Plex: **9/9 PASS**, all three narrow/wide/re-squeeze cases at DPR 1, 1.5 and 2, and 63 verified shaped-font tokens per DPR (189 total). [Run 53064440628](https://github.com/alexandervdanchenko-ai/Court/actions/runs/53064440628), exact isolated fixture `64097badcb4353329a53cfb8322b591cb03c1f5b`.
- Screen/backing-store translation, other scales, logical text zoom, full application integration and commercial release remain **HOLD** pending evidence. The joint layout and separate date-interior pixel proof do not constitute a downloadable program.
- [Exact patch application order and tested source hashes](CourtMonitor-calendar-reviewed-source-manifest.json) are recorded for later integration; stop if any baseline differs.
