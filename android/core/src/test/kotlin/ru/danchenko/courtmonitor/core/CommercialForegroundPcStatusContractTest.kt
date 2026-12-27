package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test

class CommercialForegroundPcStatusContractTest {
    private val scope = CommercialForegroundPcStatus.Scope("a".repeat(64), "b".repeat(64), "c".repeat(64), "d".repeat(32), "e".repeat(32))
    private val id = "11111111-2222-4333-8444-555555555555"
    private val model get() = CommercialForegroundPcStatus(scope,1000,60).apply { begin(id,100,500) }
    // Synthetic adapter only; no real verifier, transport, keys or endpoint.
    private fun snapshot(s: CommercialForegroundPcStatus.Remote, at: Long, bound: CommercialForegroundPcStatus.Scope=scope,
                         command: String=id)=CommercialForegroundPcStatus.VerifiedSnapshot(bound,command,at,s)
    @Test fun buttonAndTransportLossNeverComplete() {
        val m=model
        assertEquals(CommercialForegroundPcStatus.View.WAITING,m.view)
        m.transportLost()
        assertEquals(CommercialForegroundPcStatus.View.UNCERTAIN,m.view)
        assertTrue(m.label.contains("результат не подтверждён"))
        assertThrows(IllegalArgumentException::class.java){m.begin(id,101,500)}
    }
    @Test fun offlineExpiryNeedsAuthenticLateStatus() {
        val m=model
        val previous=snapshot(CommercialForegroundPcStatus.Remote.WAITING,499)
        m.accept(previous,scope,499); assertEquals(CommercialForegroundPcStatus.View.WAITING,m.view)
        m.accept(previous,scope,500); assertEquals(CommercialForegroundPcStatus.View.UNCERTAIN,m.view)
        assertThrows(IllegalArgumentException::class.java){
            m.accept(snapshot(CommercialForegroundPcStatus.Remote.WAITING,500),scope,500)
        }
        m.accept(snapshot(CommercialForegroundPcStatus.Remote.EXPIRED,500),scope,510)
        assertEquals(CommercialForegroundPcStatus.View.EXPIRED,m.view)
    }
    @Test fun runningPersistsBeyondDeliveryTtlAndUnknownAckCanRecover() {
        val m=model
        m.accept(snapshot(CommercialForegroundPcStatus.Remote.RUNNING,110),scope,110)
        m.accept(snapshot(CommercialForegroundPcStatus.Remote.RUNNING,490),scope,490)
        m.tick(500);assertEquals(CommercialForegroundPcStatus.View.RUNNING,m.view)
        m.transportLost();assertEquals(CommercialForegroundPcStatus.View.UNCERTAIN,m.view)
        m.accept(snapshot(CommercialForegroundPcStatus.Remote.RUNNING,490),scope,501)
        assertEquals(CommercialForegroundPcStatus.View.UNCERTAIN,m.view)
        m.accept(snapshot(CommercialForegroundPcStatus.Remote.COMPLETE,520),scope,520)
        assertEquals(CommercialForegroundPcStatus.View.COMPLETE,m.view)
    }
    @Test fun verifiedTerminalSnapshotMaySkipIntermediatePolling() {
        val m=model; m.tick(500)
        m.accept(snapshot(CommercialForegroundPcStatus.Remote.COMPLETE,600),scope,610)
        assertEquals(CommercialForegroundPcStatus.View.COMPLETE,m.view)
        assertThrows(IllegalArgumentException::class.java){
            m.accept(snapshot(CommercialForegroundPcStatus.Remote.RUNNING,611),scope,611)
        }
        assertEquals(CommercialForegroundPcStatus.View.COMPLETE,m.view)
    }
    @Test fun wrongScopeCommandTimeAndReplacedPairReject() {
        val m=model
        for (different in listOf(scope.copy(account="other"),scope.copy(phone="other"),
            scope.copy(pc="other"),scope.copy(pair="other"),scope.copy(generation="other"))) {
            assertThrows(IllegalArgumentException::class.java){
                m.accept(snapshot(CommercialForegroundPcStatus.Remote.COMPLETE,110,different),scope,111)
            }
            assertThrows(IllegalArgumentException::class.java){
                m.accept(snapshot(CommercialForegroundPcStatus.Remote.COMPLETE,110),different,111)
            }
        }
        assertThrows(IllegalArgumentException::class.java){
            m.accept(snapshot(CommercialForegroundPcStatus.Remote.COMPLETE,110,command="other"),scope,111)
        }
        assertThrows(IllegalArgumentException::class.java){
            m.accept(snapshot(CommercialForegroundPcStatus.Remote.COMPLETE,112),scope,111)
        }
        assertEquals(CommercialForegroundPcStatus.View.WAITING,m.view)
    }
    @Test fun revocationAndGrantExpiryHideTerminalStatus() {
        for ((i,m) in listOf(model,model).withIndex()) {
            m.accept(snapshot(CommercialForegroundPcStatus.Remote.COMPLETE,110),scope,110)
            if (i==0) m.tick(1000) else m.revoke()
            assertEquals(CommercialForegroundPcStatus.View.REVOKED,m.view)
            assertThrows(IllegalArgumentException::class.java){
                m.accept(snapshot(CommercialForegroundPcStatus.Remote.COMPLETE,110),scope,999)
            }
        }
    }
    @Test fun negativeAcknowledgementsStayDistinct() {
        for (r in listOf(CommercialForegroundPcStatus.Remote.DECLINED,CommercialForegroundPcStatus.Remote.RATE_LIMITED,
                         CommercialForegroundPcStatus.Remote.REVOKED,CommercialForegroundPcStatus.Remote.FAILED)) {
            val m=model; m.accept(snapshot(r,110),scope,110)
            assertEquals(r.name,m.view.name)
            assertFalse(m.label.contains("подтверждение завершения"))
        }
    }
    @Test fun nonterminalObservationAgesWithoutExplicitTransportLoss() {
        for (r in listOf(CommercialForegroundPcStatus.Remote.WAITING,
            CommercialForegroundPcStatus.Remote.CONFIRMATION_REQUIRED,
            CommercialForegroundPcStatus.Remote.RUNNING)) {
            val m=model
            m.accept(snapshot(r,110),scope,110)
            m.tick(170); assertEquals(r.name,m.view.name)
            m.tick(171); assertEquals(CommercialForegroundPcStatus.View.UNCERTAIN,m.view)
            m.accept(snapshot(r,110),scope,172)
            assertEquals(CommercialForegroundPcStatus.View.UNCERTAIN,m.view)
            m.accept(snapshot(r,173),scope,173)
            assertEquals(r.name,m.view.name)
        }
    }
    @Test fun staleNewerAndRegressedClockDoNotPresentCurrentRunning() {
        val m=model
        m.accept(snapshot(CommercialForegroundPcStatus.Remote.RUNNING,110),scope,110)
        assertThrows(IllegalArgumentException::class.java) {
            m.accept(snapshot(CommercialForegroundPcStatus.Remote.RUNNING,120),scope,181)
        }
        assertEquals(CommercialForegroundPcStatus.View.UNCERTAIN,m.view)
        m.accept(snapshot(CommercialForegroundPcStatus.Remote.RUNNING,182),scope,182)
        m.tick(181); assertEquals(CommercialForegroundPcStatus.View.UNCERTAIN,m.view)
        m.tick(183); assertEquals(CommercialForegroundPcStatus.View.UNCERTAIN,m.view)
        m.accept(snapshot(CommercialForegroundPcStatus.Remote.COMPLETE,184),scope,184)
        m.tick(250); assertEquals(CommercialForegroundPcStatus.View.COMPLETE,m.view)
        m.tick(1000); assertEquals(CommercialForegroundPcStatus.View.REVOKED,m.view)
    }
    @Test fun directObservationDeniesStaleTerminalOrPrematureExpiry() {
        val early=model
        assertThrows(IllegalArgumentException::class.java) {
            early.accept(snapshot(CommercialForegroundPcStatus.Remote.EXPIRED,110),scope,110)
        }
        assertEquals(CommercialForegroundPcStatus.View.WAITING,early.view)
        val m=model
        m.accept(snapshot(CommercialForegroundPcStatus.Remote.RUNNING,110),scope,110)
        assertThrows(IllegalArgumentException::class.java) {
            m.accept(snapshot(CommercialForegroundPcStatus.Remote.COMPLETE,120),scope,181)
        }
        assertEquals(CommercialForegroundPcStatus.View.UNCERTAIN,m.view)
        m.accept(snapshot(CommercialForegroundPcStatus.Remote.COMPLETE,182),scope,182)
        assertEquals(CommercialForegroundPcStatus.View.COMPLETE,m.view)
    }
    @Test fun russianForegroundLabelsDoNotPromiseBackgroundOrSuccess() {
        val expected = mapOf(
            CommercialForegroundPcStatus.Remote.WAITING to "Запрос ожидает ответа ПК",
            CommercialForegroundPcStatus.Remote.CONFIRMATION_REQUIRED to "Требуется подтверждение на ПК",
            CommercialForegroundPcStatus.Remote.RUNNING to "Проверка выполняется на ПК",
            CommercialForegroundPcStatus.Remote.COMPLETE to "Получено подтверждение завершения на ПК",
            CommercialForegroundPcStatus.Remote.DECLINED to "Запрос отклонён",
            CommercialForegroundPcStatus.Remote.EXPIRED to "ПК не подтвердил запрос до истечения срока",
            CommercialForegroundPcStatus.Remote.REVOKED to "Подключение больше недействительно",
            CommercialForegroundPcStatus.Remote.RATE_LIMITED to "Повторная проверка ограничена",
            CommercialForegroundPcStatus.Remote.FAILED to "ПК сообщил об ошибке"
        )
        assertEquals("Проверить дела на компьютере",CommercialForegroundPcStatus(scope,1000,60).label)
        for ((remote,label) in expected) {
            val m=model
            val observed=if (remote==CommercialForegroundPcStatus.Remote.EXPIRED) 500L else 110L
            m.accept(snapshot(remote,observed),scope,observed)
            assertEquals(label,m.label)
        }
    }
}
