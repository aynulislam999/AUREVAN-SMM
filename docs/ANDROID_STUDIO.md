# Android Studio setup
Use `AUREVAN-ANDROID-STUDIO.zip` (or the `android/` folder of the repository).
The step-by-step instructions are in `README.md` inside that ZIP (`android/README.md` in the repository).

In short: open the folder with `settings.gradle.kts`, wait for Gradle Sync, set `AUREVAN_API_URL` in
`gradle.properties`, then run `./gradlew assembleDebug`. The app has not yet been compiled.
