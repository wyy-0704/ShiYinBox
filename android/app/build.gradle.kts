import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

android {
    namespace = "com.shiyinbox.app"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.shiyinbox.app"
        minSdk = 26
        targetSdk = 35
        ndk {
            // FFmpegKit ships these two ABIs. Every install must include its native encoder.
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
        versionCode = providers.environmentVariable("GITHUB_RUN_NUMBER").orNull?.toInt() ?: 1
        versionName = providers.environmentVariable("GITHUB_REF").orNull
            ?.takeIf { it.startsWith("refs/tags/v") }
            ?.removePrefix("refs/tags/v")
            ?.ifBlank { null } ?: "1.0"
    }

    val releaseKey = providers.environmentVariable("APK_KEYSTORE_PATH").orNull
    signingConfigs {
        if (!releaseKey.isNullOrBlank()) {
            create("release") {
                storeFile = file(releaseKey)
                storePassword = providers.environmentVariable("APK_STORE_PASSWORD").get()
                keyAlias = providers.environmentVariable("APK_KEY_ALIAS").get()
                keyPassword = providers.environmentVariable("APK_KEY_PASSWORD").get()
            }
        }
    }

    buildTypes {
        release {
            signingConfig = signingConfigs.findByName("release")
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }
    buildFeatures {
        compose = true
    }
    compileOptions {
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
    implementation(platform("androidx.compose:compose-bom:2025.02.00"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-viewmodel-ktx:2.8.7")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("io.coil-kt:coil-compose:2.7.0")
    implementation("androidx.media3:media3-exoplayer:1.5.1")
    implementation("androidx.media3:media3-datasource-okhttp:1.5.1")
    implementation("androidx.datastore:datastore-preferences:1.1.2")
    implementation("androidx.documentfile:documentfile:1.0.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    implementation("dev.ffmpegkit-maintained:ffmpeg-kit-audio:8.1.9")

    testImplementation("junit:junit:4.13.2")
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
    testImplementation("org.json:json:20240303")
}
