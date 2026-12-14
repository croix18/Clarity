plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "org.clarity.app"
    compileSdk = 35

    defaultConfig {
        applicationId = "org.clarity.app"
        minSdk = 30
        targetSdk = 35
        // Each GitHub build gets a higher number, so a new APK installs over the old one.
        versionCode = System.getenv("GITHUB_RUN_NUMBER")?.toIntOrNull() ?: 1
        versionName = "1.1.0"
    }

    // A key for installing from GitHub, not the Play Store. It lives in the repo so every build is signed
    // the same way and each new APK can replace the one already on the phone.
    signingConfigs {
        create("sideload") {
            storeFile = file("clarity-sideload.jks")
            storePassword = "clarity-sideload"
            keyAlias = "clarity"
            keyPassword = "clarity-sideload"
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName("sideload")
        }
        debug {
            signingConfig = signingConfigs.getByName("sideload")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }

    sourceSets["main"].assets.srcDir(layout.buildDirectory.dir("generated/web"))
}

// The Clean screen is the phone web app, copied in at build time so both stay the same.
val copyWeb by tasks.registering(Sync::class) {
    from("../../phone") {
        exclude("test/**", "node_modules/**", "package.json", "package-lock.json", "README.md", "sw.js")
    }
    from("../web")
    into(layout.buildDirectory.dir("generated/web/web"))
}
tasks.named("preBuild") { dependsOn(copyWeb) }

dependencies {
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")   // the real org.json, for tests on the computer
}
