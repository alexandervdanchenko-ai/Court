import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
}

android {
    namespace = "ru.danchenko.courtmonitor"
    compileSdk = libs.versions.compileSdk.get().toInt()
    buildToolsVersion = libs.versions.buildTools.get()

    defaultConfig {
        applicationId = "ru.danchenko.courtmonitor"
        minSdk = libs.versions.minSdk.get().toInt()
        targetSdk = libs.versions.targetSdk.get().toInt()
        versionCode = 1
        versionName = "0.1.0-core"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        // Deliberately disabled and empty, including debug. A reviewed signed
        // build must explicitly define the commercial HTTPS origin and enable
        // the experiment; no runtime, QR, preferences or Gradle property override.
        buildConfigField("boolean", "COMMERCIAL_READER_EXPERIMENTAL", "false")
        buildConfigField("String", "COMMERCIAL_READER_ORIGIN", "\"\"")
    }

    buildFeatures { buildConfig = true }
    sourceSets {
        getByName("androidTest").assets.srcDir(rootDir.parentFile.resolve("tests/fixtures/signed_access"))
    }

    compileOptions {
        isCoreLibraryDesugaringEnabled = true
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

kotlin {
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_17)
    }
}

dependencies {
    coreLibraryDesugaring("com.android.tools:desugar_jdk_libs_nio:2.1.5")
    implementation(project(":core"))
    implementation(libs.androidx.core.ktx)
    androidTestImplementation(libs.androidx.test.core.ktx)
    androidTestImplementation(libs.androidx.test.ext.junit)
    androidTestImplementation(libs.androidx.test.runner)
    androidTestImplementation(libs.kotlinx.serialization.json)
}
