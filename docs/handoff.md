# Teammate handoff

This is the implementation baseline for the pilot. The [product design](specs/design.md) is the intended behavior, and the [Person A](plans/person-a-clients.md) and [Person B](plans/person-b-services.md) plans retain task IDs and acceptance criteria. Use the table below for the current state. The previous checkouts are integrated into one source tree.

## Verified workflows

| Workstream | Scope verified with synthetic fixtures | Next acceptance checks |
|---|---|---|
| A0, B1–B2 · Runtime, contract and sync | Generated client signs in, registers, downloads and reopens a SQLite queue, pushes and replays a building, entrance, unit and photo, pages changes to a peer, denies an unassigned mapper and uploads both scrubbed photo variants. The registry migrated to `018_zone_admin` from empty and from the preceding Alembic checkpoint. Two seed passes preserved 11 structures, 3 entrances and 6 accounts. Vault migration reached `003_consent_audit`. A current registry dump restored to a disposable database. | Historical-schema migration, whole-archive restoration drill, complete method/status/role matrix and tunnel rotation. |
| A3–A5, B3–B4 · Mapper, registry and review | Duplicate review gates code issuance and rejects stale decisions. Bootstrap import rejects bad batches atomically, reuses source IDs and preserves mapper rejection. Two mappers edited the same field, a reviewer restored the earlier value, and retirement replay sent a retired code and archive to the peer, revoked a resident binding and queued a late edit. Fractional service values synced, and dispatcher access to per-unit service records was denied. | Physical Android capture, interruption and background location. Field calibration for duplicate and bootstrap metrics. |
| A2, A5, A9, B5 · Graph and routes | The worker processed completed synthetic walks, filtered gaps, built versioned drafts and routed to a captured entrance. A draft that disconnected an entrance required confirmation. A synthetic evaluator covered a junction and parallel path. | Verified RVCE paths, hybrid graph, offline basemap integration and repeatable field route evaluation. |
| A6–A7, A10–A11, B6–B8 · Resident, dispatch, privacy and feedback | One-time claim, duplicate SOS, live reconnect, dispatcher contention, pinned side-entrance route, reissued responder link and offline-style replay passed. Caller location resubmission, public report corroboration and mapper task completion passed. Consent capture and withdrawal used the dedicated vault; dispatch continued through a deliberate vault outage. Those runs found no synthetic identity marker in registry dumps or service logs. | Native resident and consent tests, browser offline and expiry checks, public tunnel rotation, broader privacy case matrix. |
| A8–A9, B1–B3 · Staff tools | The console builds with registry search, conflict history, retirement, photo removal, printable QR cards, accounts and scopes, zones and access points, device revocation and audit. The real API verified photo flag replay and removal, access-point archive, and device revocation with pending counts. | Role-change, browser interaction and concurrent reviewer acceptance beyond the checked smoke cases. |
| B9 · Imagery | The importer rejected invalid runs atomically, replayed an existing receipt, ranked two-signal cells and sent follow-up tasks into mapper sync. | Live imagery acquisition and calibrated evaluation on the approved pilot zone. |

The integrated checkout passed a fresh Compose boot and seed with standard mounts. All nine generated-client Docker smokes passed on that stack, along with 11 API unit tests, seven shared tests, Prism, fixture validation, reproducible code generation, type checking and the console build.

The presentation UI was checked on a separate seeded Compose stack: the homepage links to `/console`, staff sign-in and the dispatch workspace render on a phone-sized viewport, and the homepage's aggregate incident count updates when a simulated incident opens and ends.

## Decisions to preserve

- Person A owns clients and campus assets. Person B owns services, schema, contracts and processing. Both review cross-boundary changes. See the [work split](specs/work-split.md).
- OpenAPI and generated client types move together. Mount coverage includes 112 core and six vault operations. Behavioral coverage is tracked separately.
- The registry owns structures, units, operations, routing, feedback and service measurements. Identity uses the internal vault with separate credentials, auditable scope checks and a separate mobile queue. Dispatcher location views omit per-unit service details.
- Use server receipt and per-device sequence for merge ordering. Preserve original capture times for review. A granted code survives retirement as a reserved code, and inferred data remains a candidate until reviewed.
- API processing is idempotent where clients retry. Sync orders record declarations before media, and responder outcomes preserve the original press time across replay.
- Graph publication is versioned and requires confirmation if a draft disconnects entrances. Dispatch pins its chosen route and issues purpose-scoped, expiring links. Caller location sharing has a separate capability.
- Run acceptance checks with synthetic personas and local test data. There is no project-controlled phone/SMS test destination. Calls and SMS stay simulated. Keep pilot imagery and real RVCE geometry separate from fixture seed data until accepted.
- Windows bind mounts stalled during integration. The disposable check used rebuilt images, copied fixtures and a copied console build. A later fresh startup succeeded using standard Compose. Keep the workaround local to the test project.
- Quick Tunnel traffic goes through the dedicated loopback listener. Browser routes are served by nginx and live events use a WebSocket with cursor catch-up.

## Release and pilot blockers

1. **Person A and campus contact:** Review the [RVCE map and field checklist](campus/rvce/README.md). Confirm the operational boundary, responder gate, access restrictions and the proposed `RV` prefix. Walk the routes and check the building doors. Then cut the offline PMTiles basemap and validate the field-backed routing graph.
2. **Person A:** Finish Android SDK setup, connect an authorized phone, then execute the [device checklist](manual-tests/mapper-device.md). Validate offline capture and recovery, interrupted upload, camera, screen-off GPS, consent withdrawal and resident mode. Keep call and SMS actions simulated.
3. **Person B:** If an existing installation has captures to preserve, inventory a backup before upgrading. A recreated ORM-created registry failed at the Alembic baseline because the tables and enum types already existed. Its sync labels used underscores, three JSON columns were nullable, and an incident actor foreign key differed. A data-preserving conversion needs testing against an isolated copy of the data. Do not stamp it as equivalent.
4. **Both:** Exercise browser offline replay and expiry, actual tunnel address rotation, restore all three parts of a backup, and complete the [edge-case catalogue](specs/edge-cases.md) for role, privacy and status cases. Mounted routes establish path coverage.
5. **Person B or assigned imagery owner:** Acquire approved imagery once the zone boundary and an authorized [Earth Engine project](https://developers.google.com/earth-engine/guides/access) are available. Keep credentials out of the repository.

See the [run and verification guide](development.md) for commands and fixture setup, and the [audit](audit.md) for release risks.
