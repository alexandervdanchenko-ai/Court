# Staff owner license operation identity (server candidate)

The existing protected `POST /api/staff/accounts/<account_id>/license` endpoint accepts an optional `operation_id`, a canonical lowercase UUIDv4. All existing action fields remain required and unchanged: extension days and expected paid-until, or block/unblock and expected status, with an enumerated reason. The route requires the existing staff cookie/CSRF and owner role. The actual session and actor role are rechecked under the same SQLite write transaction before mutation **or replay**.

For an explicit operation ID, a successful mutation stores the verified actor/account, canonical request digest and corresponding audit row reference in the additive `staff_license_operations` table within the same transaction. No session token, credential, payment, legal case or raw request is stored. The response is:

```json
{"ok":true,"operation_id":"11111111-1111-4111-8111-111111111111","audit_id":123,"before_value":"...","after_value":"..."}
```

A replay with the identical operation ID/actor/account/action and exact fields returns the same historic audited result without a second change or audit row, including after process restart. A conflicting reuse by another authorized owner, target or payload returns HTTP 409 with a generic error, no historical values. Revoked/expired sessions and support-role requests are denied before ledger lookup. The result is the original outcome, not a guarantee of current entitlement; fetch the account again for its current state. Refund holds are still enforced for any new extension or unblock, and extensions never create a payment or unblock an account.

Old callers without an operation ID retain the original response `{"ok":true}` and optimistic expected-state check. **Do not use the legacy request as a retry mechanism.** A future live client must persist the pending operation ID and exact confirmed request before submission, retry only the same approved operation when recovering an uncertain response, authenticate again and verify current entitlement/audit. This candidate does not wire native or web clients, grant new roles, deploy a migration, create credentials, configure payment/receipt policy, or enable any production surface.

Tests use only synthetic .invalid users, temporary SQLite, actual Flask test client, synthetic MFA and no network. Migration/additive schema and transactional concurrency/restart/rollback behavior require separate production deployment review and backup before any real data migration.
