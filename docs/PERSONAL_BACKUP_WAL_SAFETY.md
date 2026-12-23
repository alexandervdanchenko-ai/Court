# Personal SQLite backup and restore safety

The former personal restore copied only the main file and deleted target WAL/SHM after validating the source through SQLite. A valid source with committed transactions still in WAL could lose cases, hearing data and document metadata. A missing source could also create an empty database during backup, and same-second outputs could collide.

The updated personal path uses SQLite's logical backup, validates both staged input and result, requires a quiet existing target with an exclusive SQLite lock, creates a verified unique rescue backup before replacement, and preserves an IN_PROGRESS marker on interruption to prevent automatic replay. It never deletes target WAL/SHM manually. Missing or incompatible databases, foreign commercial profiles, and unverified TEST operations fail closed.

Windows synthetic proof: 9/9 tests passed in a unique D: fixture (including open committed WAL, competing writer, failed rescue, interrupted copying, incompatible/foreign/missing source, collision-safe snapshots and TEST guards). Only fixture files were read/written; no real user profile, database, or installer was touched.

The main database contains document metadata, not copies of external case-folder documents. The separate owner-local calendar database is not implicitly uploaded or included in general/shared backups. Its existing explicit owner-local backup path is distinct. Full separate document and calendar recovery remains to be verified with a user-selected destination, and real application shutdown/installer recovery requires acceptance in an isolated profile.
