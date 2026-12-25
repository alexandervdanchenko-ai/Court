import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
}

// Empty by default. Only an authorized signed build can set the production
// origin; no QR or local preference can override it.
val personalOrigin=providers.gradleProperty("courtPersonalOrigin").orElse("").get()
require(personalOrigin.isEmpty() || personalOrigin.matches(Regex("https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/?")))

// Monotonic candidate metadata is shared with the independent APK verifier.
// This does not select a signing key; disposable debug builds remain isolated.
val versionRows=file("update-contract.properties").readLines().map{it.trim()}
    .filter{it.isNotEmpty()&&!it.startsWith("#")}.map{line->
        val parts=line.split("=",limit=2)
        require(parts.size==2 && parts[0].isNotBlank() && parts[1].isNotBlank()){"Invalid Android update metadata"}
        parts[0] to parts[1]
    }
require(versionRows.map{it.first}.distinct().size==versionRows.size){"Duplicate Android update metadata"}
val updateContract=versionRows.toMap()
require(updateContract.keys==setOf("applicationId","lastDelivered.versionCode","lastDelivered.versionName",
    "lastDelivered.sha256","lastDelivered.signerSha256","candidate.versionCode","candidate.versionName"))
require(updateContract.getValue("applicationId")=="ru.danchenko.courtmonitor.personal")
val lastDeliveredVersionCode=updateContract.getValue("lastDelivered.versionCode").toInt()
val candidateVersionCode=updateContract.getValue("candidate.versionCode").toInt()
val candidateVersionName=updateContract.getValue("candidate.versionName")
require(lastDeliveredVersionCode>=1 && candidateVersionCode>lastDeliveredVersionCode && candidateVersionCode<=2_100_000_000){
    "Android candidate versionCode must exceed the last delivered versionCode"
}
val versionNameFormat=Regex("[0-9]+[.][0-9]+[.][0-9]+-personal")
require(candidateVersionName.matches(versionNameFormat) && updateContract.getValue("lastDelivered.versionName").matches(versionNameFormat)
    && candidateVersionName!=updateContract.getValue("lastDelivered.versionName"))
require(listOf("lastDelivered.sha256","lastDelivered.signerSha256").all{updateContract.getValue(it).matches(Regex("[0-9a-f]{64}"))})

android {
    namespace = "ru.danchenko.courtmonitor.personal"
    compileSdk = libs.versions.compileSdk.get().toInt()
    buildToolsVersion = libs.versions.buildTools.get()
    defaultConfig {
        applicationId = "ru.danchenko.courtmonitor.personal"
        minSdk = libs.versions.minSdk.get().toInt()
        targetSdk = libs.versions.targetSdk.get().toInt()
        versionCode = candidateVersionCode
        versionName = candidateVersionName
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
    // Test APK only: exact public interoperability fixture acceptance.
    androidTestImplementation(libs.kotlinx.serialization.json)
    androidTestImplementation(libs.bouncycastle)
}
