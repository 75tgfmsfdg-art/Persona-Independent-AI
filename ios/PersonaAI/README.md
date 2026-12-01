# Persona for iPhone (native prototype)

This SwiftUI client is a native companion for the existing Independent AI HTTPS API. It scans the desktop QR, waits for owner approval, keeps the device paired, protects its token in the iOS Keychain with the current Face ID enrollment, and locks after three minutes without activity. It includes conversation history, chat, per-message cloud consent, and an explicit extra consent switch for sensitive content.

## Build status

The project source and Xcode project are prepared here. This Windows computer does not have Xcode or the Apple iOS SDK, so the app cannot be compiled, signed, installed, or tested on an iPhone from this machine. Copy the `ios/PersonaAI` folder to a Mac, open `PersonaAI.xcodeproj` in Xcode, choose your Apple development team under **Signing & Capabilities**, then build to a connected iPhone. The app targets iOS 17 or newer. Do not distribute it yet; first test QR enrollment, Keychain/Face ID, idle locking, revocation, Wi-Fi loss, and Tailscale access on the actual phone.

### Optional hosted compile check

`.github/workflows/ios-simulator-build.yml` builds on pushes to `main` and can also be run manually from the **Actions** tab. It compiles the app for the iOS Simulator with signing disabled; it does not install the app on a phone or validate Face ID, the camera, or network pairing. Use a **private** repository containing only the contents of this `PersonaAI` folder. Do not include `.env` files, API credentials, certificates, local databases, or other project folders. Private-repository runner time may use the account's included allowance or incur charges; check GitHub's current [Actions pricing](https://docs.github.com/en/billing/reference/actions-runner-pricing) before running it.

## Pairing

The app scans the same QR shown in the Windows desktop app. It extracts the HTTPS origin and one-time code from the URL fragment, sends the pairing request, and waits for owner approval. A scan alone grants no access. The owner must approve the device in **Manage paired phones**. Manual server URL and pairing-code entry are also available.

The app uses normal iOS HTTPS trust. It does not accept invalid certificates or disable TLS checks. For a private local certificate, install and fully trust the Independent AI root certificate on the iPhone before pairing. The QR host must match the server certificate.

## Authentication behavior

- The device remains enrolled on the server between launches.
- The bearer token is stored only in a Keychain item protected by the current biometric enrollment and is not written to UserDefaults or files.
- If the server does not confirm receipt of a newly issued token, the app removes that unconfirmed token from Keychain.
- Face ID is required to unlock on launch and again after three minutes without interaction. The app fails closed if biometric authentication is unavailable or fails; it does not unlock with the device passcode.
- Changing the enrolled biometrics invalidates the Keychain item; revoke and pair the device again.
- This code has not been compiled with Xcode or tested on hardware yet. Verify the exact iOS fallback behavior before treating it as production ready.
