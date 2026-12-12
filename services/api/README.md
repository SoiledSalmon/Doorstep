# services/api: Doorstep core API and graph worker

The server every client talks to. Owner: **Person B**. Status: **B1 complete** (plan tasks B1–B7).

- **Implements:** [`api/openapi.yaml`](../../api/openapi.yaml): auth and devices, zone packages, offline sync
  (idempotent, ordered per device), photos, registry and code lookup, dedup review and code issuance, path
  graph build/publish and routing, verification tasks, grievances, incidents and SOS, responder and
  location-share tokens, live events over WebSocket, imagery import, admin.
- **Stack:** FastAPI (Python), PostgreSQL + PostGIS for the registry DB, a local volume for photos. The graph
  worker (build, snap, route, evaluate) runs beside it.
- **Runs on:** Docker Compose on one laptop, exposed through a Cloudflare Quick Tunnel whose URL changes on
  every restart.
- **Rules that matter most here:** no personal data in any table, log or error; codes issued only after human
  review and never reused; only human decisions merge identities or change ground truth; routing refuses
  rather than guesses; the API reports degraded health instead of crashing.
- **Never:** stores consent or identity (that is [`services/vault`](../vault/README.md)), or sends SMS / calls.
- **Plan:** [docs/plans/person-b-services.md](../../docs/plans/person-b-services.md), sections B1–B7.

## Commands

```bash
# From repo root
docker compose up -d          # Start all services
docker compose down           # Stop all services
docker compose logs -f api    # Follow API logs
./scripts/tunnel              # Start Cloudflare Quick Tunnel
./scripts/reset               # Restore seed data (preserves field capture)
./scripts/reset --include-field-capture  # Full reset including field capture
./scripts/backup              # Create dated backup (DBs + photos)
```

## API Endpoints (B1)

- `GET /health` — Per-component health status (api, registry_db, vault)
- `GET /config` — Runtime settings for clients
- `POST /auth/login` — Staff login
- `POST /auth/refresh` — Refresh access token
- `POST /auth/logout` — Logout
- `GET /me` — Current account
- `GET /admin/public-address` — Current public tunnel address
- `POST /admin/demo-reset` — Demo reset (admin only)

## Disposable integration stack

Use a distinct Compose project name and unused local ports. The API and vault
apply their Alembic histories before serving. Use fresh volumes for this
checkpoint. For older databases initialized through the ORM, first back up and
compare the existing schema on an isolated copy before recording an Alembic
baseline.

Build the client worktree's console and set `DOORSTEP_CONSOLE_DIST` to its
absolute `apps/console/dist` path if using separate worktrees. The console and
public pages default to localhost:8080. The core API is under `/api/v1`.

After the containers are up, run `docker compose exec -T api python -m app.seed_loader`
and `docker compose exec -T vault python -m app.seed_loader` in the intended
project to load the synthetic fixtures. Apply the same Compose project options
to subsequent commands.
