package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test

class CommercialPairingPresentationTest {
    private val now = 1893456000L
    private val scope = CommercialPairingPresentation.Scope("1".repeat(64),"2".repeat(64),"3".repeat(64))
    private val transcript = CommercialPairingPresentation.Transcript(scope,"4".repeat(32),"5".repeat(32),"a".repeat(64),now,now+300,now+900)
    private fun model() = CommercialPairingPresentation(scope)
    private fun prepared() = model().apply { displayVerifiedTranscript(transcript,scope,now) }
    private fun confirmed() = prepared().apply { confirmComparison(transcript.fingerprint,true,scope,now+1) }
    private fun receipt(t: CommercialPairingPresentation.Transcript = transcript) =
        CommercialPairingPresentation.VerifiedReceipt(t,now+2,now+600)

    @Test fun noApprovalOrShortFingerprintCannotConfirm() {
        val m=prepared()
        assertEquals(transcript.fingerprint,m.fingerprintForComparison)
        assertThrows(IllegalArgumentException::class.java){ m.confirmComparison(transcript.fingerprint,false,scope,now+1) }
        assertThrows(IllegalArgumentException::class.java){ m.confirmComparison("a".repeat(8),true,scope,now+1) }
        assertThrows(IllegalArgumentException::class.java){ m.presentVerifiedReceipt(receipt(),scope,now+2) }
        assertEquals(CommercialPairingPresentation.View.WAITING_COMPARISON,m.view)
    }
    @Test fun scopeAndTranscriptMustMatchExactly() {
        val other=scope.copy(phone="9".repeat(64))
        assertThrows(IllegalArgumentException::class.java){ model().displayVerifiedTranscript(transcript.copy(scope=other),scope,now) }
        val m=confirmed()
        assertThrows(IllegalArgumentException::class.java){ m.presentVerifiedReceipt(receipt(transcript.copy(generation="6".repeat(32))),scope,now+2) }
        assertThrows(IllegalArgumentException::class.java){ m.presentVerifiedReceipt(receipt(transcript.copy(fingerprint="b".repeat(64))),scope,now+2) }
        assertEquals(CommercialPairingPresentation.View.LOCAL_CONFIRMED,m.view)
        m.presentVerifiedReceipt(receipt(),scope,now+2)
        assertEquals(CommercialPairingPresentation.View.CONFIRMED_NO_DATA,m.view)
        assertNull(m.fingerprintForComparison)
    }
    @Test fun expiryAndClockRegressionFailClosed() {
        val m=confirmed()
        assertThrows(IllegalArgumentException::class.java){ m.presentVerifiedReceipt(receipt(),scope,now+300) }
        assertEquals(CommercialPairingPresentation.View.EXPIRED,m.view)
        val n=confirmed(); n.tick(now,scope)
        assertEquals(CommercialPairingPresentation.View.UNCERTAIN,n.view)
        assertThrows(IllegalArgumentException::class.java){ n.presentVerifiedReceipt(receipt(),scope,now+2) }
        val p=confirmed(); p.presentVerifiedReceipt(receipt(),scope,now+2); p.tick(now+600,scope)
        assertEquals(CommercialPairingPresentation.View.EXPIRED,p.view)
    }
    @Test fun revokeAndRestartNeverRestoreReceipt() {
        val m=confirmed(); m.presentVerifiedReceipt(receipt(),scope,now+2); m.revoke()
        assertEquals(CommercialPairingPresentation.View.REVOKED,m.view)
        assertThrows(IllegalArgumentException::class.java){ m.displayVerifiedTranscript(transcript,scope,now+3) }
        assertThrows(IllegalArgumentException::class.java){ m.presentVerifiedReceipt(receipt(),scope,now+3) }
        val restarted=model()
        assertThrows(IllegalArgumentException::class.java){ restarted.presentVerifiedReceipt(receipt(),scope,now+3) }
        assertEquals(CommercialPairingPresentation.View.EMPTY,restarted.view)
    }
    @Test fun lostCurrentAuthorityAndReceiptTimeBounds() {
        val m=confirmed()
        assertThrows(IllegalArgumentException::class.java){ m.presentVerifiedReceipt(receipt().copy(observed=now),scope,now+2) }
        assertThrows(IllegalArgumentException::class.java){ m.presentVerifiedReceipt(receipt().copy(expires=now+901),scope,now+2) }
        assertThrows(IllegalArgumentException::class.java){ m.presentVerifiedReceipt(receipt(),null,now+2) }
        assertEquals(CommercialPairingPresentation.View.REVOKED,m.view)
    }
}
