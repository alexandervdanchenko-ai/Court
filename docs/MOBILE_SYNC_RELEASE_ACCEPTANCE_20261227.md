# Mobile sync — release acceptance delta, 27 December 2026

Scope: independent read-only review of exact Android source `3834d2f993913bbe05235fba2c1bac3bb1ebce80`. No APK, device, account, case data, live relay, authority, actual network or release test. Existing fixture counts are historical, not rerun or added to new totals.

## Verified source boundary

- `android/app/build.gradle.kts` blob 016d55f1e78939a6f86580f732535e575ef96587 sets COMMERCIAL_READER_EXPERIMENTAL=false and empty origin. `CommercialReaderActivity.kt` blob 53838e395865c857326be42f27286c072950bbbb uses this gate and the older PersonalReaderProtocol. Keep disabled; this is not endpoint-to-endpoint transport.
- `CommercialForegroundPcStatus.kt` blob 84a53d8e1d525df0f7bd86f15b69efe16ebdbb96 is a dormant pure presenter, not a wire/authentication/dispatch adapter. Its `VerifiedSnapshot` must only follow a separately verified boundary. `CommercialPcStatusObservationContractTest.kt` uses test-only authority and a shared 31-row fixture; it is not the production adapter. `3834d2f` preview explicitly has no request action; no connection or result is implied.
- The independent PC check contract `3c5db5ea6508b2eeb9538beab85d77f305bd05ac`, server tests blob 041c7fb5c2f7cf71214d61c16f2400749b3202bb, is a model, not an installed PC task or service route. The endpoint contract and enrollment checklist at the Android ref explicitly hold native enrollment, authority, durable store, mailbox and application integration.

## New release acceptance matrix (not executed)

| User scenario | Required acceptance | State today |
|---|---|---|
| Pair phone in same LAN; subsequently mobile Internet | Both independently confirm pairing, data access explicit and scoped; changing network does not create second account/device or silently broaden scope | no native ceremony or transport |
| Computer replacement / phone loss / logout / re-pair | Old scope and queued work are invalid; new scope starts from a confirmed view; existing PC files and phone local data survive | synthetic contract only |
| Offline phone or PC, interrupted sync then reconnect | UI distinguishes last confirmed and pending/stale; ordinary reconnect does not invent success or erase local records; durable acknowledgement prevents duplicate effects | no durable runtime integration |
| Multiple ordinary button taps, app restart during wait, delayed response | One explicit fixed case check; retry does not schedule another job for the same intent; PC status only from current verified source; no arbitrary commands | pure fixture/model only |
| Foreground status age | Without a fresh observation, RUNNING must not be presented as current indefinitely. The shared test adapter applies a 60s fixture observation window on admission; the dormant reducer ticks only grant/delivery deadlines and explicitly signaled transport loss. A future adapter/UI must implement and test aging of current nonterminal observations even across mobile suspend/resume. Do not copy the synthetic 60s as a product guarantee without approval. | uncovered runtime acceptance, not a live defect |
| Expired entitlement / canceled consent | Working access closes; no silent sync or dispatch afterward, local files preserved; status of a previously acknowledged check is not falsely reported as current | model only |
| Privacy | Sync only explicitly selected public hearing/link deltas; no documents, credentials, personal notes or arbitrary execution; relay treated as delivery only | dormant envelope and contract, not verified production |
| Cross-platform release | Android native keystore/device support, lifecycle, durable admission/revocation, independent authority, actual PC handler, relay distribution and physical-device pairing confirmed in a separately approved isolated pilot | not yet implemented/accepted |

No runtime patch recommended against the isolated preview: activation would exceed the accepted source boundary. First implement the reviewed native integration gates; age/status acceptance belongs with the real adapter rather than weakening a presentation fixture. Do not publish APK or enable any endpoint based on these checks. Windows pilot independent.
