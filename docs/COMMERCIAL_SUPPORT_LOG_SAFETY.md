# Commercial support log safety

Baseline f929160 had a safe structured support report (bounded codes/counts,
session-bound consent, no raw logs and no legacy commercial upload), but the
local exception report/error.log and action journal used Telegram-only masking.
The error dialog encouraged sending a raw report to support; arbitrary
exception messages, dynamic titles/labels, source traceback lines, old raw
journal tails, stdout/stderr or unlabelled credentials passed that filter.
This is a source-level exposure risk, not evidence that a real user's secrets
were leaked. No actual user files, secrets or logs were opened.

Commercial diagnostics now persist only fixed event labels, bounded version /
build / line information, known application module basenames and allowlisted
exception classes. No exception value, traceback source line, dynamic widget
text, unknown action text, arbitrary details, old crash/log contents or
unknown MCP stdout/stderr enters newly generated reports. A previous crash
marker means only that the last session did not finish normally; do not infer
a crash from a force close/power loss. The error dialog directs the user to the
existing structured report. Personal behavior is unchanged by this commercial
patch. Commercial web logging uses the same fixed labels. No changes to the
structured support payload, endpoints, consent, account binding or document
storage. No secret values are fetched from settings for redaction.

This change does not rewrite, scan, delete or certify old diagnostic logs;
older files may still contain sensitive information and must not be shared
as support evidence without review. The previous transient crash marker
retirement follows the existing startup behavior (commercial path never reads
its contents). New metadata-only logs reduce free-text troubleshooting on
purpose; if deeper diagnostics are necessary, create a separately scoped
explicit preview/consent workflow rather than weakening the safety boundary.
No production run, installation, real report upload or support email.
