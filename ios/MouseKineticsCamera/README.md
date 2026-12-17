# Telefonkamera (iPhone app)

A small native iPhone app that makes the phone the camera of MouseKinetics Studio. It does what the browser page `/telefon` does, plus what Safari does not allow: locking focus, exposure and white balance, the lamp, 60 or 120 frames per second and raw sound. It speaks the same protocol as the page (`/api/record/phone-feed` for the live picture and the start/stop commands, `/api/record/phone-chunk` for the recording sent in one-second pieces), so the program needs nothing extra.

## Building (Mac with Xcode, free personal signing)

1. `brew install xcodegen`
2. In this folder: `xcodegen generate` (creates `MouseKineticsCamera.xcodeproj`, which is not stored in the repository).
3. Open the project in Xcode, choose the target *MouseKineticsCamera*, **Signing & Capabilities**: tick *Automatically manage signing* and choose your own team (a free Apple ID is enough). If Xcode says the bundle identifier is taken, add a suffix of your own to it.
4. Connect the iPhone, choose it as the run destination and press Run. On the phone allow the developer in *Settings, General, VPN & Device Management*.
5. With a free Apple ID the app expires after 7 days; run it from Xcode again to renew it.

## Using

The phone and the computer must reach each other: the same Wi-Fi, or a VPN on both where the Wi-Fi keeps devices apart (many university networks do). Then type the computer's VPN address with the HTTPS port of the QR code. *Kapcsolat tesztelése* in the settings says what is wrong if it fails.

Open *Recording* in the program, turn on the phone access (Wi-Fi), open the app and tap the gear, then the QR icon and scan the code of the *Phone camera* section (or paste the whole link of the QR code, which carries the pairing token; an address typed without it is refused by the computer). Then use *Use phone as camera* in the program as with the browser page. Videos are filmed in the phone's landscape orientation.
