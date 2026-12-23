# Personal calendar restore concurrency

Manual owner-local restore first makes a rescue backup, then replaces calendar rows. Previously, a second local calendar connection could commit a personal event after the rescue but before the replacement; the new event would not be in the rescue and could be lost. In the exact old source the synthetic interleaving regression failed (no conflict).

Restore now captures the target connection's SQLite data_version before creating a rescue, acquires BEGIN IMMEDIATE before comparing it again, and aborts if another connection committed in between. No writer can commit between that comparison and the replacement; an already active transaction is refused rather than implicitly committed. Source validation reads a single transaction, including committed WAL. A conflict preserves the current calendar and the generated rescue file, and the user may retry.

Windows fixture: five synthetic tests passed (concurrent writer, coherent normal rescue, committed source WAL, corrupt source, active own transaction). No actual calendar, court database, production profile, external documents, installer, or network transport was used. Existing owner-local semantics unchanged; this does not add implicit cloud or shared calendar backups.
