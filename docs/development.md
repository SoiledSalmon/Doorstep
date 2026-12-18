# Run and verify Doorstep

Run commands from the repository root. Use Docker with Compose v2, Node 24 LTS or later, and Python 3.11 or later for fixture and pipeline tooling. Android device checks also require a Java 17 JDK and Android SDK. See the [Android checklist](manual-tests/mapper-device.md).

## Disposable setup

Copy [`.env.example`](../.env.example) to `.env` and replace the sample secrets and administrator password. Use the bundled synthetic fixtures. Leave public exposure off and keep call and SMS checks simulated. The startup number guard needs a valid test configuration. The example value is for isolated checks and does not identify a project-controlled destination.

Set `DOORSTEP_API_PORT=18000`, `DOORSTEP_CONSOLE_PORT=18080` and `DOORSTEP_TUNNEL_PORT=18081` in `.env` to match the integration scripts. The Compose defaults are 8000, 8080 and 8081.

```sh
npm ci
npm run build --workspace @doorstep/console
docker compose -p doorstep-check up -d --build --wait
docker compose -p doorstep-check exec -T api python -m app.seed_loader
docker compose -p doorstep-check exec -T vault python -m app.seed_loader
curl -f http://127.0.0.1:18000/health
```

Open the public website at `http://127.0.0.1:18080/` and the staff console at `http://127.0.0.1:18080/console`. The core API is under `/api/v1`; its direct health endpoint is `/health`. Sign in to the local fixture as `admin`, `dispatcher-1`, `dispatcher-2`, `mapper-1` or `mapper-2`. Non-admin accounts use the synthetic fixture password `changeme`; the `admin` password comes from `SEED_ADMIN_PASSWORD` in your local environment file. Every role works in the web console — mappers get a **Field capture** tab, so the Android app is optional for a demo. Use the same Compose project name with every runtime command. `docker compose -p doorstep-check down` stops the stack and preserves named volumes.

If Docker Desktop stalls on Windows bind mounts, check the workspace drive is available to Docker. The isolated verification used image contents for service code, then copied fixture files, nginx config and built console files into the containers instead of host bind mounts. The standard Compose file also passed a later fresh Windows startup.

On a fresh database the API seed step also loads the bundled RVCE map and publishes
its walking graph offline. Settlement opens on RVCE campus. Repeating the seed step
leaves existing databases unchanged. See [campus data](console-demo.md#the-rvce-campus-area).

## Everyday checks

```sh
python fixtures/build_fixtures.py --check
npm run gen:api
git diff --exit-code -- packages/shared/src/api-types.ts
npm run typecheck
npm test
npm run test:mock
docker compose -p doorstep-check cp services/api/tests api:/tmp/doorstep-api-tests
docker compose -p doorstep-check exec -T api python -m unittest discover -s /tmp/doorstep-api-tests
```

`npm run mock` serves the Prism contract mock on port 4010. It checks payloads and is useful for UI development. Use PostgreSQL and the real API for state, replay and authorization checks. Keep status codes, role checks and response bodies aligned with [core OpenAPI](../api/openapi.yaml) and [vault OpenAPI](../api/vault.yaml).

### Docker smokes

Run these against an isolated seeded stack. They create records, issue tokens, and exercise retirement and revocation. Export the local fixture administrator password as `DOORSTEP_SMOKE_ADMIN_PASSWORD` for bootstrap, imagery and admin checks. Set `DOORSTEP_SMOKE_ORIGIN` to a different console origin when your disposable port is not 18080.

```sh
npm run test:sync
npm run test:bootstrap
npm run test:review
npm run test:route
npm run test:resident
npm run test:dispatch
npm run test:feedback
npm run test:imagery
npm run test:registry
```

## Maintenance

- [`scripts/backup`](../scripts/backup) writes a dated archive containing both database dumps and the photo volume. Store it privately. Practice restoring into a separate disposable destination before operating on a live installation.
- [`scripts/reset`](../scripts/reset) seeds a demo and preserves captured data by default. The explicit `--include-field-capture` option clears capture data. Run only against the intended Compose project. Bash scripts use `COMPOSE_PROJECT_NAME` to select a nondefault project.
- [`scripts/tunnel`](../scripts/tunnel) publishes the current Cloudflare Quick Tunnel address to the API. It targets the dedicated nginx listener and requires `cloudflared`. A changing tunnel URL affects device enrollment; use synthetic pilot data while testing it.
- API startup applies Alembic migrations to the registry and vault. A legacy ORM-created installation with no Alembic history needs an isolated, data-preserving migration before starting the current services. See the [handoff](handoff.md#release-and-pilot-blockers).
