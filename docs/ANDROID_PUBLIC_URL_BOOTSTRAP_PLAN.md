# Android personal registry: verified public-URL bootstrap

**Status:** reviewed source design and synthetic acceptance matrix; not implemented or native-tested. No production service, device, private case, credentials, actual court request or release asset is used by this design. Base: `e7157e4a159998892a77e02b68f08cbaf6214985` (verified private Android source + PC v5 transport). The next Android detail UI is still a separate pending local build; integrate this design only after its exact native gate, not by replacing its modified files here.

## User outcome

Paste the public case-card URL on a phone, save it locally and independently retrieve the verified number, court, instance and publicly visible facts without requiring a PC, account login or guessed case identifiers. Explicit manual check works when supported; optional scheduled monitoring remains a separate opt-in stage. Common registry identity is the canonical public URL, not a local database ID, participant name, case number by itself, PC grant or e-mail. No case-count cap.

## Grounded code review

| Existing file (relative under android/core/src/main/kotlin/ru/danchenko/courtmonitor/core unless noted) | Exact blob at this base | Consequence |
|---|---|---|
| LocalCaseRegistry.kt | 7b12beae0a50153e8488886d9854625986486fc3 | LocalCaseFields already allows URL-only; publicIdentity/checkUrl deduplicates known aliases. monitorCandidate requires nonblank number+court, derives stable local SHA-256 reference from registryId+recordId. |
| PublicCourtMonitor.kt | f4b9d5c2c2bf37a05ade49db390b11b7d7e755a5 | Explicit check requires selected number, court and instance; source parser deliberately rejects mismatches. MGS HTTPS canonical case paths; one bounded alias redirect; max 2 MiB response; no cookies, credentials, generic proxy or persisted raw HTML. |
| LocalRegistryController.kt | 82417c3308b018e41ade68571a5c7a230d7e36ba | Serial atomic change with expected generation; hides late UI callbacks; does not perform network. |
| android/personal/src/main/java/ru/danchenko/courtmonitor/personal/LocalRegistryPanel.kt | e11665c7e9915fee4eef2cc2e1ec5fe2b14438dd | Manual fields form and explicit actions; retain existing local edits, archive/delete, document actions, imported linkage. |
| android/core/src/test/kotlin/ru/danchenko/courtmonitor/core/PublicCourtMonitorTest.kt | 598b32cb1906be65911cc0bb2c5143709dbb856f | Existing fake HTTP responses verify exact MGS number/UID and challenge, partial, alias and redirect behavior. The test deliberately preserves unbound UID; bootstrap must not accidentally change ordinary check semantics. |

The identity gap is intentional in current code. Do **not** make PublicCourtMonitor.check accept wildcard number/court, weaken normal identity checks, insert invented values to satisfy support, or search by participant. The pending detail UI's PublicMonitorLink.fromUserInput boundary canonicalizes supported paste forms (e.g. known MGS search-context parameters removed); verify that source first. Never send those search parameters.

## Narrow implementation increment: MGS only, then source-by-source

1. Introduce a separate, internal immutable discovery outcome (e.g. `PublicCaseDiscoveryResult(status, candidate?)` and `PublicCaseCandidate(canonicalUrl, number, court, instance, uid?, checkedAt)`). Redact string display; not serializable as a pairing packet, not a desktop write command. Make candidate creation private to the verified parser, with explicit user confirmation required before registry mutation.
2. Share bounded fetch/response validation and strict DOM/card identity parsing with the existing MGS verifier, rather than copy a weaker parser or issue a second network request. Keep the existing check API behavior and fixture tests unchanged; discovery has its own entry point `discover(rawUrl, transport, now)`. Validate host+path before transport and exact final URI after transport. Initial HTTPS canonical MGS URL, at most one existing same-path www/no-www alias redirect, reject credentials, unexpected query, fragment, unrelated path or host. No cookies, login, POST, WebView script, captcha solver, public search or automatic requests. Apply the same parser max depth, body/timeout rules and an unconditional same-host courtesy interval for future scheduled jobs.
3. Before extracting identity, reject visible CAPTCHA, blocked status, partial/unavailable marker, malformed HTML/encoding, zero/multiple case cards. Extract number from exactly one consistent card field (exclude linked cases and lower-instance numbers); normalize only for comparison, preserve original display value. Extract court only from a single unambiguous actual court breadcrumb; a judge or substring lookalike is not court identity. Derive instance from validated path using existing MGS rule. UID is optional unless syntax and explicit card field are valid; ambiguous/invalid nonempty UID or conflicting number/court → no candidate. Domestic public card may contain personal data; extract only needed explicit public facts, not private account data or arbitrary names. No inferred parties, hidden metadata or raw HTML storage. A preliminary identity candidate is not yet a full verified monitoring observation: only existing complete, strict hearing/event parser can produce that status. If facts are partial, keep identity suggestion distinctly labelled; no invented schedule.
4. Save URL-only record immediately without network. Only a separate explicit `Получить реквизиты с сайта суда` action dispatches discovery in an existing bounded worker; no automatic check during construction, render, background, clipboard monitoring or pairing. On completion check controller/lifecycle token (pause/detach/privacy lock invalidates view), exact row id+revision, unchanged canonical URL. Show confirmation with exact number/court/instance/optional UID and public source; explicit positive acceptance persists. If network error/manual CAPTCHA, keep URL and existing record, display clear reason and user-tappable official browser link, no polling retry. User may manually fill fields and verify via existing check instead.
5. Apply candidate using pure registry edit with expected generation+record revision+same URL identity+active manual record only. Revalidate candidate source canonical URI; conflict if user already entered a different number/court/instance/UID. Do not silently replace any manual value, PC lineage, local notes/title, records or existing good facts. If candidate confirms existing same values, no-op. Dedicated provenance (source locator, verified-at, separate from PC snapshot time) is required before displaying future standalone public detail facts as checked. Existing editManualFields may be reused only after proving all invariants; no change to registryId/local row ID. Keep one serial atomic encrypted commit; failed write leaves previous blob intact.
6. Following successful identity confirmation, existing monitorCandidate now becomes eligible and existing manual monitor can check. If first complete observation can be obtained from the same raw response, commit it under the same identity and current revision; avoid double requests. Otherwise explicit subsequent check is allowed. No data erased on temporary error. For SUDRF and VSRF, add separate exact locator + identity parsers with verified zone/instance before offering discovery. KAD remains explicit browser/manual challenge where existing adapter does not perform direct requests. Never broaden a host allowlist merely to claim completeness.

