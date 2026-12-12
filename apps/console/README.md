# Doorstep console

The React console contains reviewer and admin workflows, the dispatcher incident board and public pages for responders, caller location and reports. The browser uses the [shared client](../../packages/shared/src/api.ts) for REST, and the incident board uses WebSocket cursor catch-up.

Build static assets with `npm run build --workspace @doorstep/console`, then serve them through nginx as described in the [development guide](../../docs/development.md). nginx serves the console and public paths and proxies `/api/v1`. Vite dev mode can be used for component work; use nginx and the seeded API for integration.

The current route preview uses a line drawing and walking steps. A shared offline campus basemap remains open in the [handoff](../../docs/handoff.md).
