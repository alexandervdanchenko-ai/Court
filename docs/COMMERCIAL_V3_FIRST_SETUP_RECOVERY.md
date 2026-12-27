# V3 commercial first setup: controlled recovery after late failure

This is operational guidance for the new V3 source candidate, not an installer or a live recovery command.

## Failure window

The first setup verifies a fresh signed package, its complete inner file inventory, installed version files, stable launcher, and the isolated blank commercial profile. It moves only its own setup history directory to the immutable release-history record. It creates the initial current pointer last, exclusively.

If the preserved signed manifest expires, a profile or competing pointer appears, or the record/installed material changes before publication of that pointer, setup stops. The preserved record can exist without a current pointer. This is **not an active installation and not authority to launch the new executable**.

The process deliberately does not automatically delete, overwrite, move back, reuse, or relabel that record. Retrying ordinary first setup against the leftover record is rejected.

## Safe manual recovery

1. Stop the new setup attempt. Do not start the incomplete version, create a current pointer manually, weaken checks, or run the old installer over existing data.
2. Keep the installation root, incomplete version, and preserved history untouched until the operator verifies the exact product scope and failure cause. Check whether a legitimate previous installation, current pointer, or working profile exists. Do not access or modify the user's actual database as part of this recovery.
3. Independently validate the original signed release and preserved archive against the trusted update key and the intended compiled channel. A manifest that has expired needs separately authorized fresh release material; never use historical rollback verification as a first-install shortcut.
4. Only after establishing that this is an abandoned, isolated first-install attempt with no active pointer or working profile, obtain explicit approval for a separate, reversible quarantine of the incomplete installation material. Keep it available for inspection; do not silently delete it. Any conflicting active installation or working profile requires a separately reviewed migration/recovery workflow.
5. Start again with verified fresh release material and a truly blank authorized installation scope. Complete the ordinary setup checks and exclusive first pointer creation.

No automated recovery, database migration, or file deletion is implemented by this candidate. V1/V2 behavior is unchanged. Actual Windows/NTFS hardlink semantics, setup ACLs, anti-reparse behavior and the full signed installer remain mandatory native acceptance gates.
