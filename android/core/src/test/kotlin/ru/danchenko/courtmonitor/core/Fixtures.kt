package ru.danchenko.courtmonitor.core

import java.io.File
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject

internal object Fixtures {
    private val json = Json { ignoreUnknownKeys = true }

    fun shared(name: String): File = File(
        requireNotNull(System.getProperty("courtmon.sharedFixtures")) { "shared fixture path is not configured" },
        name,
    )

    fun legacy(name: String): File = File(
        requireNotNull(System.getProperty("courtmon.legacyFixtures")) { "legacy fixture path is not configured" },
        name,
    )

    fun signed(name: String): File = File(
        requireNotNull(System.getProperty("courtmon.signedFixtures")) { "signed fixture path is not configured" },
        name,
    )

    fun manifest(): JsonObject = json.parseToJsonElement(shared("manifest.json").readText()).jsonObject
}
