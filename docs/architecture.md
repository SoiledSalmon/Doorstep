# Architecture and data flow

[Product design](specs/design.md) describes intended behavior, conceptual schema and evaluation. This page describes the code and state that ship in this checkout.

```mermaid
flowchart LR
  Android["Android · mapper and resident"]
  Web["React · staff console and public pages"]
  Nginx["nginx · web files, API and WebSocket proxy"]
  Core["Core FastAPI · /api/v1"]
  Registry[("Registry PostgreSQL + PostGIS")]
  Photos[("Photo volume")]
  Graph["Graph worker"]
  Vault["Internal consent FastAPI"]
  Identity[("Separate vault PostgreSQL")]
  Pipelines["Fixture and imagery pipelines"]
  Android --> Nginx
  Web --> Nginx
  Nginx --> Core
  Core --> Registry
  Core --> Photos
  Core -->|Service token| Vault
  Vault --> Identity
  Graph --> Registry
  Pipelines -->|Validated imports| Core
```

[Compose](../docker-compose.yml) starts both FastAPI services, their databases, the worker and nginx. [Core routing](../services/api/app/main.py) mounts the implementation under `/api/v1`; [nginx](../services/api/nginx/console.conf) serves the browser app and proxies that prefix. The usual listener is on host loopback. An optional Quick Tunnel uses a separate loopback listener. The vault has no published host port.

## Follow a request

| Flow | Implementation and persistence |
|---|---|
| Staff enrollment and authorization | [Core auth](../services/api/app/main.py) issues access and refresh tokens. [Accounts](../services/api/app/accounts.py), [devices](../services/api/app/devices.py) and [zone scope](../services/api/app/zone_scope.py) enforce roles, revocation and mapper assignments. The [Android entry point](../apps/mobile/src/App.tsx) manages server enrollment and sessions. The [console entry point](../apps/console/src/main.tsx) selects staff or public views. |
| Mapper capture and sync | [Mobile queue](../apps/mobile/src/storage/sync-queue.ts) persists edits and sequence numbers in SQLite. [Mapper sync](../apps/mobile/src/mapper-sync.ts) obtains a zone snapshot, pushes typed operations, pulls cursor pages and uploads photos after their records are accepted. [Server sync](../services/api/app/sync.py) validates role, device, zone and payload, stores per-operation receipts and emits committed changes. [Zone changes](../apps/mobile/src/zone-changes.ts) merge updates and remove archived items on device. [Photos](../services/api/app/photos.py) stores scrubbed JPEG originals and thumbnails. |
| Registry and review | [Review](../services/api/app/review.py) gates code issuance behind explicit duplicate decisions. [Field history](../services/api/app/registry_edits.py) records conflicts and administrator resolution. [Retirement](../services/api/app/registry_lifecycle.py) preserves a retired code, archives the location, unbinds residents and updates dependent work. [Service records](../services/api/app/service_records.py) retain access controls separate from dispatch location reads. |
| Graphs and routing | [Walk recording](../apps/mobile/src/walk-recording.ts) captures GPS traces and gaps. [Worker](../services/api/app/worker.py) takes persisted graph jobs. [Build](../services/api/app/walk_graph.py) filters weak fixes and gaps. [Graph review](../services/api/app/graph.py) publishes versioned drafts after disconnect checks. [Routing](../services/api/app/walk_route.py) uses the versioned graph and returns refusal when it cannot support a route. |
| Dispatch and feedback | [Resident binding and SOS](../services/api/app/residents.py) creates or replays an incident. [Live events](../services/api/app/live.py) reconnect by cursor. [Dispatch](../services/api/app/dispatch.py) resolves the target, locks the incident, pins the route and issues a scoped responder link. [Caller share](../services/api/app/location_share.py) has a separate purpose and expiry. [Tasks](../services/api/app/tasks.py), [public reports](../services/api/app/grievances.py) and [imagery](../services/api/app/imagery.py) put actionable observations back into mapper packages. |
| Consent | [Android consent queue](../apps/mobile/src/consent-queue.ts) uses SecureStore and purges acknowledged capture separately from ordinary sync. [Core consent adapter](../services/api/app/consent.py) checks caller scope and calls the [vault service](../services/vault/app/main.py) using the [internal contract](../api/vault.yaml). The vault knows a unit by opaque ID and audits each disclosure. Dispatch remains available during a vault outage. |

## Schema and interfaces

- [Registry ORM](../services/api/app/models.py) and [registry migrations](../services/api/alembic/versions) define zones, accounts, devices, structures, entrances, units, retired codes, field history, sync receipts, graph versions, dispatch, tasks and audit. The photo volume holds binary content referenced by registry records.
- [Vault ORM](../services/vault/app/models.py) and [vault migrations](../services/vault/alembic/versions) define personas, consent per scope, idempotency and disclosure audit. The core API uses a service token and has no vault database connection.
- [Device schema](../apps/mobile/src/storage/schema.ts) defines cached zones, captures and pending operations. Credentials and unacknowledged identity capture use SecureStore; the general SQLite queue carries registry edits.
- Edit [core OpenAPI](../api/openapi.yaml) before changing shared HTTP behavior. Both apps use [the typed client](../packages/shared/src/api.ts) and [generated types](../packages/shared/src/api-types.ts). The [edge cases](specs/edge-cases.md) specify role boundaries, replay, refusals and privacy expectations.
