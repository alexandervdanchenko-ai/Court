package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test

class CommercialBuyerCabinetPresentationTest {
    private val email = "lawyer@example.invalid"
    private val origin = "https://courtmonitor.ru"
    private fun view() = CommercialBuyerCabinetPresentation.start(true,origin,email)
    private fun p(email: String = this.email, state: String = "trial", checked: Long = 100,
                  access: Long = 1000, display: Long = 160) = CommercialBuyerCabinetPresentation.Projection(email,state,checked,access,display)
    @Test fun gateAndNoGrantFallback() {
        assertFalse(CommercialBuyerCabinetPresentation.available(false,origin))
        assertFalse(CommercialBuyerCabinetPresentation.available(true,"https://other.invalid"))
        assertFalse(CommercialBuyerCabinetPresentation.available(true,origin+"/"))
        assertThrows(IllegalArgumentException::class.java) { CommercialBuyerCabinetPresentation.start(false,origin,email) }
        val v=view();assertEquals(CommercialBuyerCabinetPresentation.State.UNAVAILABLE,v.state);assertNull(v.email)
    }
    @Test fun exactTrialAndPaidFreshness() {
        val v=view();v.showVerified(p(),email,101);assertEquals(CommercialBuyerCabinetPresentation.State.TRIAL,v.state)
        assertEquals(email,v.email);assertEquals(1000L,v.accessUntil)
        v.showVerified(p(state="active",checked=102,display=162),email,102)
        assertEquals(CommercialBuyerCabinetPresentation.State.ACTIVE,v.state)
        v.tick(162,email);assertEquals(CommercialBuyerCabinetPresentation.State.EXPIRED,v.state);assertNull(v.email)
        v.showVerified(p(checked=163,display=223),email,163);assertEquals(CommercialBuyerCabinetPresentation.State.TRIAL,v.state)
    }
    @Test fun wrongAccountAndUnknownEntitlementDoNotRetainOldView() {
        val v=view();v.showVerified(p(),email,101);v.showVerified(p(email="other@example.invalid"),email,102)
        assertEquals(CommercialBuyerCabinetPresentation.State.UNAVAILABLE,v.state);assertNull(v.email)
        v.showVerified(p(state="owner"),email,103);assertEquals(CommercialBuyerCabinetPresentation.State.UNAVAILABLE,v.state)
        v.showVerified(p(checked=104,display=164),email,104);v.tick(105,"other@example.invalid")
        assertEquals(CommercialBuyerCabinetPresentation.State.REVOKED,v.state);assertNull(v.accessUntil)
    }
    @Test fun malformedOrExpiredAndClockRollbackFailClosed() {
        val v=view();for (bad in listOf(p(checked=110),p(display=161),p(access=120,display=121),p(display=100))) {
            v.showVerified(bad,email,105);assertEquals(CommercialBuyerCabinetPresentation.State.UNAVAILABLE,v.state)
        }
        v.showVerified(p(),email,106);v.tick(104,email);assertEquals(CommercialBuyerCabinetPresentation.State.REVOKED,v.state)
        v.showVerified(p(),email,107);assertNull(v.email)
    }
    @Test fun delayedOlderProjectionCannotReopenOrOverwrite() {
        val v=view();v.showVerified(p(checked=102,display=162),email,102)
        v.showVerified(p(checked=101,display=161),email,103)
        assertEquals(CommercialBuyerCabinetPresentation.State.UNAVAILABLE,v.state);assertNull(v.email)
        v.showVerified(p(checked=104,display=164,access=104+31L*86400),email,104)
        assertEquals(CommercialBuyerCabinetPresentation.State.UNAVAILABLE,v.state)
    }
    @Test fun lossAndLogoutClearOnlyPresentationAndNoSecretLogs() {
        val v=view();val profile=p();v.showVerified(profile,email,101)
        assertFalse(profile.toString().contains(email));assertFalse(v.toString().contains(email))
        v.unavailable();assertNull(v.email);assertEquals(CommercialBuyerCabinetPresentation.State.UNAVAILABLE,v.state)
        v.showVerified(p(checked=102,display=162),email,102);v.revoke();v.showVerified(p(),email,103);assertNull(v.email)
    }
}
