# Operations console — demo runbook

Everything below runs against the local stack. Open **http://127.0.0.1:18080/console**,
or over Tailscale at **https://my-laptop.tail162535.ts.net/console** — the https address is the one
to use on a phone, because the browser only gives a page its location and camera on a secure origin.

## Sign in

| Role | Accounts | Password | Tabs |
| --- | --- | --- | --- |
| Admin | `admin` | `SEED_ADMIN_PASSWORD` from `.env` | Settlement, Dispatch, Verification, Capture, Record a walk, Build routes |
| Dispatcher | `dispatcher-1`, `dispatcher-2` | `changeme` | Settlement, Dispatch, Verification |
| Mapper | `mapper-1`, `mapper-2` | `changeme` | Capture, Record a walk |

The reviewer seat no longer exists; its powers are held by `admin`. Every role works in the
browser, so the Android app is optional.

## The four people in the story

| Who | Opens | Needs an account |
| --- | --- | --- |
| Mapper | `/console` | yes |
| Dispatcher | `/console` | yes |
| Resident | `/request` | no |
| Responder | `/responder/<code>` | no — the link is the credential |

## What each screen is for

### Capture (mapper)
- Tap the map, or press **Use my location**, to place a building. Coordinates can be typed behind
  *Type coordinates instead* if the phone will not give a fix.
- Name it, set material, colour, floors and unit count.
- **Photo of the door** opens the camera; that photo is what the responder sees later.
- **Send capture** stores it on the phone first and sends it when there is signal. The badge shows
  *N waiting to send* with a **Send now** button while anything is queued.

### Record a walk (mapper)
- Press **Start walking**, walk the path end to end with the page open, then **Stop and save**.
- The walk is queued on the phone like a capture, and sends itself when the connection returns.

### Settlement
- Buildings drawn from their real footprints. **Green** on the map, **amber** awaiting approval,
  **sand** an imported suggestion, orange diamonds for gates and drop-offs, thin lines for recorded
  paths.
- Click a building for its units and the **Approve & add to map** / **Retire building** actions.
- Pan by dragging, zoom with the wheel or the + / − controls, **Reset view** to fit.

### Dispatch
- The queue splits into **Requests from residents** and **Dispatch calls**. Every row shows its job
  code.
- Working panel: locate the building by code, compute the walking route, assign a response team.
  There is no claim step; the first action takes the request, and it frees itself if you stop.
- The responder link it produces is `/responder/<code>` — short enough to read down a phone line.

### Verification
- The loop with live counts, the walking network, and the tasks raised when a responder reports
  *Could not find*.

### Build routes (admin)
- Build a version from the walks, inspect it, publish it. Responders get directions from the
  published version.

## Three-minute script

1. **Resident** (no login) — open `/request` on a phone, fill in a name, phone and what is
   happening, press **Attach my location**, send. Note the reference, e.g. `X26MVV`.
2. **Dispatcher** — the request is at the top of the queue under *Requests from residents* with that
   same code. Claim it, locate the building by code, compute the route, assign **Team A**.
3. **Responder** — open the link on a second phone: job code, building, door photo, *73 m · about
   1 min walk*, the path drawn, and the steps. Press **Could not find** to close the loop.
4. **Verification** — the task appears under *Needs remapping*.
5. **Mapper** — capture the corrected building or walk the path again; it queues offline and sends
   itself.

## Install it on a phone

Open the https address in the phone browser and choose *Add to home screen*. It opens full-screen
with no address bar, keeps working when the signal drops, and updates on the next reload. There is
no APK to build.

## Commands

```bash
cd ~/clg/el/doorstep

# start / stop
docker compose -p doorstep-check up -d
docker compose -p doorstep-check down

# rebuild the console after a code change
cd apps/console && npm run build && cd ../../
docker compose -p doorstep-check restart console

# lay down demo footpaths and publish a graph for the pilot campus
python3 scripts/demo-traces.py --doors --build

# check every confirmed door routes, and that a replayed capture stays single
python3 scripts/route-coverage-check.py
python3 scripts/outbox-replay-check.py
python3 scripts/job-code-check.py

# restore the seeded fixtures (wipes field capture)
docker compose -p doorstep-check down -v
docker compose -p doorstep-check up -d
docker compose -p doorstep-check exec -T api python -m app.seed_loader
```

The console is published on all host interfaces, so a phone can use it over Tailscale or the LAN
address. HTML is served `no-cache` and hashed assets for a year, so a phone always picks up a new
build. `/sw.js` is served uncached and must never fall through to `index.html`.

## The RVCE campus area

A third zone, **RVCE campus**, is imported from OpenStreetMap (`scripts/rvce-import.py`): the real
footprints of 55 buildings, a primary entrance on each of the 43 that sit beside a path, the five
campus gates as access points, and 143 walking traces taken from OSM footways and campus roads.

The imported graph publishes 669 edges over 651 nodes in three components, with 42 of 43 doors
reachable from a gate. Codes are issued in the `RV-` series, e.g. `RV-5QQG-5` for the AIML Block.

Re-run it with `python3 scripts/rvce-import.py` for a fresh area, `--traces-only` to feed new
walking evidence into an existing one, or `--dry-run` to see the selection without writing.

## Seeded data

- 2 zones, 19 buildings, 11 entrances, 22 units.
- Demo footpaths in the pilot campus, submitted through `/sync/push` by a seeder device, and a
  published graph of 94 edges. All five campus doors route.
- A live resident request (`X26MVV`) with a route and an assigned team, ready to show.
