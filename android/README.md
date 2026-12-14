# Clarity for Android

The Android app has two screens:

- **Clean** removes the hidden details from videos, the same way the phone web app does, and saves the cleaned copy to **Movies › Clarity**. Your original is left as it is.
- **Names** names movies as `Title (Year)` and episodes as `Show - S01E02` in a folder you choose, and can sort them into **Movies** and **Shows** folders. You see every new name first, nothing is looked up online, and **Undo last renaming** puts everything back.

The app has no internet permission, so it can't send anything anywhere.

## Getting it on your phone

GitHub builds the app every time `android/` or `phone/` changes and publishes it as a release.

1. On your phone, open **https://github.com/croix18/Clarity/releases/latest/download/Clarity.apk**.
2. Open the downloaded file. The first time, Android asks you to allow your browser to install apps. Allow it, go back, and tap **Install**.
3. Later builds install over this one and keep your settings.

## How it's built

- `app/src/main/java/org/clarity/app/Naming.kt` reads names the same way as the Windows app's `clarity/core/naming.py`. `NamingTest.kt` checks the same cases.
- `Library.kt` does the renaming through Android's folder access. Every move is written to a journal first, so Undo works even after the app is closed.
- `MainActivity.kt` shows the phone web app from inside the APK, with `web/android.js` and `web/android.css` adding the Names screen. Saving goes through the app instead of a download.
- `app/clarity-sideload.jks` is the key the APK is signed with. It's in the repo on purpose, so every GitHub build is signed the same way and can replace the one already installed. It isn't used for anything else.

To build it yourself: `cd android && gradle assembleRelease` with the Android SDK installed.
