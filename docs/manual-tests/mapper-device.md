# Android mapper checks

Use the disposable stack and an Expo Android development build from the client branch. On a physical device, enroll using an address the device can reach. A loopback address points back to the device. Use the configured tunnel or a host address with a matching listener.

1. Sign in with the disposable mapper and sync its assigned zone. The fixture buildings should appear. Leave the account signed in for the offline checks.
2. Enable airplane mode. Capture a building, add a GPS entrance, select it for a unit, and attach a camera photo. Capture fixtures inside the downloaded zone or use a controlled device location.
3. Force-stop the app before sync. Reopen it offline. Verify that the selected zone, pending operations, photo, and local records are present.
4. Restore connectivity, start a sync and interrupt the network during the upload. Reconnect and sync twice. Verify one building, entrance, unit and verified JPEG in the registry, with no pending operations or photos. Sign in as the second assigned mapper and verify the captured records arrive on pull.
5. Deny camera and location permissions, then retry capture. Verify that the app explains what it needs and existing pending entries remain available.
6. Start a walk with background location permission. Turn the screen off, walk a known path, and finish. Repeat with a forced stop mid-walk and save the partial walk. Verify that a reviewer graph uses only the completed walk and preserves recording gaps.
7. In the console, have another user resolve any duplicate flags and approve the capture. Sync the mapper again and verify the issued code appears for that building.

Record the phone and Android versions, build commit, steps attempted, pending counts and any server refusal codes. The generated-client smoke scripts cover HTTP behavior against the disposable stack.
