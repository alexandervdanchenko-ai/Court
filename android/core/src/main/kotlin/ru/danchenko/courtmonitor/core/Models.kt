package ru.danchenko.courtmonitor.core

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

internal val MobileJson = Json {
    ignoreUnknownKeys = true
    encodeDefaults = true
    explicitNulls = true
}

@Serializable
data class MobileSnapshot(
    val v: Int,
    val generated: String,
    @SerialName("app_version") val appVersion: String? = null,
    val node: String? = null,
    @SerialName("node_name") val nodeName: String? = null,
    val categories: List<String>? = null,
    val states: List<String>? = null,
    val groups: List<Group>? = null,
    val cases: List<CaseRecord>,
    val changes: List<Change>? = null,
    val gas: List<Appeal>? = null,
    @SerialName("mos_lk") val mosLk: List<LkItem>? = null,
    val commands: List<Command>? = null,
    val peers: Map<String, Long>? = null,
    @SerialName("relay_peers") val relayPeers: Map<String, Long>? = null,
    @SerialName("snapshot_seq") val snapshotSeq: Long? = null,
    @SerialName("generated_utc") val generatedUtc: Long? = null,
) {
    @Serializable
    data class Group(val g: String? = null, val name: String)

    @Serializable
    data class CaseRecord(
        val g: String? = null,
        @SerialName("id") val rid: Int? = null,
        val number: String? = null,
        val uid: String? = null,
        val url: String? = null,
        val client: String? = null,
        val status: String? = null,
        val state: String? = null,
        val instance: String? = null,
        val category: String? = null,
        val judge: String? = null,
        val parties: String? = null,
        val opponent: String? = null,
        @SerialName("next_hearing") val nextHearing: String? = null,
        val result: String? = null,
        val notes: String? = null,
        val monitored: Int? = null,
        @SerialName("last_checked") val lastChecked: String? = null,
        @SerialName("check_status") val checkStatus: String? = null,
        @SerialName("check_error") val checkError: String? = null,
        @SerialName("entry_date") val entryDate: String? = null,
        @SerialName("decision_date") val decisionDate: String? = null,
        @SerialName("fi_number") val fiNumber: String? = null,
        @SerialName("fi_court") val fiCourt: String? = null,
        val court: String? = null,
        val groups: List<String>? = null,
        val writ: Writ? = null,
        val brief: String? = null,
        val events: List<Event>? = null,
        @SerialName("events_total") val eventsTotal: Int? = null,
        val acts: List<Act>? = null,
        val deadlines: List<Deadline>? = null,
        val plan: List<PlanItem>? = null,
        val writs: List<WritRecord>? = null,
        val contacts: Contacts? = null,
    ) {
        val stableId: String get() = g ?: (rid ?: 0).toString()
        val shortNumber: String get() = (number ?: uid ?: "без номера").substringBefore('~').trim()
        val isArchive: Boolean get() = state == "Архив"
    }

    @Serializable
    data class Contacts(
        val court: String? = null,
        val site: String? = null,
        val address: String? = null,
        val phones: List<String>? = null,
        val email: String? = null,
        val staff: List<Person>? = null,
        val updated: String? = null,
    )

    @Serializable
    data class Person(
        val name: String? = null,
        val position: String? = null,
        val phone: String? = null,
        val room: String? = null,
        val note: String? = null,
    )

    @Serializable
    data class Writ(
        val state: String? = null,
        val title: String? = null,
        val detail: String? = null,
        val force: String? = null,
        val template: String? = null,
        val immediate: Boolean? = null,
    )

    @Serializable
    data class Event(
        val date: String? = null,
        val time: String? = null,
        val name: String? = null,
        val result: String? = null,
        val place: String? = null,
    )

    @Serializable
    data class Act(val name: String? = null, val url: String? = null)

    @Serializable
    data class Deadline(
        val g: String? = null,
        val title: String? = null,
        val due: String? = null,
        val base: String? = null,
        val basis: String? = null,
        val done: Boolean? = null,
        val note: String? = null,
    )

    @Serializable
    data class PlanItem(
        val g: String? = null,
        val kind: String? = null,
        val text: String? = null,
        val due: String? = null,
        val hearing: String? = null,
        val done: Boolean? = null,
        val source: String? = null,
    )

    @Serializable
    data class WritRecord(
        val g: String? = null,
        val kind: String? = null,
        val source: String? = null,
        val requested: String? = null,
        val way: String? = null,
        val ref: String? = null,
        val issued: String? = null,
        val number: String? = null,
        val recipient: String? = null,
        val sent: String? = null,
        val received: String? = null,
        val note: String? = null,
    )

    @Serializable
    data class Change(
        @SerialName("case") val caseRef: String? = null,
        val at: String? = null,
        val kind: String? = null,
        val text: String? = null,
    )

    @Serializable
    data class Appeal(
        val number: String? = null,
        val date: String? = null,
        val court: String? = null,
        @SerialName("case_number") val caseNumber: String? = null,
        val kind: String? = null,
        val status: String? = null,
        @SerialName("case") val caseRef: String? = null,
    )

    @Serializable
    data class LkItem(
        val kind: String? = null,
        val number: String? = null,
        val filed: String? = null,
        val court: String? = null,
        val status: String? = null,
        @SerialName("case") val caseRef: String? = null,
    )

    @Serializable
    data class Command(
        val g: String? = null,
        val kind: String? = null,
        val args: String? = null,
        val status: String? = null,
        val result: String? = null,
        val created: String? = null,
        val done: String? = null,
    )
}
