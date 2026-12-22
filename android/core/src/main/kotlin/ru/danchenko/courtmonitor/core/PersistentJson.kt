package ru.danchenko.courtmonitor.core

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

/** Строгий JSON только для локального состояния; повторная сериализация сетевого body не используется. */
internal object PersistentJson {
    val json = Json {
        ignoreUnknownKeys = false
        encodeDefaults = true
        explicitNulls = false
    }

    fun canonical(element: JsonElement): JsonElement = when (element) {
        is JsonObject -> JsonObject(
            element.entries.sortedBy { it.key }.associate { (key, value) -> key to canonical(value) },
        )
        is JsonArray -> JsonArray(element.map(::canonical))
        else -> element
    }

    fun bytes(element: JsonElement): ByteArray =
        json.encodeToString(JsonElement.serializer(), canonical(element)).toByteArray(Charsets.UTF_8)
}
