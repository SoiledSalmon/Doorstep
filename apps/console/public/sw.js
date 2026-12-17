const VERSION = 'doorstep-v1'
const CACHE_NAME = VERSION

self.addEventListener('install', (event) => {
  event.waitUntil(self.skipWaiting())
})

async function activate() {
  const names = await caches.keys()
  const obsolete = names.filter((name) => name !== CACHE_NAME)
  await Promise.all(obsolete.map((name) => caches.delete(name)))
  await self.clients.claim()
}

self.addEventListener('activate', (event) => {
  event.waitUntil(activate())
})

async function fetchAndCache(request) {
  const response = await fetch(request)

  // Keep errors and opaque responses from replacing a usable copy.
  if (!response.ok || response.status === 0) return response

  try {
    const cache = await caches.open(CACHE_NAME)
    await cache.put(request.url, response.clone())
  } catch {
    // Storage failures should still let the network response through.
  }
  return response
}

async function cached(url) {
  try {
    return await caches.match(url, { cacheName: CACHE_NAME })
  } catch {
    // Treat unavailable storage as a cache miss.
    return undefined
  }
}

async function navigate(request) {
  try {
    return await fetchAndCache(request)
  } catch {
    // Prefer the requested page offline, then fall back to the console.
    return (await cached(request.url)) ?? (await cached('/console')) ??
      new Response('You are offline.', {
        status: 503,
        headers: { 'Content-Type': 'text/plain; charset=utf-8' },
      })
  }
}

function serveAsset(event) {
  const { request } = event
  const copy = cached(request.url)
  const refresh = fetchAndCache(request)

  // Keep the refresh alive after a cache hit, even if the network is down.
  event.waitUntil(refresh.catch(() => {}))
  event.respondWith(copy.then((response) => response ?? refresh))
}

self.addEventListener('fetch', (event) => {
  const { request } = event
  const url = new URL(request.url)

  // Leave all API traffic to the browser so it never enters the cache.
  if (url.pathname.startsWith('/api/')) return

  // Only local, read-only requests are eligible for caching.
  if (request.method !== 'GET' || url.origin !== self.location.origin) return

  // Check for fresh HTML first so navigations pick up new deployments.
  if (request.mode === 'navigate') {
    event.respondWith(navigate(request))
    return
  }

  // Serve bundled assets immediately when cached and refresh in parallel.
  if (url.pathname.startsWith('/assets/')) {
    serveAsset(event)
  }

  // All other paths use the browser's normal network handling.
})
