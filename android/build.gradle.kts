plugins {
    kotlin("jvm") version "2.3.20"
    kotlin("plugin.serialization") version "2.3.20"
}

kotlin {
    jvmToolchain(17)
    sourceSets.named("main") {
        kotlin.srcDirs("core/src/main/kotlin", "test-support/src/main/kotlin")
    }
    sourceSets.named("test") { kotlin.srcDir("core/src/test/kotlin") }
}

dependencies {
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-core:1.9.0")
    testImplementation("junit:junit:4.13.2")
}

tasks.test {
    useJUnit()
    filter { includeTestsMatching("ru.danchenko.courtmonitor.core.CommercialPublicAgendaTest") }
}
