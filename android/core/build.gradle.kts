import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    alias(libs.plugins.kotlin.jvm)
    alias(libs.plugins.kotlin.serialization)
}

java {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
}

kotlin {
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_17)
    }
}

dependencies {
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.bouncycastle)
    implementation("org.jsoup:jsoup:1.24.1") // deterministic bounded HTML parsing; official release
    testImplementation(libs.junit)
}

val sharedFixtures = rootDir.parentFile.resolve("tests/fixtures/mobile_relay").canonicalFile
val legacyFixtures = rootDir.parentFile.resolve("ios/CourtCore/Tests/CourtCoreTests/Fixtures").canonicalFile
val testTls = rootDir.resolve("app/src/androidTest/assets/test_tls").canonicalFile
val signedFixtures = rootDir.parentFile.resolve("tests/fixtures/signed_access").canonicalFile

tasks.withType<Test>().configureEach {
    inputs.dir(sharedFixtures)
    inputs.dir(legacyFixtures)
    inputs.dir(testTls)
    inputs.dir(signedFixtures)
    systemProperty("courtmon.sharedFixtures", sharedFixtures.absolutePath)
    systemProperty("courtmon.legacyFixtures", legacyFixtures.absolutePath)
    systemProperty("courtmon.testTls", testTls.absolutePath)
    systemProperty("courtmon.signedFixtures", signedFixtures.absolutePath)
    testLogging {
        events("passed", "failed", "skipped")
    }
}
