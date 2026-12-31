# AUREVAN SMM: Android Studio project

## Open
1. Install a current Android Studio (it includes JDK 17 or newer and the SDK manager).
2. Extract the ZIP into an empty folder with a short path.
3. **File > Open** and choose the folder that contains `settings.gradle.kts`.
4. Let Gradle Sync finish. The first sync downloads Gradle 8.11.1 and all libraries, so it needs internet.
   Accept any prompt to install Android SDK Platform 35.

## Set your backend address (required)
In `gradle.properties`, change `AUREVAN_API_URL=https://CHANGE-ME.up.railway.app` to your Railway address
(https, no trailing slash). With the placeholder the app builds but cannot connect.

## Build a debug APK
**Build > Build App Bundle(s) / APK(s) > Build APK(s)**, or in the Terminal:

    ./gradlew assembleDebug          (Windows: gradlew.bat assembleDebug)

Output: `app/build/outputs/apk/debug/app-debug.apk`.

## Release APK
    keytool -genkeypair -v -keystore aurevan.jks -alias aurevan -keyalg RSA -keysize 2048 -validity 10000
Create `keystore.properties` beside `settings.gradle.kts` with `storeFile=aurevan.jks`, `storePassword`,
`keyAlias=aurevan`, `keyPassword`, then run `./gradlew assembleRelease`. Back up the keystore; never commit it.

## Push notifications (optional)
Fill the four `FIREBASE_*` values in `gradle.properties` for a Firebase Android app with package
`com.aurevan.smm`. No `google-services.json` is needed. Blank values turn push off.

## Logos
- Launcher icon (with social icons): `app/src/main/res/mipmap-*`
- In-app logo (clean): `app/src/main/res/drawable-nodpi/aurevan_logo.png`

## Status
This project has **not yet been compiled**, and no APK exists. If Sync or the build reports errors,
keep the full error text so it can be fixed.
