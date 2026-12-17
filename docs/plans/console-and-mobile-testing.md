# Doorstep staff console and Android testing

**Final proposal for approval** · 17 December 2026 · baseline `834f83e`

A teammate should be able to start on Home, choose a workspace, connect an Android phone, send a simulated SOS and complete the response using visible controls. The same test must work with the original access-point coordinates. [Audit](../manual-tests/2026-12-17-audit.md) · [Goldfish review](../../concepts_brief.md)

## What the redesigned console will feel like

Keep the Doorstep mark, warm paper background, charcoal text, sand selection highlight, orange accents, Schibsted Grotesk and DM Mono from [the shared theme](../../apps/console/src/theme.css). Use orange with dark text for the primary action, dark orange for text on paper, and mono for codes and identifiers. Check contrast in context. Use a compact type scale, fine dividers, plain labels and a consistent keyboard focus ring. Keep animation brief and respect reduced motion.

**On a laptop**, the top bar holds the signed-in role, connection status, actionable SOS alerts and account controls. A labeled sidebar lists permitted workspaces. Dispatch opens directly to a queue beside the selected incident. The incident header keeps the code, unit, urgency and lock owner visible. The work area leads with the next valid action. Expandable history and secondary actions sit below. A new live event updates the queue without moving keyboard focus or replacing the open incident.

**On a phone**, the sidebar becomes a labeled menu. Open a queue item into a single detail view with a clear return action that restores the list position. Put related fields together, keep primary actions reachable with the keyboard open, and stack comparisons with the record name repeated next to its action. Use 44 px minimum touch targets. Keep alerts readable without covering the current form.

| Person | First screen | Main path |
| --- | --- | --- |
| Dispatcher | Dispatch queue | Acknowledge SOS or create a call → locate → choose origin → route → assign → verify outcome → close |
| Reviewer | Review captures | Compare or approve → check issued code. Walking graph, Field feedback and Registry stay one navigation step away |
| Admin | Dispatch with all workspaces available | Choose Administration directly → accounts, zones and access points, devices, enrollment or recent audit |
| Mapper or resident | Phone setup from the signed-out console | Connect to Doorstep → choose Mapper or Resident. Explain the next step if a mapper tries staff login |
| Caller, reporter or responder | Dedicated browser page | Use only the action appropriate to the link. Keep location sharing, public reports and responder outcomes distinct |

## 1. Fix the production build before styling

- [ ] Reproduce the missing operations CSS through nginx. Inspect the generated loader in `apps/console/src/bootstrap.ts`'s build output. Try distinct import functions, then separate Vite entries only if the shared dependency list persists. Keep the common theme shared.
- [ ] Add an automated browser check against the built app for computed header layout, form spacing, staff and public styling after direct loads and refreshes, and the responder canvas fitting its container. Target rendered behavior so asset hashes can change.
- [ ] Ship this repair as an independently testable change before the redesign. Check `/console`, `/report`, caller, responder and public routes at 1366, 390 and 320 px. Verify a real route preview, long labels, inline errors, 200% zoom, focus order, and no horizontal page scroll. Recheck the printed unit card.

## 2. Build the workspace around staff tasks

- [ ] In `site/components/Chrome.tsx` surface **Staff console** and **Report a problem** on desktop and mobile. Cross the public and staff entry points with real links. Show Android setup beside the login. Keep the existing URLs working.
- [ ] Keep `main.tsx` focused on login and role access. Give the persistent console shell responsibility for navigation, connection and alerts. Keep drafts and task controls in the individual workspaces. Reuse `live.ts` and the existing theme tokens. Keep one live subscription per session and surface urgent incidents to admins across workspaces. Preserve selection, filters and drafts within a session. Prompt before discarding unsaved changes. Avoid persisting tokens, occupant details and private links in navigation or browser history.
- [ ] Show connecting, disconnected, stale, empty, denied and retry states with explicit recovery actions. On logout or expiry clear private views, cancel in-flight requests and stop live updates. Test switching roles on the same machine. The existing logout endpoint acknowledges local sign-out. Server-side token revocation is a separate decision.
- [ ] In `Review.tsx`, give each capture a distinguishing label using available evidence and an ID suffix, with the complete ID accessible. Show the exact survivor in the confirmation. If evidence is insufficient, offer **Defer**. Verify both seeded “Building 000000” records, stale decisions, approval and code delivery.
- [ ] In Registry, group search, pending conflicts, record history, photos and code cards. Separate destructive controls from routine actions. In Walking graph, lead with zone and draft status, inspect disconnected entrances before publication, and preserve the confirmation guard. In Field feedback, follow a report through confirmation, mapper verification and resolution. In Administration show the target account, zone or device and pending work before saving or revoking.

## 3. Finish a dispatch from the normal console

