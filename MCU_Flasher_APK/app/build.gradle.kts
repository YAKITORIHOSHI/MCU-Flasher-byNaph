plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.google.services)
    alias(libs.plugins.kotlin.compose)
}

android {
    namespace = "com.platformio.mcuflasher"
    compileSdk {
        version = release(37) {
            minorApiLevel = 2
        }
    }
    buildToolsVersion = "37.0.0"
    ndkVersion = "30.0.16248370"

    defaultConfig {
        applicationId = "com.platformio.mcuflasher"
        minSdk = 24
        targetSdk = 37
        versionCode = 2
        versionName = "1.1"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        ndk {
            abiFilters.add("arm64-v8a")
        }
    }

    externalNativeBuild {
        cmake {
            path = file("src/main/cpp/CMakeLists.txt")
            version = "4.1.2"
        }
    }
    // src/main/java, src/test/java and assets/assistant/skills are frozen copies that nothing compiles or reads:
    // desktop updaters from before 2026-12-23 stop updating on Windows when a file with a path this long changes or goes.
    sourceSets {
        for (name in listOf("main", "test")) getByName(name) {
            for (sources in listOf(java, kotlin)) sources.directories.apply { clear(); add("src/$name/kotlin") }
        }
    }
    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            signingConfig = signingConfigs.getByName("debug")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures {
        compose = true
    }
    packaging {
        jniLibs {
            // The compiler runs from the installed native library folder, the only place Android lets an app execute.
            useLegacyPackaging = true
            keepDebugSymbols += "**/libxt_*.so"
            // The Python prefix in jniLibs is a development staging tree.
            excludes += "**/arm64-v8a/prefix/**"
        }
    }
    androidResources {
        noCompress += "zip"
    }
}

androidComponents {
    onVariants { variant ->
        // Select the Java 17 adapter so javac skips Prism4j's Java 8 service entry.
        variant.javaCompilation?.annotationProcessor?.classNames?.add(
            "com.platformio.mcuflasher.processor.Java17PrismBundler",
        )
    }
}

// The Arduino compiler toolchains and glibc for arm64 are prepared before packaging.
val prepareToolchain = tasks.register<Exec>("prepareToolchain") {
    workingDir = rootDir
    commandLine("python3", "tools/prepare_toolchain.py")
}
// MicroPython's syntax checker is built from source with the NDK.
val prepareMpyCross = tasks.register<Exec>("prepareMpyCross") {
    val ndk = androidComponents.sdkComponents.ndkDirectory
    workingDir = rootDir
    commandLine("python3", "tools/prepare_mpy_cross.py")
    argumentProviders.add(CommandLineArgumentProvider { listOf(ndk.get().asFile.path) })
}
tasks.named("preBuild") { dependsOn(prepareToolchain, prepareMpyCross) }

dependencies {
    implementation(platform(libs.androidx.compose.bom))
    implementation(platform(libs.firebase.bom))
    implementation(libs.firebase.auth)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.ui.graphics)
    implementation(libs.androidx.compose.ui.tooling.preview)
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.ktx)
    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.gson)
    implementation(libs.sora.editor)
    implementation(libs.usb.serial)
    // Chat replies: headers, lists, tables and code blocks (GitHub-flavoured Markdown).
    implementation(libs.markdown.renderer.m3)
    implementation(libs.prism4j) {
        exclude(group = "org.jetbrains", module = "annotations-java5")
    }
    annotationProcessor(project(":prism"))
    testImplementation(libs.junit)
    androidTestImplementation(platform(libs.androidx.compose.bom))
    androidTestImplementation(libs.androidx.compose.ui.test.junit4)
    androidTestImplementation(libs.androidx.espresso.core)
    androidTestImplementation(libs.androidx.junit)
    debugImplementation(libs.androidx.compose.ui.test.manifest)
    debugImplementation(libs.androidx.compose.ui.tooling)
}
