/*
 * The Green Buffet service worker: lets the screens open with no network.
 *
 * What it keeps, and how:
 * - The page itself (index.html): fetched fresh every time the network is
 *   up, so an update shows at once; the kept copy is used only when the
 *   server cannot be reached.
 * - The built scripts, styles, fonts and pictures under /assets/: their names
 *   change with every build, so a kept copy is always the right one and is
 *   served straight from the device.
 * - The icons and the manifest.
 *
 * Updates: a new version downloads in the background and then waits. It
 * only takes over when the page says so (the "Update now" button, which the
 * till holds back while a sale is open) or when every window of the app has
 * been closed. That way an update can never swap the screens out from under
 * a sale. Offline sales live in IndexedDB, which updates never touch.
 *
 * What it never touches: anything under /api/. Sales, prices, sign-in and
 * everything else with data always go to the server; the till keeps its own
 * offline sales separately and sends them itself. Nothing personal or secret
 * is ever put in this cache.
 */
const VERSION = 'gb-1.35.0'
const SHELL = ['/', '/manifest.webmanifest', '/icons/icon-192.png', '/icons/icon-512.png', '/icons/maskable-192.png',
  '/icons/maskable-512.png', '/icons/apple-touch-icon.png']
// Filled in by the build (vite.config.ts) with every built file.
const BUILT = []

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(VERSION)
      // The page and icons must be kept; the built files are best effort, one
      // at a time, so one missing file cannot stop the rest.
      .then((cache) => cache.addAll(SHELL).then(() => Promise.all(BUILT.map((f) => cache.add(f).catch(() => undefined)))))
      // The very first install takes over at once; a later version waits.
      .then(() => (self.registration.active ? undefined : self.skipWaiting())))
})

// Background sending. When sales are waiting, the page asks the browser for
// a "sync" (where the browser supports it: Chrome, Edge and Samsung Internet
// on Android and computers; not Safari or Firefox). The browser fires it when
// the connection is back, even with the app in the background, and this wakes
// the open app to send. The worker does not send sales itself: it holds no
// sign-in, on purpose, so with every window of the app closed the sales wait
// until the app is next opened.
self.addEventListener('sync', (event) => {
  if (event.tag !== 'gb-send-sales') return
  event.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clients) => {
    clients.forEach((c) => c.postMessage('gb-send-sales'))
  }))
})

self.addEventListener('message', (event) => {
  if (event.data === 'skip-waiting') self.skipWaiting()
  if (event.data === 'version' && event.ports && event.ports[0]) event.ports[0].postMessage(VERSION)
})

self.addEventListener('activate', (event) => {
  // Older versions' copies are removed once this one takes over.
  event.waitUntil(
    caches.keys()
      .then((names) => Promise.all(names.filter((n) => n !== VERSION).map((n) => caches.delete(n))))
      .then(() => self.clients.claim()),
  )
})

self.addEventListener('fetch', (event) => {
  const request = event.request
  if (request.method !== 'GET') return
  const url = new URL(request.url)
  if (url.origin !== self.location.origin) return
  if (url.pathname.startsWith('/api/')) return

  // A page: the network first, the kept page if the network fails.
  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response.ok) {
            const copy = response.clone()
            caches.open(VERSION).then((cache) => cache.put('/', copy))
          }
          return response
        })
        .catch(() => caches.match('/', { ignoreVary: true }).then((kept) => kept || Response.error())),
    )
    return
  }

  // Built files: from the device when kept, otherwise fetched and kept.
  if (url.pathname.startsWith('/assets/') || url.pathname.startsWith('/icons/') || url.pathname === '/manifest.webmanifest') {
    event.respondWith(
      // ignoreVary: the server marks files "Vary: Origin", and the page asks
      // with an Origin header the worker's own copies were fetched without.
      // The file is the same either way.
      caches.match(request, { ignoreVary: true }).then((kept) => {
        if (kept) return kept
        return fetch(request).then((response) => {
          if (response.ok) {
            const copy = response.clone()
            caches.open(VERSION).then((cache) => cache.put(request, copy))
          }
          return response
        })
      }),
    )
  }
})
