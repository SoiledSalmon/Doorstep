# Operations console — demo runbook

Everything below runs against the local stack. Open **http://127.0.0.1:18080/console**.

## Sign in

| Role | Accounts | Password | Console tabs |
| --- | --- | --- | --- |
| Admin | `admin` | `SEED_ADMIN_PASSWORD` from `.env` | Settlement, Dispatch, Verification, Field capture |
| Dispatcher | `dispatcher-1`, `dispatcher-2` | `changeme` | Settlement, Dispatch, Verification |
| Mapper | `mapper-1`, `mapper-2` | `changeme` | Field capture only |

The reviewer seat no longer exists; its powers are held by `admin`. Every role works in the browser, so the Android app is optional.

## What the console shows

Four tabs for an administrator, one loop.

### Field capture (mapper)
- Tap the map to place a building; name it, set material, colour, floors and unit count.
- **Photo of the door** opens the phone camera. The photo is stored with the building and becomes
  the door photo that responders see.
- *Send capture* pushes it to the registry as **awaiting approval**.

### 1. Settlement
- Map of the selected area: buildings drawn from their real footprints.
- **Green** = on the map (residents and responders can use it).
- **Amber** = awaiting approval (a mapper captured it; nobody has signed it off).
- **Sand** = suggestion (imported from imagery, not yet visited).
- Orange diamonds = gates and drop-off points.
- Thin lines = recorded walking paths (only where a graph is published).
- Click a building to see its units, then **Approve & add to map** (issues a code) or **Retire building**.
- Use the zone chips to switch between **Pilot campus zone (RV)** and **North settlement cluster (NS)**.
  The published walking network lives in the **North** cluster.

### 2. Dispatch
- Left: live request queue. Red left edge = resident SOS.
- Right: the working panel — claim the request, locate the building by code or search,
  compute the walking route, assign a response team, then record **Reached** or **Could not reach**.
- **New call** creates a fresh request for a live demo.

### 3. Verification loop
- The five steps of the loop with live counts at each stage.
- **Walking network**: the published graph drawn as nodes, paths and gates.
- **Needs remapping**: tasks raised when a response team could not find a door,
  plus resident reports waiting for a decision.

## Three-minute script

1. **Field capture** (sign in as `mapper-1`) → tap the map to place a building, name it,
   set units, **take a photo of the door**, press *Send capture*. It appears amber, awaiting approval.
2. **Settlement** (sign in as `dispatcher-1`) → click the amber building, press
   *Approve & add to map*, watch it turn green and receive a code.
3. Switch to the **North settlement cluster** to show the published walking network.
4. **Dispatch** → press *New call*. Claim it, type a code (e.g. `NS-R0WH-?`) or search a
   landmark, compute the route, assign a team.
5. Open the responder link on a phone, press **Could not find**.
6. **Verification loop** → the task appears under *Needs remapping*; open it, correct the
   coordinates, save. The loop is closed.

## Commands

```bash
cd ~/clg/el/doorstep

# start / stop
docker compose -p doorstep-check up -d
docker compose -p doorstep-check down

# rebuild the console after a code change
cd apps/console && npm run build && cd ../..
docker compose -p doorstep-check restart console

# restore the seeded fixtures (wipes field capture)
docker compose -p doorstep-check down -v
docker compose -p doorstep-check up -d
docker compose -p doorstep-check exec -T api python -m app.seed_loader
```

The console is published on all host interfaces, so a phone can use it over Tailscale
(`http://100.74.248.82:18080/console`) or the LAN address. HTML is served `no-cache` and hashed
assets are cached for a year, so a phone always picks up a new build.

## Seeded data

- 2 zones, 19 buildings (8 confirmed, 5 awaiting approval, 3 suggestions, 2 retired), 11 entrances, 22 units.
- A published walking graph in the North cluster: 8 nodes, 7 paths, 3 reachable doors.
- 6 resident devices, 4 linked households, 9 service records.
