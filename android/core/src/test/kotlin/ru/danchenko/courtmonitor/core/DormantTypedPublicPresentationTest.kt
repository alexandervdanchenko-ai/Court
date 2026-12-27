package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test

class DormantTypedPublicPresentationTest {
    private val now = 1_800_000_000L
    private val reference = "a".repeat(64)
    private val url = "https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000001"
    private val data = PersonalCaseDetails("preliminary", "2028-02-29", "00:00", "Учебный зал",
        listOf("Учебный истец"), listOf("Учебный ответчик"), false, 2, 1)
    private val row = PersonalReaderCase("ТЕСТ-1", "Учебный суд", "Учебная инстанция",
        "legacy text must not be used", reference, url, null, data)
    private fun result(cases: List<PersonalReaderCase> = listOf(row),
                       localOnly: Boolean = true, generated: Long = now - 1,
                       expiry: Long = now + 30) =
        PersonalReaderResult(PersonalReaderAccess(now - 1, now + 3600, expiry),
            PersonalReaderCursor(1, "00000000-0000-0000-0000-000000000001", "0".repeat(64), generated),
            PersonalReaderSnapshot(generated, cases), localOnly = localOnly)

    @Test fun typedFieldsAreExplicitAndRolesRemainIncomplete() {
        val fields = DormantTypedPublicPresentation.project(result(), reference, now)!!
        assertEquals("Предварительное заседание", fields.single { it.label == "Вид заседания" }.value)
        assertEquals("29.02.2028", fields.single { it.label == "Дата" }.value)
        assertEquals("00:00", fields.single { it.label == "Время" }.value)
        assertEquals("Учебный зал", fields.single { it.label == "Зал / кабинет" }.value)
        assertTrue(fields.any { it.label == "Истцы (2)" })
        assertTrue(fields.any { it.value == "Учебный ответчик" })
        assertTrue(fields.any { it.label == "Участники" && it.value.contains("неполные") })
        assertEquals(url, fields.single { it.label == "Официальная карточка" }.value)
        assertFalse(fields.any { it.value.contains("legacy text") })
    }

    @Test fun noCloudNoStaleNoExpiredNoOfflineExtension() {
        assertNull(DormantTypedPublicPresentation.project(result(localOnly = false), reference, now))
        assertNull(DormantTypedPublicPresentation.project(result(generated = now - 3601), reference, now))
        assertNull(DormantTypedPublicPresentation.project(result(generated = now + 301), reference, now))
        assertNull(DormantTypedPublicPresentation.project(result(expiry = now), reference, now))
        assertNull(DormantTypedPublicPresentation.project(result(expiry = now + 600), reference, now))
        assertNull(DormantTypedPublicPresentation.project(result().copy(cursor = null), reference, now))
    }

    @Test fun exactIdentityOnlyAndNoUntrustedExtendedFacts() {
        val different = "b".repeat(64)
        assertNull(DormantTypedPublicPresentation.project(result(listOf(row.copy(caseRef = different))), reference, now))
        assertNull(DormantTypedPublicPresentation.project(result(listOf(row, row)), reference, now))
        assertNull(DormantTypedPublicPresentation.project(result(listOf(row.copy(details = null))), reference, now))
        assertNull(DormantTypedPublicPresentation.project(result(listOf(row.copy(publicUrl = "https://example.invalid"))), reference, now))
        assertNull(DormantTypedPublicPresentation.project(result(listOf(row.copy(details = data.copy(hearingType = "unrecognized")))), reference, now))
        val unknown = row.copy(details = data.copy(hearingDate = null, hearingTime = null, room = "",
            hearingType = "unknown", plaintiffs = emptyList(), defendants = emptyList(), plaintiffTotal = null, defendantTotal = null))
        val fields = DormantTypedPublicPresentation.project(result(listOf(unknown)), reference, now)!!
        assertEquals("Не указано", fields.single { it.label == "Дата" }.value)
        assertEquals("Не указано", fields.single { it.label == "Время" }.value)
        assertFalse(fields.any { it.value.contains("legacy text") })
    }
}
