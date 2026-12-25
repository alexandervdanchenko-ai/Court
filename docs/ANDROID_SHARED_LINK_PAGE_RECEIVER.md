# Dormant Android authenticated shared-link page staging

Exact source parent efe5525. No UI, transport, permission, default enablement,
local case writes, calendar-note schema or real service. This receiver is
only the local bridge for the synthetic page/1 protocol exercised in
server/tests/shared_link_page_lab.py. The independent durable PoP/data channel
lab delegates via _channel_handler; composition with page handlers and an
actual native verifier/transport remains a separate integration gate.

The server link registry contains canonical *public case URLs*, not case
documents, credentials, private notes, calendars or participant fields.
Although the current synthetic transport encrypts messages, the server's
link registry itself contains URLs (not an end-to-end opaque relay). No claim
of server-blind encryption at rest. Each device may independently derive
public court calendar facts from supported monitored sources, and the sender's
private calendar is not part of this contract.

The caller supplies explicit consent and current opaque account/session/device
digests, role, generation and expiry from the verified independent device
grant. It must authenticate AEAD and request/reply binding before constructing
VerifiedReply; the receiver is not that verifier. It requires fresh matching
admission before/after each response and final release; the caller must still
recheck at any future actual publication/commit. Page bytes and count limited
to the existing 512 KiB plaintext and 2048-link page, no global registry count
cap. Strict canonical ASCII envelope, exact fields/types, depth and duplicate
rejection, account+generation binding, request digest replay, cursor cycling,
same revision/snapshot/total, contiguous offsets, nonempty progress, final
completion and monotonic previous view. No partial view returned. Removed
links are advisory and **never delete local cases, events, notes or documents**.

Wire canonical output is the existing Python shared_link_view policy
(MGS/KAD/VS/narrow SUDRF). It is deliberately **not** PublicMonitorLink or a
network permission, including official link variants whose independent parser
is unsupported. No automatic navigation/monitoring. Unknown or invalid
canonical links cause the complete staging attempt to fail closed, not a
partial registry update. No credentials/documents/notes in wire fields.

Tests use only synthetic URLs, fake authenticated replies/authority and clocks;
fixture envelope matches Python canonical ASCII, with mixed pages,
revocation/rekey/expiry, foreign scope, replay, invalid URL/fields, duplicate
JSON, rollback, disconnect and 16,579-link pagination. This is not actual
device authorization, real transport, iOS parity or production deployment.
