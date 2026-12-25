plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

android {
    namespace = "com.ncmp.mobile"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.ncmp.mobile"
        minSdk = 24
        targetSdk = 34
        versionCode = 20
        versionName = "1.2.9"
    }

    // 签名配置必须在 buildTypes 之前：release 构建要引用它。
    signingConfigs {
        create("release") {
            // 密钥库文件入库，密码从环境变量读（本地）或 GitHub Secrets（CI）。
            // 没配密码时留空，Gradle 会回落到 debug 签名，本地调试仍能出包。
            val storePath = rootProject.file("ncmp-release.jks")
            val storePassword = System.getenv("NCMP_KEYSTORE_PASSWORD").orEmpty()
            if (storePath.exists() && storePassword.isNotEmpty()) {
                storeFile = storePath
                this.storePassword = storePassword
                keyAlias = System.getenv("NCMP_KEY_ALIAS").orEmpty().ifEmpty { "ncmp" }
                keyPassword = System.getenv("NCMP_KEY_PASSWORD").orEmpty()
                    .ifEmpty { storePassword }
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
            // 正式包必须用固定密钥库签名。
            // debug 签名用的是 ~/.android/debug.keystore：CI 每次跑在新机器上
            // 都会重新生成，签名每次都不同，用户升级时就会遇到「签名不一致，
            // 需卸载后重装」。
            signingConfig = signingConfigs.getByName("release")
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
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.6")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.6")
    implementation("androidx.activity:activity-compose:1.9.2")

    implementation(platform("androidx.compose:compose-bom:2024.09.00"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-graphics")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")

    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1")
    implementation("androidx.security:security-crypto:1.0.0")
    implementation("com.google.zxing:core:3.5.3")

    debugImplementation("androidx.compose.ui:ui-tooling")
}
