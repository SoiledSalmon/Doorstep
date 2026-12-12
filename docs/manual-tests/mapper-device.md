# Android mapper checks

## Windows USB setup

1. Complete the Android Studio installer and its SDK setup. Install Android SDK Platform 36 and Android SDK Platform-Tools in SDK Manager. Use a Java 17 JDK.
2. On the phone, enable Developer options and USB debugging. Connect with a USB data cable and approve this computer on the unlocked phone.
3. From the client worktree, use PowerShell to set your installed SDK and JDK paths. The examples below use the default SDK location and the installed Microsoft JDK on this host.

```powershell
$env:JAVA_HOME = 'C:\Program Files\Microsoft\jdk-17.0.21.103-hotspot'
$env:ANDROID_HOME = Join-Path $env:LOCALAPPDATA 'Android\Sdk'
$env:Path = "$env:JAVA_HOME\bin;$env:ANDROID_HOME\platform-tools;$env:Path"
adb devices
adb reverse tcp:18080 tcp:18080
$env:DOORSTEP_LOCAL_ANDROID = '1'
Set-Location apps/mobile
npm.cmd run android -- --device
```

Build once with the local Android setting enabled. Use `http://127.0.0.1:18080` as the server address in Doorstep. USB reverse forwarding reaches the disposable console proxy from the phone. Reapply the forward after reconnecting if it drops. A public deployment should use its HTTPS address.

## Mapper acceptance

1. Sign in with the disposable mapper and sync its assigned zone. The fixture buildings should appear. Leave the account signed in for the offline checks.
2. Enable airplane mode. Capture a building, add a GPS entrance, select it for a unit, and attach a camera photo. Capture fixtures inside the downloaded zone or use a controlled device location.
3. Force-stop the app before sync. Reopen it offline. Verify that the selected zone, pending operations, photo, and local records are present.
4. Restore connectivity, start a sync and interrupt the network during the upload. Reconnect and sync twice. Verify one building, entrance, unit and verified JPEG in the registry, with no pending operations or photos. Sign in as the second assigned mapper and verify the captured records arrive on pull.
5. Deny camera and location permissions, then retry capture. Verify that the app explains what it needs and existing pending entries remain available.
6. Start a walk with background location permission. Turn the screen off, walk a known path, and finish. Repeat with a forced stop mid-walk and save the partial walk. Verify that a reviewer graph uses only the completed walk and preserves recording gaps.
7. In the console, have another user resolve any duplicate flags and approve the capture. Sync the mapper again and verify the issued code appears for that building.

Record the phone and Android versions, build commit, steps attempted, pending counts and any server refusal codes. The generated-client smoke scripts cover HTTP behavior against the disposable stack.
