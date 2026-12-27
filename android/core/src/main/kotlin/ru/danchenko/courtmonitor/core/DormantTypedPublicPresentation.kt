package ru.danchenko.courtmonitor.core

/**
 * Dormant typed view adapter, deliberately has no Activity/transport caller.
 * Only for a caller that has already obtained an authenticated, consent-scoped
 * v5 foreground LAN result from PersonalReaderProtocol. This function checks
 * presentation invariants; localOnly is not cryptographic proof of admission.
 * The current commercial cloud v3 reader cannot produce this typed view.
 * A future commercial reader needs separately reviewed typed authority.
 */
internal object DormantTypedPublicPresentation {
    private fun safe(s: String) = Character.codePointCount(s, 0, s.length) <= 512 &&
        s.none { it.code < 32 || it.code in 127..159 || it.code in 0x202a..0x202e ||
            it.code in 0x2066..0x2069 || it.code == 0x200e || it.code == 0x200f }

    fun project(result: PersonalReaderResult, caseRef: String, now: Long): List<PersonalDetailRow>? {
        if (!result.localOnly || !PublicMonitorLink.validRef(caseRef) ||
            !PersonalReaderDisplayPolicy.accessCurrent(result.access, now) ||
            result.access.accessUntil - result.access.checkedAt > 60L) return null
        val snapshot = result.snapshot ?: return null
        val cursor = result.cursor ?: return null
        if (cursor.generated != snapshot.generated || cursor.sequence <= 0 ||
            snapshot.generated > result.access.checkedAt + 300 ||
            PersonalReaderDisplayPolicy.snapshotStale(snapshot, now)) return null
        // Match only the exact reference in this one snapshot. Never join cloud
        // registry rows to LAN details by number, date, parties, or position.
        val row = snapshot.cases.filter { it.caseRef == caseRef }.singleOrNull() ?: return null
        val details = row.details ?: return null
        if (!PublicMonitorLink.eligible(row) || !listOf(row.number, row.courtName, row.instance,
                details.room).all(::safe) || !details.plaintiffs.all(::safe) ||
            !details.defendants.all(::safe)) return null
        return runCatching {
            // Do not feed legacy free-text hearing date or infer missing typed facts.
            PersonalCaseDetailPresentation.fields(row.number, row.courtName, row.instance,
                "", details, PublicMonitorLink.safeUrl(row.publicUrl)).toList()
        }.getOrNull()
    }
}
