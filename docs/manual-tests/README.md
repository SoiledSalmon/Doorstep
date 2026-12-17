# Test Doorstep on a laptop and Android

**First run?** Start the [disposable stack](../development.md#disposable-setup), then try the [five-minute walkthrough](#five-minute-walkthrough). The [December 17 audit](2026-12-17-audit.md) records the original baseline. The boxes below are for your next run.

| I want to… | Start here | Use |
| --- | --- | --- |
| Explore the project | [Home](http://127.0.0.1:18080/) → **Try a code** | Demo code `DS-4K7M-5` |
| Report a problem | [Report](http://127.0.0.1:18080/report) | Seeded code `RV-2GK9-9`, no login |
| Review buildings or reports | [Open Console](http://127.0.0.1:18080/console) | `reviewer-1` |
| Handle calls or SOS | [Console](http://127.0.0.1:18080/console) in another tab | `dispatcher-1` or `dispatcher-2` |
| Manage staff and zones | Console → **Administration**, in the workspace menu | `admin` and your local `SEED_ADMIN_PASSWORD` |
| Map or issue a claim | [Android](#android-setup) → **Mapper** | `mapper-1` or `mapper-2` |
| Link a home and send SOS | Android → **Resident** | Fresh six-digit claim from Mapper |
| Share a location or respond | Phone browser | Separate links created by the dispatcher |

Use `changeme` for the named non-admin fixture accounts. Use synthetic data only. Skip the dialer and SMS buttons. Keep claim codes, private links, names, photos and real locations out of logs and screenshots.

## Five-minute walkthrough

1. Open [Home](http://127.0.0.1:18080/). Check **Live registry and dispatch**. A fresh seed showed 9 non-retired structures and 0 active incidents. Compare with [public stats](http://127.0.0.1:18080/api/v1/public/stats) after changes. The pilot footprint figures are static.
2. Choose **Try a code**. Press **Responder: couldn't find it**, scroll to **Verification queue**, then **Mapper verified**. Expect P1 → DONE. This is an in-memory demo. Reload clears it.
3. In the public menu select **Report a problem**. Enter `RV-2GK9-9`, select **Wrong entrance**, add a unique synthetic note and press **Send report**. Expect **Report received**.
4. Open [Console](http://127.0.0.1:18080/console) as `reviewer-1` → **Field feedback** → **Reports**. Find your note. Then open **Registry**, type `Main`, press **Find structures** → **Main block** → **Show code card for unit 2**. Check the QR and **Print code card**. This card identifies the unit. A resident needs a separate claim.
5. In a second tab sign in as `dispatcher-1` → **New call** → **Share caller location** → **Open caller link**. Enter `Main block` → **Send landmark**. Check the dispatch tab for the landmark. Finish this practice call with **Cancel as false alarm** and confirm.

**If you're stuck** — Use **Staff console** in the public menu or bookmark `/console`. Use **Sign out** to switch users after finishing any active work. Open separate tabs for simultaneous roles. A mapper signs in on Android. A blank list may mean there are no matching records yet.

## Repeat after an update

- For just the public demo, run `npm run dev --workspace @doorstep/console` and open the printed Vite URL. Live counts may be unavailable. The development console targets the Prism mock on port 4010.
- For integrated tests, follow [development setup](../development.md). Use Node 24+ and Docker Desktop. Set ports 18000, 18080 and 18081 as documented. Run `npm ci` after lockfile changes. Rebuild with `npm run build --workspace @doorstep/console`, then reload the nginx site. For service changes use `docker compose -p doorstep-check up -d --build --wait`.
- Seed both services on a fresh stack. Use a new Compose project name consistently for a clean run after stopping the old one. `down` preserves volumes. The [integration scripts](../development.md#docker-smokes) change data, so keep a separate disposable run for them.
- For mobile JS changes, leave Metro running and save, then check Fast Refresh or press `r` in Metro to reload. Rebuild the development client after native dependency or configuration changes.

## Public website

Repeat at desktop width and in phone portrait. On a narrow screen tap **Menu**. Wait for page transitions before tapping the next link. Use the paths below without a trailing slash.

- [ ] **Home** — Edit the rotating sample. Clear the field to reveal sample buttons. Try `DS-4K7M-6` for a checksum warning, then `DS-4K7M-5` for a route. Scroll through the role illustrations. The walk and private link examples are static. Use the app and console for real actions.
- [ ] **How it works** (`/how`) — Select Mapper, Reviewer, Dispatcher, Responder and Resident. Check the panel changes. Choose **Try the lookup**.
- [ ] **Try a code** (`/try`) — Expand **How the last character is checked**. The first sample sums to 59 and ends in 5. Use `DS-C4M7-A` to see a valid door with no known route. Restore the first sample, try **Responder: reached**, then test the failure and verification loop above.
- [ ] **By landmark** — Search `zzzzz` for no results, then `blue` and select a result. **From caller location** — Tap anywhere on the map or use the arrow keys and Enter on **Place caller marker**. Choose a door from the nearby results. Confirm the gate, distance and steps change.
- [ ] **Privacy** (`/privacy`) — Toggle name, phone and notes individually. Simulate a vault outage and expect unavailable fields. Turn it off and check the previous selection. These are illustrative switches.
- [ ] **The pilot** (`/pilot`) — Toggle **Show draft note**, inspect the map annotation and use **Back to the demo**. Try browser Back, Forward and refresh. Check the footer links separately if you have repository access.
- [ ] **Counts** — Leave Home open while creating and cancelling a call in another tab. Allow one 15-second polling cycle per change. Block the stats request in browser developer tools and reload. Expect **Live counts unavailable** and dashes. Unblock and retry.

## Android setup

**USB with Expo Go.** Install the [Android Expo Go build for SDK 54](https://expo.dev/go?device=true&platform=android&sdkVersion=54), then enable USB debugging and approve the PC on the phone. Run from the repository root with the disposable stack running.

```powershell
.\scripts\start-android.ps1
```

Scan **Open in Expo Go** or enter the printed Metro URL manually. Once Doorstep opens, verify the server address. Use the separate **Connect to Doorstep** QR inside the app if you need to switch servers. A claim QR or six-digit claim links a resident after the server is reachable. In Android Chrome use the printed loopback origin to open caller and responder links.

Rerun the launcher after reconnecting if port forwarding drops. Use `-Device SERIAL` for multiple phones, `-ConsolePort` for a different running stack and `-MetroPort` if 8081 is occupied. Press Ctrl+C to stop Metro.

**Wi-Fi with Expo Go.** On trusted Wi-Fi, use the laptop's IPv4 address from `ipconfig`.

```powershell
.\scripts\start-android.ps1 -Mode Wifi -LanAddress 192.168.1.20
```

Scan the Metro QR in Expo Go. Use the printed Wi-Fi server address or enrollment QR inside Doorstep. Check that both devices are on the same network. For browser GPS, reports and responder outcomes use USB loopback or a trusted HTTPS deployment so secure browser features are available.

**Full device check.** For background walks, permission behavior or an Expo Go runtime failure, use the [Android development build instructions](mapper-device.md#windows-usb-setup). The installed SDK 54 location module warns that Android Expo Go lacks background location. The project enables native background services and local HTTP in the development build with `DOORSTEP_LOCAL_ANDROID=1`. On later runs use `npm start` inside `apps/mobile` for that client. It defaults to `--dev-client`. See [Expo CLI](https://docs.expo.dev/more/expo-cli/) and [Expo Location](https://docs.expo.dev/versions/v54.0.0/sdk/location/).

## Phone to dispatcher

Start with an existing building so you can test without walking or collecting GPS.

1. **Mapper** → sign in as `mapper-1` → **Find zones** → **Pilot campus zone (placeholder geometry)** → **Main block**. Scroll below the building list. Choose **Issue a claim for unit 2**. Note the six digits and expiry privately. If there are no claim buttons, select a synced, coded building with active units.
2. Switch to **Resident** on the same device or enroll a second phone on the same server. Enter the digits → **Link a unit** → **Refresh linked units**. Select unit 2. Expect `RV-2GK9-9`. Tap **Read building code aloud**. Reuse on a different device should fail.
3. **Mapper** → Main block → **Record consent for unit 2**. Grant only name, enter a fictional value, choose the consent method → **Save agreed scopes** → **Sync now**. In Resident check **Check consent scopes**. Keep phone and notes ungranted.
4. Keep `dispatcher-1` signed in on the laptop. In Resident press **Send SOS to Doorstep** → **Send SOS**. Check for one new SOS in the queue. Repeat while open and check for deduplication. If connectivity drops, reconnect and choose **Retry pending SOS**. USB reverse can still carry traffic in airplane mode. Confirm the API is actually unreachable before testing offline.
5. Dispatcher → **Open incident** → **Acknowledge** → **Claim incident** if unclaimed. Check **Check consented occupant details**. Only the granted value should appear. In Resident choose **Withdraw** for that scope, confirm and check the dispatcher again. Continue with [dispatch](#dispatch-and-response).
6. Resident → **Report a location problem** → enter a synthetic note → **Send location report**. Look for it under reviewer **Field feedback**. Retry a disconnected submission. Finish with **Unlink this unit**, refresh and verify the unit disappears.

## Dispatch and response

- [ ] **Start** — Use the SOS above or **New call**. Check **You hold the lock**. Try the same incident as `dispatcher-2`. Verify lock contention, release and claim. Use **Take over** only on your practice incident. Reconnect and check the timeline.
- [ ] **Locate** — Enter `RV-2GK9-9 / 2` → **Locate by code**. Expect Main block unit 2. For a caller without a code, use the caller link from the walkthrough, then search `Main` under **Landmark or colour** → **Search buildings** → **Main block**. On another test link deny GPS and use a landmark, or submit a simulated position and retry after disconnection.
- [ ] **Route** — On a disposable stack run `npm run test:dispatch` to publish a synthetic Main gate → Side door walk. Open a new call for unit 2. Try **Automatic (nearest)** first. If the nearest point is disconnected, choose **Main gate** from **Start at**, then **Compute walking route**. Check the shown origin and Side door directions before assignment. Change the selector again and confirm the existing route requires explicit reuse or recalculation.
- [ ] **Assign** — With a route visible, enter a call sign such as `Demo 1` → **Assign responder** → **Open latest responder link** or copy the link to Android Chrome. Expect the unit, Side door, distance and steps. The caller link only collects a position or landmark. Keep both links private.
- [ ] **Respond** — Before an outcome, revoke and reissue on a practice call. Check that the old link fails. On the fresh link, disconnect after loading, tap **Reached**, reconnect and press **Retry saved outcome**. Check one outcome on the timeline → **Close incident**. Reload the link and expect an ended message. Repeat with **Could not find** and a synthetic note, then inspect verification tasks. Test link expiry separately.
- [ ] **Manual completion** — For a different call use **Mark reached** or **Mark failed**, then **Close incident**. For an erroneous practice call use **Cancel as false alarm**. Check counts on Home after the next poll.

## Mapper, review and administration

Use disposable records for decisions that persist. Keep the seeded Main block intact for the phone tests.

- [ ] **Offline capture** — In Mapper download the zone first. Its [fixture polygon](../../fixtures/seed/registry.json) is synthetic. On an emulator use a controlled position inside it, e.g. latitude `12.9707`, longitude `77.5918`. Outside the zone expect rejection. Disconnect → enter a unique label → **Capture building here** → select it → **Capture entrance here** → enter a unit number → **Save unit** → **Add building photo** → **Take photo**. Reopen, restore connectivity and **Sync now** twice. Check one copy on the second mapper and in review. Follow the [interruption and permission checklist](mapper-device.md#mapper-acceptance).
- [ ] **Candidates and services** — Confirm a candidate and reject a different one with a reason. On a synced building open **Edit building and service details**. Queue a landmark edit and a building-wide or unit measurement with a source and fractional hours. Sync. Retest **Still true** and **Changed**. Check that the dispatcher cannot see per-unit service records.
- [ ] **Review captures** — As reviewer, open **Possible duplicates** → **Compare** → **Defer**. Reopen under **Deferred**, check the evidence and choose **Keep separate**. Use **Merge into** only on an identifiable disposable pair. Under **Clear lane**, select a capture made by another user → **Approve selected**. Check for an issued code and sync back to the mapper.
- [ ] **Walks** — In the development build grant background location, **Start walk**, lock the screen, then **Finish walk** and sync. Repeat with interruption and **Save incomplete walk**. Reviewer → **Walking graph** → choose zone → **Build from walks**. Inspect the draft and entrance connections. Publish a supported draft. On a copy, remove test edges with a reason and check that a disconnected entrance triggers confirmation. Choose **Keep draft**.
- [ ] **Corrections** — Reviewer → **Field feedback** → **Reports** → **Confirm and queue verification** or **Reject report**. Under **Verification tasks**, check evidence and priority. On the assigned mapper sync, open the task, add a note, choose **Verified unchanged**, **Corrected** or a visit failure, then sync. Check the queue again. Use **Dismiss** only on a spare task.
- [ ] **Registry** — Edit the same field on two offline mappers, sync both, then inspect the open conflict, history and resolution in **Registry**. On disposable data, view a photo, select a removal reason and remove it. Retire a spare structure with a reason. Check its old code is refused and its resident link loses access.
- [ ] **Administration** — Expand **Invite staff**. Create a throwaway mapper with a unique username, password of at least ten characters and assigned zone. Check access, change the assignment, save and sign in again. Disable the account and verify denial. Expand **Zones and access points** to inspect the boundary and gates. Test adding, editing and archiving a spare point. Under **Devices**, check pending counts before revoking a test device with no unsent work. Refresh **Recent audit** and verify the action.
- [ ] **Imports** — Bootstrap and imagery use the [integration commands](../development.md#docker-smokes). Run `npm run test:bootstrap` and `npm run test:imagery` with the local smoke admin password set. Check the mapper download for candidates and follow-up tasks.

## Record the run

| Commit and device | Role and step | Expected | Observed | Pass, fail or blocked |
| --- | --- | --- | --- | --- |
| | | | | |

Include the browser or Android version and whether you used Expo Go or a development build. Redact tokens before sharing. Stop the local stack with `docker compose -p doorstep-check down` using your chosen project name.

See also the [RVCE field checklist](../campus/rvce/README.md) and [handoff](../handoff.md).

## Production browser regression

After the dispatch smoke, run the browser smoke against the same isolated stack. It checks the production bundle through nginx. It exercises role navigation, the demo, a public report, caller location, gate recovery, assignment, offline responder retry and closure.

```powershell
npm install --prefix build/browser-tools playwright-core --no-audit --no-fund
$env:DOORSTEP_PLAYWRIGHT = '../build/browser-tools/node_modules/playwright-core/index.mjs'
node scripts/smoke-console.mjs
```

The runner uses installed Edge by default. Set `DOORSTEP_BROWSER` to another installed Chromium channel if needed. Use `DOORSTEP_SMOKE_ORIGIN` for alternate ports. The device paths above still need a physical phone.

### Implementation verification

| Checked | Evidence |
| --- | --- |
| Built public site and operations styles | Edge through nginx at 1366, 390 and 320 px. Checked direct navigation, demo code retention, repeated failures, keyboard placement and invalid links. Also checked rapid taps and browser Back on desktop. |
| Staff and public handoff | Checked mapper denial, reviewer workspaces, sign-out, admin enrollment address, public report, caller landmark, Main gate routing, phone-width responder view, offline retry and closure. |
| API workflows | Nine integration suites covered sync, bootstrap, review, route, resident, dispatch, feedback, imagery and registry. The dispatch suite also rejects stale route previews. Eleven API tests, seven shared tests and the Prism smoke passed. |
| Android | The SDK 54 Android bundle exported. No authorized Android device was connected. Verify QR scanning, USB and Wi-Fi connection, Fast Refresh, camera, GPS and the physical Mapper-to-Resident handoff with the device checklist. |
