package ru.danchenko.courtmonitor.core

import java.time.LocalDate
import org.junit.Assert.*
import org.junit.Test

class PersonalCalendarTest {
    private class Disk:PersonalReaderStorage {
        var data:ByteArray?=null
        var fail=false
        override fun read()=data?.copyOf()
        override fun write(blob:ByteArray){if(fail)error("full");data=blob.copyOf()}
        override fun delete(){data=null}
    }
    private val key=SyncKey(ByteArray(32){it.toByte()})
    private val cipher=object:PairingCipher {
        override fun seal(plaintext:ByteArray)=key.seal(plaintext)
        override fun open(blob:ByteArray)=key.open(blob)
    }
    private fun store(disk:Disk)=EncryptedPersonalCalendarStore(disk,cipher){100L}
    private fun day(s:String)=LocalDate.parse(s)
    @Test fun encryptedCrudConflictRestartAndErase(){
        val disk=Disk();val a=store(disk)
        assertTrue(a.load().records.isEmpty());assertNull(disk.data)
        val r=a.create(PersonalCalendarDraft("task","Private marker","Secret note",due="2027-01-03",reminders=listOf(30,5,30)))
        assertFalse(String(disk.data!!,Charsets.UTF_8).contains("Secret note"))
        val restarted=store(disk)
        assertEquals(r,restarted.load().records.single())
        val original=requireNotNull(r.draft)
        assertEquals(listOf(5,30),original.reminders)
        val changed=restarted.update(r.id,1,original.copy(status="completed"))
        assertEquals(2L,changed.version)
        assertThrows(PersonalCalendarConflict::class.java){a.update(r.id,1,original)}
        assertThrows(PersonalCalendarConflict::class.java){a.delete(r.id,1)}
        a.delete(r.id,2)
        assertTrue(restarted.load().records.single().deleted)
        assertNull(restarted.load().records.single().draft)
        assertThrows(PersonalCalendarConflict::class.java){a.update(r.id,3,original)}
        restarted.erase();assertNull(disk.data);assertTrue(a.load().records.isEmpty())
    }

    @Test fun validDatesTimezoneAndDraftTypes(){
        val a=PersonalCalendarDraft("meeting","Судебная подготовка",start="2027-01-03T23:00:00+03:00",
            end="2027-01-04T00:00:00+03:00",tzid="Europe/Moscow")
        assertEquals(day("2027-01-03") to day("2027-01-03"),a.validated().bounds(java.time.ZoneId.of("Europe/Moscow")))
        for(d in listOf(a.copy(day="2027-01-03"),a.copy(end=a.start),a.copy(tzid="UTC"),
            a.copy(start="2027-03-28T02:30:00+01:00",end="2027-03-28T04:30:00+02:00",tzid="Europe/Berlin"),
            PersonalCalendarDraft("meeting","no date"),PersonalCalendarDraft("note","bad",due="2027-01-03"),
            PersonalCalendarDraft("task","bad",day="2027-02-29"),PersonalCalendarDraft("task","bad",reminders=listOf(5)),
            PersonalCalendarDraft("hearing","not editable",day="2027-01-03"))){
            assertThrows(RuntimeException::class.java){d.validated()}
        }
        assertNotNull(PersonalCalendarDraft("meeting","Valid all-day",day="2027-01-03",dayEnd="2027-01-05").validated())
    }

    @Test fun periodOverdueUndatedAndSeparateDueMarker(){
        val a=store(Disk())
        val historic=a.create(PersonalCalendarDraft("note","Old note",day="2026-01-01"))
        val task=a.create(PersonalCalendarDraft("task","Draft",day="2027-01-01",due="2027-01-03"))
        val overdue=a.create(PersonalCalendarDraft("task","Overdue",due="2026-12-29"))
        val undated=a.create(PersonalCalendarDraft("note","Undated"))
        val v=a.load().project(day("2027-01-01"),day("2027-01-07"),day("2027-01-02"))
        assertEquals(listOf("personal:"+task.id,"personal:"+task.id+":due"),v.scheduled.map{it.id})
        assertEquals(overdue.id,v.overdue.single().record.id)
        assertEquals(undated.id,v.undated.single().record.id)
        assertEquals(historic.id,a.load().project(day("2026-01-01"),day("2026-01-01"),day("2027-01-02")).scheduled.single().record.id)
    }

    @Test fun allDayAndDueMarkersBeforeChronologicalTimedItems(){
        val a=store(Disk())
        val late=a.create(PersonalCalendarDraft("meeting","AAA late",start="2027-01-03T14:00:00+03:00",
            end="2027-01-03T15:00:00+03:00",tzid="Europe/Moscow"))
        val early=a.create(PersonalCalendarDraft("task","ZZZ early",start="2027-01-03T08:00:00+03:00",
            end="2027-01-03T09:00:00+03:00",tzid="Europe/Moscow",due="2027-01-04"))
        val all=a.create(PersonalCalendarDraft("meeting","All day",day="2027-01-03"))
        val v=a.load().project(day("2027-01-03"),day("2027-01-04"),day("2027-01-03"))
        assertEquals(listOf("personal:"+all.id,"personal:"+early.id,"personal:"+late.id,"personal:"+early.id+":due"),v.scheduled.map{it.id})
        assertNull(v.scheduled[0].start);assertNotNull(v.scheduled[1].start);assertNull(v.scheduled[3].start)
        assertTrue(v.scheduled[1].start!!<v.scheduled[2].start!!)
    }
    @Test fun failedWriteAndTamperingNeverSilentReset(){
        val disk=Disk();val a=store(disk)
        val r=a.create(PersonalCalendarDraft("note","Original"))
        disk.fail=true
        assertThrows(PersonalCalendarStoreException::class.java){a.update(r.id,1,r.draft!!.copy(title="Changed"))}
        assertEquals(r,a.load().records.single())
        disk.fail=false;disk.data!![30]=(disk.data!![30].toInt() xor 1).toByte()
        assertThrows(PersonalCalendarStoreException::class.java){a.load()}
        assertThrows(PersonalCalendarStoreException::class.java){a.create(PersonalCalendarDraft("note","Do not overwrite"))}
    }
}
