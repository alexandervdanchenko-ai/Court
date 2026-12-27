package ru.danchenko.courtmonitor.core

import java.util.UUID
import org.junit.Assert.*
import org.junit.Test

/**
 * TEST ONLY: decision matrix for already-authenticated foreground observations.
 * No decoder, wire authenticity flag, signature verifier, endpoint, transport,
 * command dispatcher or credentials. A future reviewed authority supplies the
 * actual authenticated binding; TSV rows are synthetic fixture values only.
 */
class CommercialPcStatusObservationContractTest {
    private val id="abcdef01-2222-4333-8444-555555555555"
    private val issued=100L
    private val deadline=500L
    private val grantExpiry=1000L
    private val maxAge=60L // fixture freshness; no delivery or background guarantee
    private val expected=CommercialForegroundPcStatus.Scope("a".repeat(64),"b".repeat(64),"c".repeat(64),"d".repeat(32),"e".repeat(32))
    private data class FixtureAuthority(val scope: CommercialForegroundPcStatus.Scope,val active:Boolean,val expires:Long)
    private data class FixtureObservation(
        val scope: CommercialForegroundPcStatus.Scope,val command:String,val observed:Long,val state:String,
        val authenticatedByFixture:Boolean // test-only, never a raw transport field
    )
    private fun canonical(s:CommercialForegroundPcStatus.Scope):Boolean =
        listOf(s.account,s.phone,s.pc).all { it.matches(Regex("[0-9a-f]{64}")) } &&
        listOf(s.pair,s.generation).all { it.matches(Regex("[0-9a-f]{32}")) }

    private fun admit(value:FixtureObservation,authority:FixtureAuthority,last:Long,now:Long):CommercialForegroundPcStatus.VerifiedSnapshot? {
        if (!value.authenticatedByFixture || !authority.active || now>=authority.expires ||
            !canonical(value.scope) || value.scope!=expected || authority.scope!=expected) return null
        val idCanonical=try { UUID.fromString(value.command).toString()==value.command } catch (_:IllegalArgumentException) { false }
        if (!idCanonical || value.command!=id) return null
        val state=CommercialForegroundPcStatus.Remote.values().firstOrNull { it.name.lowercase(java.util.Locale.ROOT)==value.state } ?: return null
        if (value.observed !in issued..now || value.observed<=last || now-value.observed>maxAge) return null
        if (state in setOf(CommercialForegroundPcStatus.Remote.WAITING,CommercialForegroundPcStatus.Remote.CONFIRMATION_REQUIRED) &&
            value.observed>=deadline) return null
        if (state==CommercialForegroundPcStatus.Remote.EXPIRED && value.observed<deadline) return null
        // Test-only adapter. Actual authentication is a separate required gate.
        return CommercialForegroundPcStatus.VerifiedSnapshot(value.scope,value.command,value.observed,state)
    }

    private fun case(variant:String,observed:Long,state:String):Pair<FixtureObservation,FixtureAuthority> {
        var scope=expected;var current=expected;var active=true;var proof=true;var command=id
        when(variant){
            "account" -> scope=scope.copy(account="f".repeat(64))
            "phone" -> scope=scope.copy(phone="f".repeat(64))
            "pc" -> scope=scope.copy(pc="f".repeat(64))
            "pair" -> scope=scope.copy(pair="f".repeat(32))
            "generation" -> scope=scope.copy(generation="f".repeat(32))
            "upper_account" -> scope=scope.copy(account=scope.account.uppercase(java.util.Locale.ROOT))
            "noncanonical_id" -> command=id.uppercase(java.util.Locale.ROOT)
            "wrong_id" -> command="11111111-2222-4333-8444-555555555555"
            "current_generation" -> current=current.copy(generation="f".repeat(32))
            "revoked_authority" -> active=false
            "unverified" -> proof=false
            "normal" -> {}
            else -> error("unknown fixture")
        }
        return FixtureObservation(scope,command,observed,state,proof) to FixtureAuthority(current,active,grantExpiry)
    }

    @Test fun sharedDecisionMatrixFeedsOnlyAdmittedSnapshotsToReducer(){
        val rows=javaClass.getResourceAsStream("/commercial_pc_status_observation_cases.tsv")!!
            .bufferedReader(Charsets.US_ASCII).useLines { lines->lines.filter { !it.startsWith("#") }.map { it.split('\t') }.toList() }
        assertEquals(31,rows.size)
        for (row in rows) {
            require(row.size==7)
            val (name,decision,state,observed,last)=row
            val now=row[5].toLong()
            val (value,authority)=case(row[6],observed.toLong(),state)
            val accepted=admit(value,authority,last.toLong(),now)
            assertEquals(name,decision=="accept",accepted!=null)
            val m=CommercialForegroundPcStatus(expected,grantExpiry,maxAge).apply { begin(id,issued,deadline) }
            if (accepted!=null) {
                m.accept(accepted,authority.scope,now)
                // Accepted WAITING observed before deadline but viewed later is uncertain.
                val expectedView=if (now>=deadline && accepted.state in setOf(CommercialForegroundPcStatus.Remote.WAITING,
                    CommercialForegroundPcStatus.Remote.CONFIRMATION_REQUIRED)) "UNCERTAIN" else accepted.state.name
                assertEquals(name,expectedView,m.view.name)
            } else {
                // In real UI expiry/revocation also invalidates the displayed grant.
                // No rejected observation can produce a false completion.
                if (!authority.active || authority.scope!=expected) m.revoke() else m.tick(now)
                assertFalse(name,m.view==CommercialForegroundPcStatus.View.COMPLETE)
            }
        }
    }

    @Test fun duplicateAfterTransportLossDoesNotRecoverWithoutFreshProof(){
        val m=CommercialForegroundPcStatus(expected,grantExpiry,maxAge).apply { begin(id,issued,deadline) }
        val (value,authority)=case("normal",120,"running")
        m.accept(admit(value,authority,110,120)!!,authority.scope,120)
        m.transportLost()
        assertNull(admit(value,authority,120,121))
        assertEquals(CommercialForegroundPcStatus.View.UNCERTAIN,m.view)
        val (fresh,actual)=case("normal",130,"running")
        m.accept(admit(fresh,actual,120,130)!!,actual.scope,130)
        assertEquals(CommercialForegroundPcStatus.View.RUNNING,m.view)
    }
}
