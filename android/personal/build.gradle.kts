import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
}

// Empty by default. Only an authorized signed build can set the production
// origin; no QR or local preference can override it.
val personalOrigin=providers.gradleProperty("courtPersonalOrigin").orElse("").get()
require(personalOrigin.isEmpty() || personalOrigin.matches(Regex("https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/?")))

android {
    namespace = "ru.danchenko.courtmonitor.personal"
    compileSdk = libs.versions.compileSdk.get().toInt()
    buildToolsVersion = libs.versions.buildTools.get()
    defaultConfig {
        applicationId = "ru.danchenko.courtmonitor.personal"
        minSdk = libs.versions.minSdk.get().toInt()
        targetSdk = libs.versions.targetSdk.get().toInt()
        versionCode = 1
        versionName = "0.1.0-personal"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        buildConfigField("String","PERSONAL_ORIGIN","\"$personalOrigin\"")
    }
    buildFeatures { buildConfig = true }
    compileOptions {
        isCoreLibraryDesugaringEnabled = true
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
kotlin { compilerOptions { jvmTarget.set(JvmTarget.JVM_17) } }
dependencies {
    coreLibraryDesugaring("com.android.tools:desugar_jdk_libs_nio:2.1.5")
    implementation(project(":core"))
    implementation(libs.androidx.core.ktx)
    // On-device QR decoding, Apache-2.0; pinned Maven Central artifact.
    implementation("com.journeyapps:zxing-android-embedded:4.3.0")
    androidTestImplementation(libs.androidx.test.core.ktx)
    androidTestImplementation(libs.androidx.test.ext.junit)
    androidTestImplementation(libs.androidx.test.runner)
}
