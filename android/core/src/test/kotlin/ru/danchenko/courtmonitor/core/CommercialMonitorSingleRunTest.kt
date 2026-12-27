package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test
import java.util.concurrent.FutureTask
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.JobTicket

class CommercialMonitorSingleRunTest {
    private val ticket=JobTicket("a".repeat(64),1,15)
    @Test fun oneRunOnlyAndNormalFinishExactlyOnce(){
        val lifecycle=CommercialMonitorSingleRun<Int>()
        val run=requireNotNull(lifecycle.start(ticket,1))
        assertNull(lifecycle.start(ticket,2))
        assertTrue(lifecycle.finish(run));assertFalse(lifecycle.finish(run))
        val next=requireNotNull(lifecycle.start(ticket,3))
        assertFalse(lifecycle.finish(run));assertTrue(lifecycle.finish(next))
    }
    @Test fun stopCancelsFutureEvenWhenAttachedLate(){
        val lifecycle=CommercialMonitorSingleRun<Int>()
        val run=requireNotNull(lifecycle.start(ticket,1))
        assertFalse(lifecycle.stop(ticket.copy(generation=2)))
        assertTrue(lifecycle.stop(ticket));assertTrue(run.isCancelled())
        val task=FutureTask{1};run.attach(task)
        assertTrue(task.isCancelled);assertFalse(lifecycle.finish(run))
    }
    @Test fun destroyCancelsRunningAndFutureOldCompletionCannotFinishNew(){
        val lifecycle=CommercialMonitorSingleRun<Int>()
        val run=requireNotNull(lifecycle.start(ticket,1))
        val task=FutureTask{1};run.attach(task)
        lifecycle.destroy()
        assertTrue(task.isCancelled);assertTrue(run.isCancelled())
        val next=requireNotNull(lifecycle.start(ticket.copy(generation=2),2))
        assertFalse(lifecycle.stop(ticket));assertFalse(lifecycle.finish(run));assertTrue(lifecycle.finish(next))
    }
}
