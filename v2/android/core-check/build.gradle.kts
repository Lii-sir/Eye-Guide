import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    kotlin("jvm") version "2.0.21"
    kotlin("plugin.serialization") version "2.0.21"
}

// 与App共享同一份业务/协议/网络源码；不是Android SDK或APK构建的替代品。
kotlin.compilerOptions { jvmTarget.set(JvmTarget.JVM_17) }
java { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
sourceSets {
    main {
        kotlin.srcDir("../app/src/main/java")
        kotlin.include("com/eyeguide/android/protocol/**", "com/eyeguide/android/network/EyeGuideApiClient.kt",
            "com/eyeguide/android/network/NavigationApi.kt", "com/eyeguide/android/location/LocationPort.kt",
            "com/eyeguide/android/navigation/NavigationController.kt", "com/eyeguide/android/speech/AssistSpeaker.kt",
            "com/eyeguide/android/speech/SpeechArbiter.kt")
        kotlin.include("com/eyeguide/android/auth/OidcSession.kt")
    }
    test {
        kotlin.srcDir("../app/src/test/java")
        kotlin.include("com/eyeguide/android/navigation/**", "com/eyeguide/android/speech/SpeechArbiterTest.kt")
        kotlin.include("com/eyeguide/android/auth/**")
    }
}
dependencies {
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.7.3")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-core:1.9.0")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.9.0")
}
tasks.test { useJUnit(); testLogging { events("passed", "failed", "skipped") } }
