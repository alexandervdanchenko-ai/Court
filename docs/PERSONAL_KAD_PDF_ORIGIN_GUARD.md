# Personal KAD PDF origin safeguard (P0)

The personal 498201 source could accept a PDF URL referring to a different case and, after receiving an HTML viewer, fetch arbitrary PDF-looking inner links. This is a source-level vulnerability finding, not evidence that any actual user document was misfiled.

The correction binds the public PDF URL to the monitored, returned and current local case before analysis/download. The parser registers canonical document IDs only from official same-card PDF routes and keeps chronology text/legacy event keys when a link is rejected. Header result text survives, but foreign/invalid document links are not attributed. Act IDs from valid historical markup already match the PDF IDs; ambiguous existing registry rows are not rekeyed or deleted automatically. Existing personal file-name identity hash is unchanged.

A browser transfer must start on the fixed KAD origin, use same-origin credentials with redirects forbidden, and confirm the same case/document from the response URL before reading chunks or writing a file. An HTML viewer can provide at most two observed same-case/same-document PDF links from the same bounded response, never a guessed direct link after denial or challenge. A complete valid PDF is published without replacing an existing file. Interrupted/malformed/wrong-identity responses leave old files untouched.

Tests are synthetic (including historical committed public fixtures for parser structure); no real court request, CAPTCHA operation, user document reading or existing registry migration is performed. Previously downloaded files are preserved, not retroactively certified. Real-world historical file identity review would require a separately authorized bounded process.

Local case identity and case number are rechecked before a transfer, after it returns, and before applying the card metadata. A reassignment during the transfer aborts card application rather than linking the PDF to the reassigned case. A correctly downloaded file may remain unlinked in the original approved folder; it is not deleted or overwritten. These narrow checks are not a transactional CAS for the entire database.
