// GrowPlay offline shell.
// - App shell (/, /tv, static assets) is cached so the UI opens instantly offline.
// - /api/* is never cached: approvals, screen time and history must be live.
// - Cross-origin requests (YouTube player, googlevideo streams, thumbnails) are not
//   intercepted at all, so playback and ad/policy behaviour are untouched.

// Bump the version when the shell changes so old entries are dropped on activate.
const CACHE = "growplay-shell-v2";
const SHELL = ["/", "/tv", "/parent", "/manifest.json", "/static/icon.svg"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE)
      .then((cache) => cache.addAll(SHELL))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  const url = new URL(req.url);

  if (req.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) return;

  if (req.mode === "navigate") {
    // Network first so the latest UI ships. Each page is cached under its own path, so an
    // offline visit to /tv or /parent gets that page, not the player. Query strings are ignored.
    const key = url.pathname;
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(CACHE).then((cache) => cache.put(key, copy));
          }
          return res;
        })
        .catch(() => caches.match(key, { ignoreSearch: true }).then((hit) => hit || caches.match("/")))
    );
    return;
  }

  // Static assets: cache first, then network.
  event.respondWith(
    caches.match(req).then((hit) => hit || fetch(req).then((res) => {
      if (res.ok) {
        const copy = res.clone();
        caches.open(CACHE).then((cache) => cache.put(req, copy));
      }
      return res;
    }))
  );
});