- [ ] In `DispatchDetail.tsx` support code, search, shared location and registered SOS. Use the resolved structure ID to read `zoneId` from `GET /structures/{structureId}`, then fetch `GET /zones/{zoneId}/access-points`. Both endpoints already accept staff. Reuse data from the current selection when available. Keep location, route and consent details scoped to the active incident.
- [ ] Show **Automatic (nearest)** and named active origins. Explain that a nearby gate can be disconnected. Send an explicit choice as `originAccessPointId` on `POST /routes`. Show actual origin, destination entrance, distance, warnings and steps. On invalid origin, keep the destination and offer another gate. Handle empty lists, retired locations, geometry outside the network, a missing graph and a disconnected path distinctly.
- [ ] Protect against stale results on switch, lock loss, takeover, changed destination or new origin. Distinguish an existing pinned route from a proposed replacement. A failed calculation must never silently assign a previous route. Bind previews to incident ID, destination, origin and route version. Require an explicit choice to use a still-valid pinned route after a failed replacement. Recheck server state before issuing a link. Keep existing issued links tied to their original snapshot. Preserve the API's deliberate assignment without directions for recorded `NO_GRAPH_PUBLISHED`, `NO_ROUTE` or `OUTSIDE_NETWORK` refusals, with clear confirmation. An invalid gate requires another choice.
- [ ] Keep **Share caller location** and **Send responder link** visibly distinct. Explain who should open each link. Show explicit expiry, revocation and reissue states. On uncertain submission, reconcile with the server before retrying and reuse the same intent for retries. Clear obsolete links and disclosed identity on context changes.
- [ ] Run the dispatch smoke in a disposable project to publish the fixture walk. Through the actual console select `RV-2GK9-9 / 2`, recover from automatic failure with **Main gate**, and verify **Side door** on the responder phone. Exercise competing dispatchers, offline outcome replay, closure, a failed visit and the resulting verification task. Preserve original seed coordinates and send ordinary browser requests.

## 4. Connect an Android phone repeatably

Start this work alongside the console once production styling is verified. The paths converge in the SOS test.

- [ ] **One Windows start command.** Check Docker, the active project and health, port conflicts, Metro and ADB. Reuse healthy services. Explain recovery for a missing SDK, unauthorized device, multiple phones or occupied port. Check PATH, the Android SDK and the portable ADB location. Start interactive Expo Go mode with Fast Refresh enabled. Show the exact addresses and stop instructions. Preserve existing data on reruns.
- [ ] **USB default.** Forward 8081 for Metro and 18080 for the web proxy with `adb reverse` for the selected device. Verify both mappings after reconnect. Show the Expo QR and a manual launch URL. Check the SDK 54 app opens and the phone browser reaches the running stack. Make clear that the tunnel listener uses 18081 in this setup.
- [ ] **Cable-free Expo Go.** Offer an explicit trusted Wi-Fi mode. Serve Metro on the selected LAN interface and provide an independently reachable Doorstep origin. Check both from the phone. For browser features requiring a secure context, use a trusted HTTPS origin or USB loopback. Avoid assuming plain LAN HTTP supports geolocation and Web Crypto. Keep database and internal API ports private, use isolated synthetic credentials, and stop temporary listeners with the test session. No automatic public tunnel.
- [ ] **Enrollment.** Label the Metro QR **Open in Expo Go**. Once the app opens, show **Connect to Doorstep** with the correct server QR or typed address. Reuse the existing scanner and admin QR component. Check the advertised origin against the selected mode, including the default localhost:8080 mismatch, before displaying it. Validate the server with a bounded `GET /api/v1/config` check before replacing a working enrollment. Preserve cached offline access and unsent work. Show a resident's six-digit claim separately.
- [ ] **Device acceptance.** Verify a visible JS edit refreshes on the phone. Sign in as `mapper-1`, download the zone, select Main block unit 2, issue a claim, switch to Resident, redeem it and send SOS. Check exactly one incident across a retry. Verify consent grant and withdrawal, caller and responder links, camera denial and recovery, and queued data after reopening. For one-phone testing let the tester read and manually enter the temporary claim after switching modes. Show expiry and a way to request another claim. Avoid automatically linking the mapper’s phone. Test a second device and rejection of a reused claim. Use the Android development build for screen-off GPS and native configuration checks. Record USB, Wi-Fi and development build results individually.

## 5. Close the remaining public-site findings

- [ ] In `Scenes.tsx`, label the simulated scenes. Replace inert save and send buttons with static examples. Make interactive controls show an immediate demo result and direct testers to the real workspace.
- [ ] In `Home.tsx`, `site/router.tsx` and `Try.tsx`, carry the selected demo code through navigation, Back and refresh. Allow only known demo samples in shareable URLs. Test `DS-9QX2-7`, invalid checksums, a valid unknown door and the unreachable sample. Keep real codes and tokens out of demo URLs.
- [ ] On repeat failure, reopen the same completed task. Verify P1 → DONE → P1, a single open row, matching message and map flag, and a clean reset on reload.
- [ ] Normalize public trailing slashes. Honor the latest destination during rapid taps and Back. Cancel stale transitions and respect reduced motion. Preserve private link paths. Show specific invalid, expired or ended states for malformed and inactive links.
- [ ] In `CityMap.tsx` and `Try.tsx`, keep caller placement active when tapping a building. Provide keyboard point movement and confirmation, a focusable nearby list and an announced result count. Scroll to results on narrow screens. Verify pointer, touch and keyboard operation.

## Acceptance before handoff

1. Use Impeccable’s Operate guidance to review every workspace in the built app. Capture desktop and phone views for each primary task and its loading, empty, error and recovery states. Verify keyboard reachability, text contrast, focus restoration and screen-reader announcements for alerts.
2. Run the console build, TypeScript, shared and API tests, Prism and the nine existing integration scripts in an isolated project. Add targeted browser regressions for production CSS, navigation, session cleanup, route selection, QR enrollment and demo state. Check role denials, concurrent changes, replay and consent boundaries.
3. Repeat the [manual walkthrough](../manual-tests/README.md) in a clean browser and on physical Android. Ask a teammate to find the right workspace, complete dispatch and resolve a report without coaching. Record missed actions, unexpected backtracking and blocked steps. Verify ordinary UI paths without request overrides.
4. Update the walkthrough, device instructions and screenshots with verified results, tested versions and remaining issues. Preserve the dated audit as the baseline. Device and accessibility checks require actual observations before marking them complete.
