# OushodhSathi Android app

A small Android app (minimum Android 7.1, API 25) that opens the OushodhSathi web app full screen:
the family app, the `/phone` demo, `/login` and the pharmacist dashboard. Pages on the OushodhSathi site
stay in the app; phone calls, SMS, USSD and other sites open in the phone's own apps, and photos of
medicine strips use the phone's camera or gallery.

The site address is `SITE_URL` in [`app/build.gradle`](app/build.gradle).

## Build

You need JDK 17 or newer and the Android SDK (platform 35, build tools 35).

```bash
cd android
echo "sdk.dir=/path/to/Android/sdk" > local.properties
./gradlew assembleRelease        # app/build/outputs/apk/release/app-release.apk
```

A signed release build reads `keystore.properties` (never committed):

```properties
storeFile=/path/to/oushodhsathi-release.jks
storePassword=...
keyAlias=oushodhsathi
keyPassword=...
```

Keep the keystore safe: every update of the app must be signed with the same key. Without
`keystore.properties` the release APK is built unsigned.

## Versions

Raise `versionCode` (and `versionName`) in `app/build.gradle` for every new upload.
