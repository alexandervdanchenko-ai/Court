package ru.danchenko.courtmonitor.core

import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class SnapshotPolicyTest {
    @Test
    fun `v2 stamp binds author and rejects transport substitution`() {
        val snapshot = snapshot(v = 2, node = "pc-a", sequence = 5, generated = 1_700_000_000)
        val stamp = SnapshotPolicy.stamp(snapshot, "pc-a")
        assertTrue(SnapshotPolicy.admits(stamp, 4))
        assertFalse(SnapshotPolicy.admits(stamp, 5))
        assertFalse(SnapshotPolicy.admits(stamp, 6))
        assertThrows(CoreException::class.java) { SnapshotPolicy.stamp(snapshot, "pc-b") }
        assertThrows(CoreException::class.java) { SnapshotPolicy.stamp(snapshot.copy(v = 1), "pc-a") }
        assertThrows(CoreException::class.java) { SnapshotPolicy.stamp(snapshot.copy(snapshotSeq = 0), "pc-a") }
        assertThrows(CoreException::class.java) { SnapshotPolicy.stamp(snapshot.copy(node = null), "pc-a") }
    }

    @Test
    fun `same author sequence wins over clock while other authors use generation time`() {
        val current = SnapshotStamp("pc-a", 5, 1_700_000_000)
        val newer = SnapshotStamp("pc-a", 6, 1_600_000_000)
        assertTrue(SnapshotPolicy.preferred(newer, current))
        assertFalse(SnapshotPolicy.preferred(current, newer))
        assertTrue(SnapshotPolicy.preferred(SnapshotStamp("pc-b", 1, 1_800_000_000), newer))
        assertTrue(SnapshotPolicy.preferred(current.copy(generatedUtc = 1_700_000_001), current))
    }

    @Test
    fun `pending edit and command require actually confirmed valid v2 snapshot`() {
        var snapshot = snapshot(v = 2, node = "pc-a", sequence = 8, generated = 1_700_000_000_000)
        val stamp = SnapshotPolicy.stamp(snapshot, "pc-a")
        assertTrue(PendingPolicy.shouldPruneEdit(snapshot, stamp, "android1", 4))
        assertFalse(PendingPolicy.shouldPruneEdit(snapshot, stamp, "android1", 5))
        assertFalse(PendingPolicy.shouldPruneEdit(snapshot, null, "android1", 4))
        assertFalse(PendingPolicy.shouldPruneCommand(snapshot, stamp, "cmd-1"))

        snapshot = snapshot.copy(commands = listOf(MobileSnapshot.Command(g = "cmd-1", kind = "check_all")))
        assertTrue(PendingPolicy.shouldPruneCommand(snapshot, stamp, "cmd-1"))
        assertFalse(PendingPolicy.shouldPruneCommand(snapshot.copy(v = 1), stamp, "cmd-1"))
    }

    private fun snapshot(v: Int, node: String?, sequence: Long?, generated: Long?): MobileSnapshot = MobileSnapshot(
        v = v,
        generated = "2026-10-05 10:40",
        node = node,
        snapshotSeq = sequence,
        generatedUtc = generated,
        relayPeers = mapOf("android1" to 4L),
        cases = emptyList(),
    )
}
