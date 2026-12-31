plugins {
    kotlin("jvm") version "2.3.20"
}

kotlin {
    jvmToolchain(17)
    sourceSets.named("main") { kotlin.srcDir("core/src/main/kotlin") }
    sourceSets.named("test") { kotlin.srcDir("core/src/test/kotlin") }
}

dependencies {
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.9.0")
    testImplementation("junit:junit:4.13.2")
}

tasks.test {
    useJUnit()
    systemProperty("courtmon.phoneStatusFixture", rootProject.file("../tests/fixtures/phone_status_display_fixture.json").absolutePath)
    filter { includeTestsMatching("ru.danchenko.courtmonitor.core.IndependentPhoneStatusDisplayTest") }
}
