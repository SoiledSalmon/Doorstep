# Doorstep website and console

The public website lives in [`src/site`](src/site) and serves Home (`/`), How it works (`/how`), Try a code (`/try`), Privacy (`/privacy`), and The pilot (`/pilot`). Its interactive demo uses synthetic data and can run without the API. The homepage's live counts come from the same-origin API every 15 seconds; a standalone preview without the API shows them as unavailable.

The staff console at `/console` contains reviewer and admin workflows and the dispatcher incident board. Responder, caller location, and report URLs keep their existing paths. These workflows use the [shared client](../../packages/shared/src/api.ts) for REST, and the incident board uses WebSocket cursor catch-up.

Preview the site with `npm run dev --workspace @doorstep/console`. Build static assets with `npm run build --workspace @doorstep/console`, then serve them through nginx as described in the [development guide](../../docs/development.md). nginx serves the website and console and proxies `/api/v1`. Use nginx and the seeded API for integration.

The current route preview uses a line drawing and walking steps. A shared offline campus basemap remains open in the [handoff](../../docs/handoff.md).
