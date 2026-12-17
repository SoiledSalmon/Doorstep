# Doorstep staff console and Android handoff

* **Prepared by** Codex with seven independent Goldfish reviewers
* **Date** 2026-12-17

## Overview

A new teammate should be able to start at Home, find staff tools, link a resident on Android and complete a simulated dispatch in a phone browser. The [audit](docs/manual-tests/2026-12-17-audit.md) found two blockers. The built console loaded the public stylesheet, and a dispatcher could locate a door but had no way to choose a reachable gate. The [plan](docs/plans/console-and-mobile-testing.md) needs a complete staff redesign alongside those repairs.

## Analysis

**Share Doorstep’s visual language.** Keep the existing mark, Schibsted Grotesk, DM Mono and theme colors. Share spacing and focus rules where they fit both applications. Keep page layouts separate so website changes cannot displace operational controls. Use Impeccable to check sign-in and every workspace at 1366, 390 and 320 px. A first-time user should see the current task, its status and the next action. Check loading, empty, error and recovery states, keyboard focus and phone reachability.

**Keep incidents visible during other work.** Open each role’s primary workspace directly. Give admins a persistent switcher, role, connection status, pending alerts and sign-out. Keep one live subscription per signed-in tab. An admin should be able to answer an SOS and return to the same comparison. Each workspace must preserve drafts or warn before losing them. Distinguish denied access from a dropped connection and clear private state on expiry or sign-out.

| Workspace | First task to test |
| --- | --- |
| Dispatch | Select a call, confirm the destination, resolve a refused route and assign it. |
| Review | Compare landmarks, codes, locations and distinct IDs side by side or stacked. Confirm the survivor by name or defer when evidence is weak. |
| Walking graph | Identify the active zone and inspect the walk before publishing. |
| Field feedback | Open a failed visit and find the verification action. |
| Registry | Find a code and check its status before displaying its QR. |
| Administration | Select a zone and identify exactly which access point a save will change. |

**Make routing failure recoverable.** Keep the destination visible and explain whether the graph is missing, entrances are unavailable or the selected path is disconnected. Offer named gates and retry. Check availability again after refusal. Bind each preview to the incident, destination and origin. Ignore late responses and require a current preview for assignment with directions. The review proposed requiring a preview for every assignment. The API also permits a destination-only handoff after specific recorded refusals. Preserve that path with explicit confirmation. Keep issued routes intact.

## Goals vs. Non-Goals

Include all six staff workspaces, public entry and demo fixes, responsive reporting and link pages, and repeatable Android setup. Keep the original coordinates, existing permissions, incident locks, consent, issued links and offline retries. Exclude changes to routing policy, global token revocation and live field dispatch.

## Alternatives Weighed

* Loading public page styles everywhere couples urgent controls to marketing layouts. Shared theme rules require testing both builds but allow denser workspaces.
* Mounting every panel to retain drafts invites duplicate polling. Preserve task state separately and refresh inactive views on return.
* Moving fixture gates or supplying an origin through a script hides the missing staff interaction. Require recovery through visible controls.

## Key Decisions & Staging for Next Steps

1. Isolate the CSS fix so a redesign rollback retains it. Verify computed styles, direct loads, refreshes and a fitting route canvas through nginx.
2. Review the redesigned workspaces with Impeccable. Test an SOS during review, reconnect, a second dispatcher, and switching accounts across roles.
3. Resolve the zone from the existing staff structure lookup for code, search, caller and SOS. Test automatic failure at `RV-2GK9-9 / 2`, then Main gate → Side door, assignment, offline retry and failed-visit follow-up. Test an archived origin and a link issued before deployment.
4. Default to USB and keep trusted LAN access opt-in. Label Expo launch, server setup and resident claim separately. Verify a same-phone claim code or provide a second screen. Confirm the test project, one SOS after repeated presses, Fast Refresh, permission recovery and persistence on hardware.
5. Check staff and report links, illustration behavior, demo code retention, repeated failures, invalid links, rapid navigation and keyboard map placement. Record observed results in the walkthrough.

All seven EGM lenses completed. This brief proposes design and test criteria. The audit did not establish physical Android behavior or peak live traffic. Implementation awaits approval.
