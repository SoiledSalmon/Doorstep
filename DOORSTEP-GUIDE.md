# Doorstep: project, setup, and testing

## What Doorstep does

Doorstep is an offline-first address registry and simulated emergency dispatch system. It helps someone find the right building entrance in a place without reliable street addresses. RV College of Engineering (RVCE), Bengaluru, is the intended pilot site. The local demo uses synthetic fixtures, and the real campus boundary and walking routes are still drafts.

The system works as a loop:

1. A mapper downloads a zone to the Android app and records buildings, entrances, units, photos, and walking traces. Edits wait in a local queue when offline and sync when connectivity returns.
2. A reviewer checks for duplicates and approves the capture. Only then does the server issue a permanent, speakable building code. A unit can point to a particular entrance.
3. A reviewer publishes a versioned walking graph built from GPS traces. The API refuses to route to an entrance if it cannot find a supported path.
4. A resident claims a unit using a separate one-time code and can send a simulated SOS. A dispatcher can also open a manual incident, locate the caller, and assign a route. The responder opens an expiring browser link.
5. If the responder chooses **Couldn't find**, the system creates a priority-1 verification task. A mapper can check the location and sync a correction. A changed route needs corrected entrance or path data and may require a new graph version.

The public website explains this flow and includes a self-contained synthetic map demo. The staff console and Android app use the real backend. The homepage also reads two aggregate counts from the API when it is available. Resident identity and consent are stored separately from locations, in an internal vault with its own database.

| Part | Where it lives |
|---|---|
| Public website, staff console, responder/caller/report pages | [`apps/console`](apps/console) |
| Android mapper and resident app | [`apps/mobile`](apps/mobile) |
| Registry, sync, routing, incident API, and graph worker | [`services/api`](services/api) |
| Separate identity and consent service | [`services/vault`](services/vault) |
| OpenAPI contracts and generated TypeScript client | [`api`](api) and [`packages/shared`](packages/shared) |
| Synthetic data, processing tools, and smoke tests | [`fixtures`](fixtures), [`pipelines`](pipelines), and [`scripts`](scripts) |

## Quick preview: website only

Run these commands from the repo root in PowerShell. You need Node.js 24 LTS or later and npm.

```powershell
npm.cmd ci
npm.cmd run dev --workspace @doorstep/console -- --host 127.0.0.1
```

Open the URL Vite prints, normally `http://127.0.0.1:5173/`. Try **Try a code** and the sample map. The standalone preview does not start the real API; its live counts are unavailable. Use the full stack to sign in as staff and test live behavior.

## Run the full stack locally

Install Docker Desktop with Compose v2, then make sure Docker Desktop is running. Use Node.js 24 LTS or later. Python 3.11 or later is needed on the host only for fixture checks or local pipeline tools.

1. If `.env` does not already exist, copy `.env.example` to `.env`. Set local values for the database passwords, service token, signing secrets, and `SEED_ADMIN_PASSWORD`. Keep the sample test-number setting for isolated fixtures and keep calls and SMS simulated.
2. Add the following port settings to `.env` so the commands and test URLs below match your stack:

   ```dotenv
   DOORSTEP_API_PORT=18000
   DOORSTEP_CONSOLE_PORT=18080
   DOORSTEP_TUNNEL_PORT=18081
   ```

3. Start and seed a dedicated local project. If another seeded Doorstep stack already occupies those ports, open that stack for a quick look. For automated tests, use a separate disposable stack on free ports.

   ```powershell
   npm.cmd ci
   npm.cmd run build --workspace @doorstep/console
   docker compose -p doorstep-check up -d --build --wait
   docker compose -p doorstep-check exec -T api python -m app.seed_loader
   docker compose -p doorstep-check exec -T vault python -m app.seed_loader
   ```

| Open | What to expect |
|---|---|
| [Public website](http://127.0.0.1:18080/) | Homepage, interactive demo, **Open Console** button, and live counts |
| [Staff console](http://127.0.0.1:18080/console) | Reviewer, dispatcher, and admin workspaces |
| [Core API health](http://127.0.0.1:18000/health) | Component health for the local backend |
| [Public stats API](http://127.0.0.1:18080/api/v1/public/stats) | Non-retired structure count and active simulated incident count |

The synthetic accounts `reviewer-1`, `dispatcher-1`, and `mapper-1` use the fixture password `changeme`. Use `mapper-1` in the Android app. The `admin` password comes from your local `.env`; residents claim units instead of using a staff password.

After a web edit, rebuild with `npm.cmd run build --workspace @doorstep/console`. The Compose console mounts the built files. To stop the stack while preserving its data, run `docker compose -p doorstep-check down`.

## Run the automated checks

These checks do not need a running database:

```powershell
python fixtures/build_fixtures.py --check
npm.cmd run typecheck
npm.cmd test
npm.cmd run test:mock
```

If you edit [`api/openapi.yaml`](api/openapi.yaml), run `npm.cmd run gen:api` before type checking. The Prism mock tests the contract; the real-stack smoke tests cover state, authorization, retry behavior, and routing.

On a **disposable, seeded** Compose stack, start with the three most useful smoke tests:

```powershell
$env:DOORSTEP_SMOKE_ORIGIN = 'http://127.0.0.1:18080'
npm.cmd run test:sync
npm.cmd run test:route
npm.cmd run test:dispatch
```

- `test:sync` exercises offline queue recovery, replay, peer pull, and photo upload.
- `test:route` builds and publishes a graph from synthetic walks and routes to an entrance.
- `test:dispatch` exercises assignment, responder links, verification tasks, and the live incident count.

Additional smokes: `test:review`, `test:bootstrap`, `test:resident`, `test:feedback`, `test:imagery`, and `test:registry`. Set `DOORSTEP_SMOKE_ADMIN_PASSWORD` to the same password as `SEED_ADMIN_PASSWORD` for bootstrap, imagery, and admin coverage. Run the smokes serially; they create and change fixture records. If you chose a different console port, set `DOORSTEP_SMOKE_ORIGIN` accordingly.

To run the Python API unit tests in the container:

```powershell
docker compose -p doorstep-check cp services/api/tests api:/tmp/doorstep-api-tests
docker compose -p doorstep-check exec -T api python -m unittest discover -s /tmp/doorstep-api-tests
```

## Manual checks for the demo

- **Website:** Open **Try a code**, choose a sample, and submit **Couldn't find**. The website should show a verification task in its synthetic queue. Use **Open Console** on the homepage to reach staff sign-in.
- **Live stats:** Keep the homepage open in one tab. In another, sign in as dispatcher and open a simulated call. The active count should rise on the next refresh, about 15 seconds. Cancel the call and confirm that the count drops.
- **Android:** Install JDK 17, SDK Platform 36, and Android SDK Platform-Tools. On a USB-debugging-enabled phone, verify `adb devices`, forward the console port with `adb reverse tcp:18080 tcp:18080`, and set `$env:DOORSTEP_LOCAL_ANDROID = '1'` before running `npm.cmd run android --workspace @doorstep/mobile -- --device`. Enroll using `http://127.0.0.1:18080`. Follow the [device checklist](docs/manual-tests/mapper-device.md) for airplane mode, force-stop recovery, interrupted photo uploads, and background GPS.
- **Dispatch rehearsal:** For a known route, use a synthetic entrance that already has a published graph. Approving a new building issues an address but does not make it routable. The Android claim uses a one-time six-digit code, while the responder link demonstrates the separate dispatch handoff.

For details, see the [architecture map](docs/architecture.md), [development guide](docs/development.md), and [pilot handoff](docs/handoff.md).
