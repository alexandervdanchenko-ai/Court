package ru.danchenko.courtmonitor.core

import java.net.URI
import org.junit.Assert.*
import org.junit.Test

class LocalCaseIdentityDiscoveryTest {
    private val now=1_800_000_000L
    private val url="https://mos-gorsud.ru/mgs/services/cases/appeal-civil/details/00000000-0000-4000-8000-000000000001"
    private val canonical=url.replace("https://","https://www.")
    private fun candidate(number:String="33-999999/2099",at:Long=now):PublicCaseIdentity{
        val html="""<html><body><ul class="breadcrumb"><li>Синтетический городской суд</li></ul>
          <div class="card-sud"><div class="row"><div class="left">Номер дела</div><div class="right">$number</div></div>
          <div class="row"><div class="left">Уникальный идентификатор дела</div><div class="right">77RS9999-01-2099-999999-01</div></div></div></body></html>"""
        return (PublicCourtMonitor.discoverIdentity(url,PublicCourtTransport{u->
            assertEquals(URI(canonical),u);PublicCourtResponse(200,u,"text/html",html.toByteArray())
        },at) as PublicCaseIdentityDiscovery.Candidate).identity
    }
    @Test fun urlOnlyThenExplicitConfirmedIdentityKeepsStableCaseAndProvenance(){
        val original=LocalCaseRegistry.create().addManual(LocalCaseFields(publicUrl=url),"SYN_TITLE","SYN_NOTE",now)
        val old=original.active().single();assertNull(original.monitorCandidate(old.id))
        val found=candidate()
        assertThrows(IllegalArgumentException::class.java){original.confirmDiscoveredIdentity(old.id,old.revision,found,false,now)}
        assertEquals("",original.active().single().fields!!.number)
        val filled=original.confirmDiscoveredIdentity(old.id,old.revision,found,true,now+1)
        val updated=filled.active().single()
        assertEquals(old.id,updated.id);assertEquals(old.title,updated.title);assertEquals(old.notes,updated.notes)
        assertEquals(canonical,updated.fields!!.publicUrl);assertEquals(found.number,updated.fields!!.number)
        assertEquals(found.court,updated.fields!!.court);assertEquals(found.instance,updated.fields!!.instance)
        assertEquals(found.uid,updated.fields!!.uid);assertEquals(now,updated.publicIdentityCheckedAt)
        assertTrue(PublicCourtMonitor.support(filled.monitorCandidate(old.id)!!))
        assertThrows(IllegalArgumentException::class.java){filled.confirmDiscoveredIdentity(old.id,old.revision,found,true,now+2)}
        val manuallyEdited=filled.editManualFields(old.id,updated.revision,updated.fields!!.copy(number="33-8888/2099"),true,now+2)
        assertNull(manuallyEdited.active().single().publicIdentityCheckedAt)
    }
    @Test fun staleConflictArchiveAndWrongUrlNeverOverrideExistingFields(){
        val original=LocalCaseRegistry.create().addManual(LocalCaseFields(number="33-123/2099",publicUrl=url),now=now)
        val old=original.active().single();val found=candidate()
        assertThrows(IllegalArgumentException::class.java){original.confirmDiscoveredIdentity(old.id,old.revision,found,true,now+1)}
        assertEquals("33-123/2099",original.active().single().fields!!.number)
        val blank=LocalCaseRegistry.create().addManual(LocalCaseFields(publicUrl=url),now=now)
        val row=blank.active().single()
        assertThrows(IllegalArgumentException::class.java){blank.confirmDiscoveredIdentity(row.id,row.revision,found,true,now+601)}
        val archived=blank.archive(row.id,row.revision,true,now+1)
        assertThrows(IllegalArgumentException::class.java){archived.confirmDiscoveredIdentity(row.id,archived.archived().single().revision,found,true,now+2)}
        val changed=blank.editManualFields(row.id,row.revision,LocalCaseFields(publicUrl=url.replace("000000000001","000000000002")),true,now+1)
        assertThrows(IllegalArgumentException::class.java){changed.confirmDiscoveredIdentity(row.id,changed.active().single().revision,found,true,now+2)}
        val filled=blank.confirmDiscoveredIdentity(row.id,row.revision,found,true,now+1)
        val deleted=filled.delete(row.id,filled.active().single().revision,true,now+2)
        assertNull(deleted.entries.single().publicIdentityCheckedAt)
        assertNull(deleted.entries.single().fields)
    }
}
