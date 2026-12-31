# CourtMonitor — macOS native fixture recovery, 2026-12-31

**Scope: exact, isolated public fixture sources only. Not a complete application or commercial release.**

The three independent fixture source commits below each have the sole clean parent `edaac761ab9155cc6e4d33ee49d4e087703fe1dc`. A fresh source checkout can recover each fixture from its exact commit and compare its tree and recorded file metadata without a local disk backup.

| Fixture | Source commit | Exact tree | Verified native run |
|---|---|---|---|
| Combined profile/storage fixture (three files, synthetic only) | `9ba5096b0e6664d6993b586410d1b6e4c6b65fa9` | `93b165dadcfbf9bb025e625e79e118e42105453c` | [52931991028](https://github.com/alexandervdanchenko-ai/Court/actions/runs/52931991028), job 163876850096, five of five steps successful |
| Same-process cooperative Qt lock fixture | `bc34f559fa714041c547dcfc280b58dc9fbd4f47` | `0da6600794b9d1921e1ee49e2cd80990a50fc9b7` | [52939325185](https://github.com/alexandervdanchenko-ai/Court/actions/runs/52939325185), job 163901269503, five of five steps successful |
| Two-process cooperative Qt lock fixture | `dd1273d0571a43641d2ad56bc319a6c3e4f56122` | `827b26a83d8df265af2ae6ad705a87ca5563bb48` | [52940347389](https://github.com/alexandervdanchenko-ai/Court/actions/runs/52940347389), job 163904717573, five of five steps successful |

The single-file same-process fixture is 4,250 bytes, Git blob `1bd25960759bde87446f8c8bee68fb67390953ef`. The two-process fixture is 7,661 bytes, Git blob `3bfdbd82494934ad450a1e344f6bb96951d17b31`.

The earlier attempt [52938112655](https://github.com/alexandervdanchenko-ai/Court/actions/runs/52938112655), job 163897241987, failed its isolated source/dependency pin check. This failure remains recorded; a later successful fixture does not convert it to a pass.

These records do not establish recovery of the complete commercial macOS app, actual application startup, credential storage, signing, notarization, production access, or distribution readiness. No runnable product bundle is attached.
