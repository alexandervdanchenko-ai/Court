# Windows independent ordinary-act publication acceptance

Source-only correction of exact parent 16d0c2ee21a180286d3ee68010fd9b2864c91fa3 / tree 19323dd2929cf7979bf35702ea285e2e0e31ed0c, original exact base 583b0b8f478058f699a803657d356a5c0b0867eb. No production, installed binary, working profile, real cases, live court, credentials or main changes.

## Native findings and bounded correction
On Windows Python 3.12 the exact parent fails three repeat-publication tests (same URL / equal bytes, changed version repeat, HTML repeat). In a real synthetic write_document run the newly closed .part lstat and fstat have identical dev, inode, length, mtime and safe attrs but different ctime_ns. This is native evidence, not a Linux mock; _digest aborts before hashing, producing extra numbered files. Compare dev/inode/size/mtime for Windows cross-origin observation; continue checking full identities separately and unchanged before/after digest for handle and pathname. No weakened same-source stability check or overwrite. On non-Windows keep complete cross-origin equality. Existing alias/multiple-link/reparse/offline exclusions remain.

Additional native regression: directory and unresolvable relative prior reference were treated as missing. Preserve existing nonregular/alias/placeholder and relative/drive-relative references; a missing file is recoverable only when its parent is a reachable ordinary directory. A missing parent, unknown network/cloud root or inaccessible reference remains unchanged. Empty ordinary file in known directory retains earlier recovery behavior. Actual missing file rebind only after complete successful publication.

## Exact isolated test evidence
- Original exact 16d0c2e: 49 pass, 4 fail, 1 skip in 54 collected; three repeat failures plus prior unrelated test_mosgorsud.py::test_batch_add_by_search_links. On exact base 583b0b8 the latter independently fails at batch.py:459, synthetic FakeSession has no attribute s; no fixture patch to hide it.
- Corrected helper/test: 55 pass, 1 same unrelated fail, 2 skips (Windows cannot create symlinks in environment) in 58 collected. All three native repeat checks now pass, both distinct URL identity checks and all ordinary collision tests except the two symlink-permission skips pass. No statement of real symlink runtime acceptance.
- Independent harness: real Database + monitor._apply_card + MG.download_doc on mocked HTTP responses. Create synthetic case, two same-title distinct URLs write two correctly bound local files through actual sorter; repeat existing rows does not call network; separate local dossier copy retains old bytes; incomplete replacement keeps prior SQLite reference, then success restores only missing file; SQLite lookup and byte-open assertions pass. Directory/relative unknown references and personal legacy behavior pass. Original 2/4, corrected 4/4. These synthetic bytes are not valid PDFs and parser logs that; only storage and bytes/path correspondence are tested, no GUI file opening or live court.

Scope excludes KAD, other case exports, common folder-authority migrations and full EXE. Known URL with an existing file is not automatically downloaded on ordinary monitor polling. Historic collision recovery cannot reconstruct lost material. No broader release claim.

Native paths on D: isolated proof root `D:\CourtMonitor-ordinary-act-independent-16d0c2e`. Exact parent runtime/test blobs verified. Corrected helper Git blob a6ef05210791ee4f4380b1a83ea98b8bb568a679; test a50982da762fabb8c6873267d2d86c74005df35f. SHA256: helper BB0150B3681B2F8ACABFF03B4CEF8D79A6DDF07BDA28CE4748C16A4FC00B3BB8; test CCCD5784EFA30F3BAD9B07F238A37EB8C4EF3D4355B0D859C83F07A3C6891959.

Proof log SHA256:
- native.txt 35CCA336DB620C161152C40624BDCA240A5E63FBA599413A574AF25E3E4416E8
- corrected-native.txt 6B2D87BC1A156ED7813ECE7D4DE6A220F085AB9D2B99FC49E456C49AD216895F
- independent-native-v2.txt 2AE4F5CE76C2C19C97B2A1EB5FCA9A0F3BE4233A29CCFC9FB3919FBDB1E676B4
- corrected-independent-v2.txt F2B529959F7B883201B2A834789980F328B221D17194AE19DB4F89FFAF95F39C
- publish-identity-debug.txt B243DD32F759286D303C275E2827A85DD86CB09B6671280AF564EBC1BB911212
- baseline-unrelated-test.txt 300BADD0934D28C2DD9F5822B67CD7D06944F2CD5DD430F888AE58481D6AEF6D
- independent_harness_v2.py 16C7310802FFA2B95DD6DBD4A5E27541EE640819024749B6EEF2ACA36B7BA848
