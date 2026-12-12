# Doorstep Android app

The Expo development build includes mapper and resident modes. Mappers download a zone, capture buildings, entrances, units, service records, photos and GPS walks, and sync from SQLite. Residents claim a unit, show and speak its code, send a simulated SOS, report issues and manage consent. The separate consent queue uses SecureStore.

## Development

Run `npm ci` and `npm run gen:api` from the repository root. Start the local stack using the [development guide](../../docs/development.md). The [Android checklist](../../docs/manual-tests/mapper-device.md) covers Java, Android SDK, USB forwarding and device acceptance. An emulator can use `http://10.0.2.2:18080` with the documented disposable ports. `DOORSTEP_LOCAL_ANDROID=1` enables loopback HTTP in a development build. Enroll with a server address or QR.

Prism is available on port 4010 for contract prototyping. For persistence and role checks, use the real API. Offline maps and physical-device acceptance are tracked in the [handoff](../../docs/handoff.md).