## Synthetic test fixtures / acceptance matrix

Use fake transport injected into core tests and ordinary app test worker; use no real court request. Reuse existing MGS fixture shape with invented identifiers, e.g.:

```html
<html><body><ul class="breadcrumb"><li><a href="/mgs">Синтетический городской суд</a></li></ul>
<div class="card-sud">
  <div class="row"><div class="left">Номер дела</div><div class="right">33-999999/2099</div></div>
  <div class="row"><div class="left">Уникальный идентификатор дела</div><div class="right">77RS9999-01-2099-999999-01</div></div>
</div></body></html>
```

Fixture locator: `https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/00000000-0000-4000-8000-000000000001` — only passed to fake transport in native tests, never requested on live network.

| Scenario | Expected strict check |
|---|---|
| Only URL pasted, supported path | Store URL locally, zero requests until explicit action. |
| Same valid synthetic URL, exact card, one court, one number | Candidate with explicit fields, instance appellate; no commit before confirmation. |
| User denies or closes confirmation | Existing registry bytes unchanged. |
| Paste contains known search-context query keys | Strip before validated storage/request; never show/send participant context. Unknown query key/duplicate rejected; no request. |
| Other host, private path, credentials, fragment, unsafe scheme, unknown path | No transport. |
| Alias redirect same exact path once | Allowed, canonical identity unchanged. |
| Redirect to another case, other origin or second redirect | Identity mismatch; candidate absent. |
| 401/403/429 or visible CAPTCHA over valid card | Manual required; never candidate, no bypass/cookie. |
| Empty/double case cards, inconsistent duplicated number, ambiguous multiple courts, judge breadcrumb-only, conflicting UID | No candidate; no persisted changes. |
| Missing court or number, bounded invalid UTF-8/oversize | Partial; no candidate. |
| Valid number/court with no UID | Explicit unknown UID, don't invent; normal check still does not silently bind UID. |
| Valid identity but missing event table | Identity-only confirmed; no VERIFIED observation until complete parser supports it. |
| Candidate from outdated revision, changed URL, archived/deleted row, linked PC row, or stale generation | Atomic reject; no overwrite. |
| Duplicate alias in another row | Existing registry dedup protects; no second case. |
| Manual fields prefilled and conflict | Explicit mismatch; preserve inputs, no blind update. |
| Candidate success, app restart | Stable registry ID, row ID, canonical link and verified provenance; encrypted storage only; notes/docs unchanged. |
| Simulated atomic write failure | Old state byte-for-byte unchanged, report failure. |
| Worker result after hide/privacy lock | No reopened dialog or late mutation without confirmation. |
| Existing exact normal monitoring case, old good observation, partial/offline/challenge response | Existing tests remain green; no prior facts erased. |
| 501+ synthetic participants in detail source | No arbitrary count cutoff; virtualized display; bounded total response/memory. Bootstrap must not infer role or completeness. |

## Separate next gates (do not mix with this commit)

- Optional background monitor: explicit default-off setting, OS WorkManager periodic scheduling under actual Android limits, rate/backoff and fair batch continuation across all enabled cases, one active job, network/battery constraints, manual check available, no bypass of CAPTCHA or identity gate. Retain offline registry permanently; work does not depend on PC session. Verify process restart, duplicate job prevention and cancellation. KAD manual-only reports honestly.
- Trusted Wi-Fi auto rediscovery: existing verified pairing and encrypted/authenticated scope, discovery advertises endpoint only; prove saved trust identity and explicit per-device grant before reading. Never use public links or credentials as discovery payload. Separate from independent monitor. One active PC + phone is account policy, not a device-wide cap.
- Download Windows from mobile account/settings: show `Скачать Windows-версию` + `Скоро` until an actual official HTTPS release landing page exists and the package passes distribution gate. Do not invent a URL, advertise private repository, auto-download, redirect through unknown hosts or confuse download QR with pairing QR. When real URL approved, explicit browser tap only.

**Acceptance**: native Kotlin unit tests incl. matrix, Android UI/instrumentation compile, lint, isolated Windows-built APK and later real-device synthetic acceptance. At this reviewed-design stage no code, native compile, APK, actual DNS/HTTP, scheduled monitoring or background permission has been changed. Eliminate disclosure of registry, party names and tokens in logs, telemetry and GitHub.
