import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("org.jetbrains.kotlin.plugin.serialization")
}

android {
    namespace = "com.eyeguide.android"
    compileSdk = 35
    buildToolsVersion = "34.0.0"

    defaultConfig {
        applicationId = "com.eyeguide.android"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "0.2.0"
        manifestPlaceholders["appAuthRedirectScheme"] = "com.eyeguide.android"

        // 默认只服从服务端原有尺寸边界；低延迟试验需显式传 -PeyeguideCaptureMaxEdge=960。
        val captureMaxEdge = providers.gradleProperty("eyeguideCaptureMaxEdge").orElse("1920").get().toInt()
        require(captureMaxEdge in 320..1920) { "eyeguideCaptureMaxEdge 必须在 320—1920 之间" }
        buildConfigField("int", "CAPTURE_MAX_EDGE", captureMaxEdge.toString())

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    buildTypes {
        debug {
            manifestPlaceholders["eyeguideDebugNetworkSecurityConfig"] = "@xml/debug_network_security_config"
        }
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
}

/** 显式本机联调才生成公开CA资源；与系统证书安装、release变体完全分开。 */
abstract class PrepareCandidateDebugCa : DefaultTask() {
    @get:InputFile @get:PathSensitive(PathSensitivity.NONE)
    abstract val apiCa: RegularFileProperty
    @get:InputFile @get:PathSensitive(PathSensitivity.NONE)
    abstract val idpCa: RegularFileProperty
    @get:OutputDirectory
    abstract val outputDirectory: DirectoryProperty

    @TaskAction fun prepare() {
        val output = outputDirectory.get().asFile
        val raw = output.resolve("raw").apply { mkdirs() }
        listOf("api" to apiCa, "idp" to idpCa).forEach { (name, input) ->
            val certificate = input.get().asFile.inputStream().use {
                CertificateFactory.getInstance("X.509").generateCertificate(it) as X509Certificate
            }
            certificate.checkValidity()
            require(certificate.basicConstraints >= 0) { "Expected a valid candidate CA" }
            // 重新序列化为DER，只能写出公开证书，绝不复制合并文件中的私钥或其他内容。
            raw.resolve("eyeguide_local_${name}_ca.der").writeBytes(certificate.encoded)
        }
        output.resolve("xml").apply { mkdirs() }.resolve("debug_candidate_network_security_config.xml").writeText("""
            <network-security-config>
                <base-config cleartextTrafficPermitted="false" />
                <domain-config>
                    <domain includeSubdomains="false">localhost</domain>
                    <trust-anchors>
                        <certificates src="system" />
                        <certificates src="@raw/eyeguide_local_api_ca" />
                        <certificates src="@raw/eyeguide_local_idp_ca" />
                    </trust-anchors>
                </domain-config>
            </network-security-config>
        """.trimIndent())
    }
}

providers.gradleProperty("eyeguideDebugCandidate").orNull?.let { value ->
    require(value.isNotBlank()) { "eyeguideDebugCandidate requires a project-local candidate directory" }
    val candidate = rootProject.file(value).canonicalFile
    val allowed = rootProject.projectDir.parentFile.resolve(".local/candidates").canonicalFile
    require(candidate.toPath().startsWith(allowed.toPath()) && candidate.resolve("candidate.json").isFile) {
        "eyeguideDebugCandidate must name an existing project-local candidate"
    }
    val prepare = tasks.register<PrepareCandidateDebugCa>("prepareCandidateDebugCa") {
        apiCa.set(candidate.resolve("api/ca.crt"))
        idpCa.set(candidate.resolve("idp/ca.crt"))
        outputDirectory.set(layout.buildDirectory.dir("generated/candidateDebugCa"))
    }
    android.buildTypes.getByName("debug").manifestPlaceholders["eyeguideDebugNetworkSecurityConfig"] =
        "@xml/debug_candidate_network_security_config"
    androidComponents.onVariants(androidComponents.selector().withBuildType("debug")) { variant ->
        variant.sources.res?.addGeneratedSourceDirectory(prepare, PrepareCandidateDebugCa::outputDirectory)
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.10.01")
    implementation(composeBom)
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui-tooling-preview")

    // CameraX 前台采集
    val cameraXVersion = "1.4.0"
    implementation("androidx.camera:camera-core:$cameraXVersion")
    implementation("androidx.camera:camera-camera2:$cameraXVersion")
    implementation("androidx.camera:camera-lifecycle:$cameraXVersion")
    implementation("androidx.camera:camera-view:$cameraXVersion")

    // 网络与 2.0 JSON 契约序列化
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.7.3")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    // 标准原生OIDC；固定版本，浏览器授权与PKCE/nonce交给成熟组件。
    implementation("net.openid:appauth:0.11.1")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.9.0")
}
